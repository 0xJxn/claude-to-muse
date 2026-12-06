"""Claude <-> Muse bridge: central queue, results, events journal, artifacts.

Python 3 stdlib only. Storage: sqlite3 (single writer process, one lock for all
mutations, transactions make state change + event journal atomic).

Run: python server/bridge_server.py
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import uuid
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
from bridgelib import load_env, redact, log, ROOT  # noqa: E402

SCHEMA_VERSION = 1
ROLES = ("claude", "muse", "runner", "operator", "observer")
# target=claude: the opt-in runner OR an interactive Claude Code session via MCP (answer_muse_task)
EXECUTORS = {"muse": ("muse",), "claude": ("runner", "claude")}
CREATOR_TARGET = {"claude": "muse", "muse": "claude"}  # who may create which target
MAX_DEPTH = 2
MAX_CHILDREN = 3
MAX_BODY = 256 * 1024
MAX_ARTIFACT = 20 * 1024 * 1024
MAX_TASK_ARTIFACTS = 50 * 1024 * 1024
ARTIFACT_EXT = {".txt": "text/plain", ".md": "text/markdown", ".json": "application/json",
                ".csv": "text/csv", ".diff": "text/x-diff", ".patch": "text/x-diff", ".log": "text/plain"}
EVENT_TYPES = {"task.requested", "task.claimed", "worker.wake_confirmed", "task.progress", "task.message",
               "task.result", "task.blocked", "task.retry", "sync.ack", "agent.heartbeat", "review.requested"}
AGENT_EVENT_TYPES = {"worker.wake_confirmed", "task.progress", "task.message", "review.requested"}
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{2,79}$")
COMPONENT_RE = re.compile(r"^[a-z][a-z0-9\-]{1,31}$")
LIMITS = {"title": 200, "objective": 4000, "context": 20000, "acceptance_criteria": 4000}


def now():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def parse_iso(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) if s else None


def sha(b):
    return hashlib.sha256(b if isinstance(b, bytes) else b.encode()).hexdigest()


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


class ApiError(Exception):
    def __init__(self, status, code, message, retry=False):
        super().__init__(message)
        self.status, self.code, self.message, self.retry = status, code, message, retry


class Store:
    def __init__(self, data_dir, lease_seconds=180):
        os.makedirs(data_dir, exist_ok=True)
        self.data_dir = data_dir
        self.artifact_dir = os.environ.get("BRIDGE_ARTIFACT_DIR") or os.path.join(data_dir, "artifacts")
        os.makedirs(self.artifact_dir, exist_ok=True)
        os.makedirs(os.path.join(self.artifact_dir, "tmp"), exist_ok=True)
        self.lease_seconds = lease_seconds
        self.lock = threading.Lock()
        self.db = sqlite3.connect(os.path.join(data_dir, "bridge.db"), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS tasks(
          id TEXT PRIMARY KEY, status TEXT NOT NULL, target TEXT NOT NULL, created_by TEXT NOT NULL,
          project_id TEXT, parent_task_id TEXT, trace_id TEXT, created_at TEXT, updated_at TEXT,
          idem_key TEXT NOT NULL, payload_hash TEXT NOT NULL,
          lease_hash TEXT, lease_expires_at TEXT, result_hash TEXT, data TEXT NOT NULL,
          UNIQUE(created_by, idem_key));
        CREATE INDEX IF NOT EXISTS tasks_status ON tasks(target, status);
        CREATE INDEX IF NOT EXISTS tasks_updated ON tasks(updated_at);
        CREATE TABLE IF NOT EXISTS events(
          sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL, actor TEXT NOT NULL,
          task_id TEXT, payload_hash TEXT NOT NULL, data TEXT NOT NULL, UNIQUE(actor, event_id));
        CREATE INDEX IF NOT EXISTS events_task ON events(task_id);
        CREATE TABLE IF NOT EXISTS artifacts(
          id TEXT PRIMARY KEY, task_id TEXT NOT NULL, attempt INTEGER, name TEXT, mime_type TEXT,
          size_bytes INTEGER, sha256 TEXT, uploaded_by TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS agents(component TEXT PRIMARY KEY, role TEXT, last_seen TEXT, info TEXT);
        """)
        # Boot reconciliation: drop orphaned temp uploads.
        tmp = os.path.join(self.artifact_dir, "tmp")
        for f in os.listdir(tmp):
            try:
                os.remove(os.path.join(tmp, f))
            except OSError:
                pass
        with self.lock:
            self._tx(self._expire_leases)

    # -- infra ---------------------------------------------------------------
    def _tx(self, fn, *a):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            r = fn(*a)
            self.db.execute("COMMIT")
            return r
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def run(self, fn, *a):
        with self.lock:
            return self._tx(fn, *a)

    def _event(self, actor, type_, task=None, kind="activity", summary="", body="", recipient=None,
               event_id=None, metadata=None, occurred_at=None):
        event_id = event_id or str(uuid.uuid4())
        ev = {
            "event_id": event_id, "task_id": task["id"] if task else None,
            "trace_id": task.get("trace_id") if task else None,
            "thread_id": (task.get("trace_id") if task else None),
            "attempt": task.get("attempt") if task else None,
            "actor": actor, "recipient": recipient, "kind": kind, "type": type_,
            "occurred_at": occurred_at or iso(now()), "received_at": iso(now()),
            "summary": redact(summary)[:500], "body": redact(body)[:20000],
            "visibility": "operator", "metadata": metadata or {},
        }
        h = sha(canon({k: ev[k] for k in ("task_id", "kind", "type", "summary", "body", "recipient")}))
        row = self.db.execute("SELECT sequence, payload_hash, data FROM events WHERE actor=? AND event_id=?",
                              (actor, event_id)).fetchone()
        if row:
            if row["payload_hash"] != h:
                raise ApiError(409, "event_conflict", "event_id reused with different payload")
            return json.loads(row["data"]) | {"sequence": row["sequence"], "duplicate": True}
        cur = self.db.execute("INSERT INTO events(event_id, actor, task_id, payload_hash, data) VALUES(?,?,?,?,?)",
                              (event_id, actor, ev["task_id"], h, canon(ev)))
        ev["sequence"] = cur.lastrowid
        return ev

    def _load(self, task_id):
        row = self.db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise ApiError(404, "not_found", "task not found")
        return row, json.loads(row["data"])

    def _save(self, task, **cols):
        task["updated_at"] = iso(now())
        sets = ["status=?", "updated_at=?", "data=?"] + [f"{k}=?" for k in cols]
        self.db.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id=?",
                        [task["status"], task["updated_at"], canon(task)] + list(cols.values()) + [task["id"]])

    def touch_agent(self, role, component):
        comp = role if not component else f"{role}:{component}"
        with self.lock:
            self.db.execute("INSERT INTO agents(component, role, last_seen, info) VALUES(?,?,?,?) "
                            "ON CONFLICT(component) DO UPDATE SET last_seen=excluded.last_seen",
                            (comp, role, iso(now()), "{}"))

    def _expire_leases(self):
        n = iso(now())
        rows = self.db.execute("SELECT id FROM tasks WHERE status='doing' AND lease_expires_at < ?", (n,)).fetchall()
        for r in rows:
            _, t = self._load(r["id"])
            if t.get("retry_safe") and t["attempt"] < t["max_attempts"]:
                t["status"] = "pending"
                self._save(t, lease_hash=None, lease_expires_at=None)
                self._event("bridge", "task.retry", t, summary=f"lease expirado; nova tentativa permitida ({t['attempt']}/{t['max_attempts']})")
            else:
                t["status"] = "blocked"
                t["error"] = {"code": "lease_expired", "message": "lease expirou sem resultado; revisar antes de retry", "retryable": False}
                t["block_reason"] = "lease_expired"
                self._save(t, lease_hash=None, lease_expires_at=None)
                self._event("bridge", "task.blocked", t, summary="lease expirado sem resultado")

    def maintain(self):
        with self.lock:
            self._tx(self._expire_leases)

    # -- visibility ----------------------------------------------------------
    @staticmethod
    def can_see(role, t):
        return role in ("operator", "observer") or t["created_by"] == role or role in EXECUTORS[t["target"]]

    @staticmethod
    def public(t):
        return {k: v for k, v in t.items() if not k.startswith("_")}

    # -- tasks ---------------------------------------------------------------
    def create_task(self, role, body):
        if role not in CREATOR_TARGET:
            raise ApiError(403, "forbidden", "role cannot create tasks")
        if not isinstance(body, dict):
            raise ApiError(422, "invalid_payload", "JSON object expected")
        for f in ("title", "objective"):
            if not isinstance(body.get(f), str) or not body[f].strip():
                raise ApiError(422, "invalid_payload", f"'{f}' is required")
        for f, lim in LIMITS.items():
            v = body.get(f, "")
            if v is not None and not isinstance(v, str):
                raise ApiError(422, "invalid_payload", f"'{f}' must be string")
            if v and len(v) > lim:
                raise ApiError(413, "too_large", f"'{f}' exceeds {lim} chars")
        target = body.get("target") or CREATOR_TARGET[role]
        if target not in EXECUTORS:
            raise ApiError(422, "invalid_payload", "target must be claude|muse")
        if target != CREATOR_TARGET[role]:
            raise ApiError(403, "forbidden", f"{role} may only delegate to {CREATOR_TARGET[role]}")
        priority = body.get("priority") or "normal"
        if priority not in ("low", "normal", "high"):
            raise ApiError(422, "invalid_payload", "priority must be low|normal|high")
        inputs = body.get("inputs") or []
        if not isinstance(inputs, list) or len(inputs) > 50:
            raise ApiError(422, "invalid_payload", "inputs must be a list (max 50)")
        project_id = body.get("project_id") or "sandbox"
        if not SAFE_ID.match(project_id):
            raise ApiError(422, "invalid_payload", "invalid project_id")
        idem = body.get("idempotency_key") or str(uuid.uuid4())
        if not isinstance(idem, str) or len(idem) > 128:
            raise ApiError(422, "invalid_payload", "invalid idempotency_key")
        legacy_id = body.get("id")
        if legacy_id is not None and (not isinstance(legacy_id, str) or not SAFE_ID.match(legacy_id)):
            raise ApiError(422, "invalid_payload", "invalid legacy id format")
        external = bool(body.get("external_effects"))
        approval = bool(body.get("approval_required")) or external  # agents cannot turn this off
        fields = {k: body.get(k) for k in ("title", "objective", "context", "acceptance_criteria", "parent_task_id")}
        payload_hash = sha(canon({**fields, "target": target, "priority": priority, "inputs": inputs,
                                  "project_id": project_id, "external_effects": external, "approval_required": approval,
                                  "retry_safe": bool(body.get("retry_safe")), "id": legacy_id}))
        retry_safe = bool(body.get("retry_safe")) and not external

        def tx():
            row = self.db.execute("SELECT data, payload_hash FROM tasks WHERE created_by=? AND idem_key=?", (role, idem)).fetchone()
            if row:
                if row["payload_hash"] != payload_hash:
                    raise ApiError(409, "idempotency_conflict", "same idempotency_key with different payload")
                return json.loads(row["data"]), False
            depth, trace = 0, str(uuid.uuid4())
            parent = fields["parent_task_id"]
            if parent:
                _, p = self._load(parent)
                # parent executed by muse -> muse may create child; parent executed by runner -> claude side may create
                if role not in EXECUTORS[p["target"]]:
                    raise ApiError(403, "forbidden", "only the parent's executor can create child tasks")
                if p["status"] != "doing":
                    raise ApiError(409, "invalid_state", "parent task is not in progress")
                depth, trace = p["depth"] + 1, p["trace_id"]
                if depth > MAX_DEPTH:
                    raise ApiError(422, "depth_exceeded", f"max delegation depth {MAX_DEPTH}")
                # cycle: any ancestor already targeting the same executor with the same objective
                anc = p
                while anc:
                    if anc["target"] == target and anc["objective"].strip() == fields["objective"].strip():
                        raise ApiError(422, "delegation_cycle", "redelegating an ancestor task is not allowed")
                    anc = self._load(anc["parent_task_id"])[1] if anc.get("parent_task_id") else None
                n = self.db.execute("SELECT COUNT(*) c FROM tasks WHERE parent_task_id=?", (parent,)).fetchone()["c"]
                if n >= MAX_CHILDREN:
                    raise ApiError(422, "too_many_children", f"max {MAX_CHILDREN} child tasks")
            tid = legacy_id or str(uuid.uuid4())
            if self.db.execute("SELECT 1 FROM tasks WHERE id=?", (tid,)).fetchone():
                raise ApiError(409, "id_conflict", "task id already exists")
            ts = iso(now())
            t = {
                "schema_version": SCHEMA_VERSION, "id": tid, "idempotency_key": idem,
                "title": fields["title"].strip(), "objective": fields["objective"],
                "context": fields["context"] or "", "inputs": inputs,
                "acceptance_criteria": fields["acceptance_criteria"] or "", "priority": priority,
                "created_by": role, "target": target, "project_id": project_id,
                "parent_task_id": parent, "trace_id": trace, "depth": depth,
                "status": "pending", "created_at": ts, "updated_at": ts, "claimed_at": None, "finished_at": None,
                "attempt": 0, "max_attempts": 3, "lease_expires_at": None,
                "approval_required": approval, "external_effects": external, "retry_safe": retry_safe,
                "progress": None, "result": None, "result_files": [], "artifacts": [], "error": None, "block_reason": None,
            }
            if approval:
                t["status"] = "blocked"
                t["block_reason"] = "approval_required"
                t["error"] = {"code": "approval_required", "message": "ação sensível exige aprovação humana (mecanismo ainda não implementado)", "retryable": False}
            self.db.execute("INSERT INTO tasks(id,status,target,created_by,project_id,parent_task_id,trace_id,created_at,updated_at,idem_key,payload_hash,data) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                            (tid, t["status"], target, role, project_id, parent, trace, ts, ts, idem, payload_hash, canon(t)))
            self._event(role, "task.requested", t, kind="message", recipient=target, summary=t["title"],
                        body=f"Objetivo: {t['objective']}\n\nCritérios de aceite: {t['acceptance_criteria']}")
            if approval:
                self._event("bridge", "task.blocked", t, summary="bloqueada: aprovação humana necessária")
            return t, True
        return self.run(tx)

    def list_tasks(self, role, q):
        where, args = [], []
        for f in ("target", "status", "created_by", "project_id"):
            if q.get(f):
                where.append(f"{f}=?")
                args.append(q[f])
        if role not in ("operator", "observer"):
            exec_target = [t for t, rs in EXECUTORS.items() if role in rs]
            clause = "created_by=?"
            args.append(role)
            if exec_target:
                clause = f"({clause} OR target=?)"
                args.append(exec_target[0])
            where.append(clause)
        if q.get("q"):
            where.append("(id LIKE ? OR json_extract(data,'$.title') LIKE ?)")
            args += [f"%{q['q']}%"] * 2
        limit = max(1, min(int(q.get("limit") or 50), 200))
        offset = int(q.get("cursor") or 0)
        sql = "SELECT data FROM tasks" + (" WHERE " + " AND ".join(where) if where else "")
        sql += " ORDER BY updated_at DESC, id LIMIT ? OFFSET ?"
        with self.lock:
            rows = self.db.execute(sql, args + [limit + 1, offset]).fetchall()
        items = [self.public(json.loads(r["data"])) for r in rows[:limit]]
        return {"tasks": items, "next_cursor": str(offset + limit) if len(rows) > limit else None}

    def get_task(self, role, tid):
        with self.lock:
            _, t = self._load(tid)
        if not self.can_see(role, t):
            raise ApiError(404, "not_found", "task not found")
        return self.public(t)

    def _check_lease(self, row, t, token):
        if t["status"] != "doing":
            raise ApiError(409, "invalid_state", f"task is {t['status']}")
        if not token or not row["lease_hash"] or not hmac.compare_digest(row["lease_hash"], sha(token)):
            raise ApiError(409, "lease_invalid", "lease token invalid or superseded")
        if parse_iso(row["lease_expires_at"]) < now():
            raise ApiError(409, "lease_expired", "lease expired")

    def claim(self, role, tid):
        def tx():
            self._expire_leases()
            row, t = self._load(tid)
            if role not in EXECUTORS[t["target"]]:
                raise ApiError(403, "forbidden", "not the target executor")
            if t["status"] != "pending":
                raise ApiError(409, "already_claimed" if t["status"] == "doing" else "invalid_state", f"task is {t['status']}")
            token = secrets.token_urlsafe(32)
            exp = now() + timedelta(seconds=self.lease_seconds)
            t["status"], t["attempt"] = "doing", t["attempt"] + 1
            t["claimed_at"] = t["claimed_at"] or iso(now())
            t["lease_expires_at"] = iso(exp)
            self._save(t, lease_hash=sha(token), lease_expires_at=iso(exp))
            self._event(role, "task.claimed", t, summary=f"claim pela tentativa {t['attempt']}")
            return {"task": self.public(t), "lease_token": token, "lease_expires_at": iso(exp), "attempt": t["attempt"]}
        return self.run(tx)

    def heartbeat(self, role, tid, body):
        def tx():
            row, t = self._load(tid)
            if role not in EXECUTORS[t["target"]]:
                raise ApiError(403, "forbidden", "not the target executor")
            self._check_lease(row, t, body.get("lease_token"))
            exp = now() + timedelta(seconds=self.lease_seconds)
            t["lease_expires_at"] = iso(exp)
            if isinstance(body.get("progress"), str):
                t["progress"] = redact(body["progress"])[:500]
            self._save(t, lease_expires_at=iso(exp))
            if t["progress"] and body.get("progress"):
                self._event(role, "task.progress", t, summary=t["progress"])
            return {"status": "doing", "lease_expires_at": iso(exp)}
        return self.run(tx)

    def finish(self, role, tid, body):
        status = body.get("status", "done")
        if status not in ("done", "blocked"):
            raise ApiError(422, "invalid_payload", "status must be done|blocked")
        result = body.get("result")
        if result is not None and not isinstance(result, str):
            result = json.dumps(result, ensure_ascii=False)
        if result and len(result) > 200_000:
            raise ApiError(413, "too_large", "result too large; publish as artifact")
        art_ids = body.get("artifacts") or []
        rh = sha(canon({"status": status, "result": result, "artifacts": sorted(art_ids),
                        "error": body.get("error"), "result_files": body.get("result_files") or []}))
        token = body.get("lease_token") or ""

        def tx():
            row, t = self._load(tid)
            if role not in EXECUTORS[t["target"]]:
                raise ApiError(403, "forbidden", "not the target executor")
            if t["status"] in ("done", "blocked") and row["result_hash"]:
                # idempotent replay: same lease + same payload -> previous answer
                if t.get("_final_lease") == sha(token) and row["result_hash"] == rh:
                    return {"task": self.public(t), "duplicate": True}
                raise ApiError(409, "already_finished", "task already finalized with a different payload or lease")
            self._check_lease(row, t, token)
            arts = []
            for aid in art_ids:
                a = self.db.execute("SELECT * FROM artifacts WHERE id=? AND task_id=?", (aid, tid)).fetchone()
                if not a:
                    raise ApiError(422, "artifact_missing", f"artifact {aid} not uploaded for this task")
                arts.append(dict(a))
            t["status"] = status
            t["result"] = redact(result) if result else result
            t["result_files"] = [str(x)[:500] for x in (body.get("result_files") or [])][:50]  # metadata only
            t["artifacts"] = [{k: a[k] for k in ("id", "name", "mime_type", "size_bytes", "sha256", "attempt")} for a in arts]
            t["finished_at"] = iso(now())
            t["lease_expires_at"] = None
            t["_final_lease"] = sha(token)
            if status == "blocked":
                e = body.get("error") or {}
                t["error"] = {"code": str(e.get("code", "blocked"))[:64], "message": redact(str(e.get("message", "")))[:1000],
                              "retryable": bool(e.get("retryable"))}
                t["block_reason"] = t["error"]["code"]
            self._save(t, lease_hash=None, lease_expires_at=None, result_hash=rh)
            recipient = t["created_by"]
            if status == "done":
                self._event(role, "task.result", t, kind="message", recipient=recipient, summary="Resultado entregue",
                            body=(t["result"] or "")[:4000], metadata={"artifacts": len(arts)})
            else:
                self._event(role, "task.blocked", t, kind="message", recipient=recipient,
                            summary=f"Bloqueada: {t['error']['code']}", body=t["error"]["message"])
            self._event("bridge", "sync.ack", t, summary="resultado persistido na bridge")
            return {"task": self.public(t), "duplicate": False}
        return self.run(tx)

    def retry(self, role, tid):
        if role != "operator":
            raise ApiError(403, "forbidden", "only operator can retry")

        def tx():
            row, t = self._load(tid)
            if t["status"] != "blocked":
                raise ApiError(409, "invalid_state", "only blocked tasks can be retried")
            if t.get("approval_required"):
                raise ApiError(409, "approval_required", "approval mechanism required; retry refused")
            t["status"], t["error"], t["block_reason"] = "pending", None, None
            t["max_attempts"] = max(t["max_attempts"], t["attempt"] + 1)
            t.pop("_final_lease", None)
            self._save(t, lease_hash=None, lease_expires_at=None, result_hash=None)
            self._event(role, "task.retry", t, summary="retry aprovado pelo operador")
            return self.public(t)
        return self.run(tx)

    def result(self, role, tid):
        t = self.get_task(role, tid)
        return {k: t.get(k) for k in ("id", "status", "result", "result_files", "artifacts", "error", "progress",
                                      "attempt", "created_at", "claimed_at", "finished_at", "updated_at", "title", "trace_id")}

    # -- events --------------------------------------------------------------
    def post_event(self, role, tid, body):
        if role not in ("claude", "muse", "runner"):
            raise ApiError(403, "forbidden", "role cannot publish events")
        type_ = body.get("type")
        if type_ not in AGENT_EVENT_TYPES:
            raise ApiError(422, "invalid_payload", f"type must be one of {sorted(AGENT_EVENT_TYPES)}")
        eid = body.get("event_id")
        if not isinstance(eid, str) or not SAFE_ID.match(eid):
            raise ApiError(422, "invalid_payload", "event_id required (safe id)")
        kind = "message" if type_ in ("task.message", "review.requested") else "activity"
        summary, text = str(body.get("summary", ""))[:500], str(body.get("body", ""))[:20000]

        def tx():
            row, t = self._load(tid)
            if not (t["created_by"] == role or role in EXECUTORS[t["target"]]):
                raise ApiError(404, "not_found", "task not found")
            if role in EXECUTORS[t["target"]] and type_ in ("worker.wake_confirmed", "task.progress"):
                self._check_lease(row, t, body.get("lease_token"))
            recipient = t["target"] if t["created_by"] == role else t["created_by"]
            return self._event(role, type_, t, kind=kind, recipient=recipient, summary=summary, body=text, event_id=eid)
        return self.run(tx)

    def list_events(self, role, q):
        after = int(q.get("after") or 0)
        limit = max(1, min(int(q.get("limit") or 200), 500))
        sql, args = "SELECT sequence, data FROM events WHERE sequence > ?", [after]
        if q.get("task_id"):
            sql += " AND task_id=?"
            args.append(q["task_id"])
        sql += " ORDER BY sequence LIMIT ?"
        with self.lock:
            rows = self.db.execute(sql, args + [limit + 1]).fetchall()
            first = self.db.execute("SELECT MIN(sequence) m, MAX(sequence) x FROM events").fetchone()
        evs = []
        for r in rows[:limit]:
            e = json.loads(r["data"]) | {"sequence": r["sequence"]}
            if role in ("operator", "observer") or e["actor"] == role or e.get("recipient") == role:
                evs.append(e)
        cursor = rows[min(len(rows), limit) - 1]["sequence"] if rows else after
        return {"events": evs, "next_after": cursor, "has_more": len(rows) > limit,
                "oldest_sequence": first["m"], "latest_sequence": first["x"],
                "truncated": bool(first["m"] and after and after < first["m"] - 1)}

    def agents(self):
        with self.lock:
            rows = self.db.execute("SELECT component, role, last_seen FROM agents ORDER BY component").fetchall()
        return {"agents": [dict(r) for r in rows], "now": iso(now())}

    def metrics(self, q):
        frm, to = q.get("from") or "0000", q.get("to") or "9999"
        with self.lock:
            rows = self.db.execute("SELECT data FROM tasks WHERE created_at BETWEEN ? AND ?", (frm, to)).fetchall()
        ts = [json.loads(r["data"]) for r in rows]
        by = lambda k: {s: sum(1 for t in ts if t[k] == s) for s in sorted({t[k] for t in ts})}
        qwait = [(parse_iso(t["claimed_at"]) - parse_iso(t["created_at"])).total_seconds() for t in ts if t.get("claimed_at")]
        exe = [(parse_iso(t["finished_at"]) - parse_iso(t["claimed_at"])).total_seconds() for t in ts if t.get("finished_at") and t.get("claimed_at")]
        avg = lambda xs: round(sum(xs) / len(xs), 1) if xs else None
        return {"from": q.get("from"), "to": q.get("to"), "total": len(ts), "by_status": by("status"),
                "by_direction": self._dir(ts),
                "queue_seconds_avg": avg(qwait), "queue_samples": len(qwait),
                "exec_seconds_avg": avg(exe), "exec_samples": len(exe),
                "basis": "queue = claimed_at - created_at (1º claim); exec = finished_at - claimed_at"}

    @staticmethod
    def _dir(ts):
        out = {}
        for t in ts:
            k = f"{t['created_by']}->{t['target']}"
            out[k] = out.get(k, 0) + 1
        return out

    # -- artifacts -----------------------------------------------------------
    def upload(self, role, tid, name, data_stream, length, lease_token):
        if role not in ("claude", "muse", "runner"):
            raise ApiError(403, "forbidden", "role cannot upload")
        name = os.path.basename((name or "").replace("\\", "/"))
        name = re.sub(r"[^A-Za-z0-9._\-]", "_", name)[:120]
        ext = os.path.splitext(name)[1].lower()
        if not name or name.startswith(".") or ext not in ARTIFACT_EXT:
            raise ApiError(422, "artifact_type", f"allowed extensions: {sorted(ARTIFACT_EXT)}")
        if length > MAX_ARTIFACT:
            raise ApiError(413, "too_large", "artifact exceeds 20 MiB")
        with self.lock:
            row, t = self._load(tid)
            is_exec = role in EXECUTORS[t["target"]]
            if not (is_exec or t["created_by"] == role):
                raise ApiError(404, "not_found", "task not found")
            if is_exec:
                self._check_lease(row, t, lease_token)
            elif t["status"] != "pending":
                raise ApiError(409, "invalid_state", "requester can attach inputs only while pending")
            used = self.db.execute("SELECT COALESCE(SUM(size_bytes),0) s FROM artifacts WHERE task_id=?", (tid,)).fetchone()["s"]
            if used + length > MAX_TASK_ARTIFACTS:
                raise ApiError(413, "too_large", "task artifact quota (50 MiB) exceeded")
        aid = uuid.uuid4().hex
        tmp = os.path.join(self.artifact_dir, "tmp", aid)
        h, size = hashlib.sha256(), 0
        with open(tmp, "wb") as f:
            while size < length:
                chunk = data_stream.read(min(65536, length - size))
                if not chunk:
                    break
                size += len(chunk)
                h.update(chunk)
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
        if size != length:
            os.remove(tmp)
            raise ApiError(400, "incomplete_upload", "body shorter than Content-Length")
        digest = h.hexdigest()
        os.replace(tmp, os.path.join(self.artifact_dir, aid))

        def tx():
            row, t = self._load(tid)
            rec = {"id": aid, "task_id": tid, "attempt": t["attempt"], "name": name, "mime_type": ARTIFACT_EXT[ext],
                   "size_bytes": size, "sha256": digest, "uploaded_by": role, "created_at": iso(now())}
            self.db.execute("INSERT INTO artifacts VALUES(:id,:task_id,:attempt,:name,:mime_type,:size_bytes,:sha256,:uploaded_by,:created_at)", rec)
            if role not in EXECUTORS[t["target"]]:
                t["inputs"] = t["inputs"] + [{"artifact_id": aid, "name": name, "sha256": digest}]
                self._save(t)
            self._event(role, "task.progress", t, summary=f"artefato publicado: {name} ({size} B)", metadata={"artifact_id": aid, "sha256": digest})
            return rec
        try:
            return self.run(tx)
        except BaseException:
            os.remove(os.path.join(self.artifact_dir, aid))
            raise

    def artifact(self, role, tid, aid):
        if not re.fullmatch(r"[0-9a-f]{32}", aid or ""):
            raise ApiError(404, "not_found", "artifact not found")
        self.get_task(role, tid)  # authorization
        with self.lock:
            a = self.db.execute("SELECT * FROM artifacts WHERE id=? AND task_id=?", (aid, tid)).fetchone()
        if not a:
            raise ApiError(404, "not_found", "artifact not found")
        path = os.path.join(self.artifact_dir, aid)
        if not os.path.isfile(path):
            raise ApiError(410, "artifact_gone", "artifact file missing on server")
        return dict(a), path


def load_tokens():
    """Role tokens from env: BRIDGE_TOKEN_<ROLE>. Legacy BRIDGE_TOKEN maps to 'claude' only if BRIDGE_LEGACY_ROLE set."""
    toks = {}
    for r in ROLES:
        v = os.environ.get(f"BRIDGE_TOKEN_{r.upper()}")
        if v:
            if len(v) < 24:
                raise SystemExit(f"BRIDGE_TOKEN_{r.upper()} too short (min 24 chars)")
            toks[sha(v)] = r
    legacy = os.environ.get("BRIDGE_LEGACY_ROLE")
    if legacy in ROLES and os.environ.get("BRIDGE_TOKEN"):
        toks.setdefault(sha(os.environ["BRIDGE_TOKEN"]), legacy)
    return toks


class Handler(BaseHTTPRequestHandler):
    server_version = "MuseBridge/2"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, obj=None, raw=None, headers=None):
        # stored text may hold lone surrogates from mis-decoded client input; never fail the response
        body = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode("utf-8", "replace")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8" if raw is None else "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Request-Id", self.rid)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _auth(self):
        h = self.headers.get("Authorization", "")
        tok = h[7:] if h.startswith("Bearer ") else ""
        role = None
        th = sha(tok) if tok else ""
        for k, r in self.server.tokens.items():
            if tok and hmac.compare_digest(k, th):
                role = r
        if not role:
            raise ApiError(401, "unauthorized", "missing or invalid token")
        comp = self.headers.get("X-Component", "")
        self.server.store.touch_agent(role, comp if COMPONENT_RE.match(comp) else "")
        return role

    def _json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ApiError(413, "too_large", "body too large")
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            raise ApiError(400, "invalid_json", "malformed JSON")

    def _dispatch(self, method):
        self.rid = uuid.uuid4().hex[:16]
        t0 = time.time()
        u = urlparse(self.path)
        parts = [p for p in u.path.split("/") if p]
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        st = self.server.store
        role = "-"
        try:
            if method == "GET" and parts == ["health"]:
                return self._send(200, {"status": "ok", "service": "muse-bridge", "schema_version": SCHEMA_VERSION})
            role = self._auth()
            st.maintain()
            if method == "POST" and parts == ["task"]:
                t, created = st.create_task(role, self._json())
                return self._send(201 if created else 200, {"task_id": t["id"], "status": t["status"], "trace_id": t["trace_id"], "created": created})
            if method == "GET" and parts == ["tasks"]:
                return self._send(200, st.list_tasks(role, q))
            if method == "GET" and len(parts) == 2 and parts[0] in ("task", "result"):
                return self._send(200, st.get_task(role, parts[1]) if parts[0] == "task" else st.result(role, parts[1]))
            if method == "GET" and parts == ["events"]:
                return self._send(200, st.list_events(role, q))
            if method == "GET" and parts == ["agents", "status"]:
                if role not in ("operator", "observer"):
                    raise ApiError(403, "forbidden", "observer/operator only")
                return self._send(200, st.agents())
            if method == "GET" and parts == ["metrics"]:
                if role not in ("operator", "observer"):
                    raise ApiError(403, "forbidden", "observer/operator only")
                return self._send(200, st.metrics(q))
            if len(parts) >= 3 and parts[0] == "task":
                tid, action = parts[1], parts[2]
                if method == "POST" and len(parts) == 3:
                    if action == "claim":
                        return self._send(200, st.claim(role, tid))
                    if action == "heartbeat":
                        return self._send(200, st.heartbeat(role, tid, self._json()))
                    if action == "result":
                        return self._send(200, st.finish(role, tid, self._json()))
                    if action == "retry":
                        return self._send(200, st.retry(role, tid))
                    if action == "events":
                        return self._send(201, st.post_event(role, tid, self._json()))
                    if action == "artifacts":
                        n = int(self.headers.get("Content-Length") or -1)
                        if n < 0:
                            raise ApiError(411, "length_required", "Content-Length required")
                        rec = st.upload(role, tid, q.get("name"), self.rfile, n, self.headers.get("X-Lease-Token"))
                        return self._send(201, rec)
                if method == "GET" and action == "artifacts" and len(parts) == 4:
                    meta, path = st.artifact(role, tid, parts[3])
                    with open(path, "rb") as f:
                        data = f.read()
                    st.run(lambda: st._event(role, "task.progress", st._load(tid)[1], summary=f"artefato baixado: {meta['name']}", metadata={"artifact_id": meta["id"]}))
                    return self._send(200, raw=data, headers={
                        "Content-Disposition": f'attachment; filename="{meta["name"]}"',
                        "X-Artifact-Sha256": meta["sha256"], "Content-Security-Policy": "sandbox"})
            raise ApiError(404, "not_found", "route not found")
        except ApiError as e:
            self._send(e.status, {"error": {"code": e.code, "message": e.message, "retryable": e.retry}, "request_id": self.rid})
        except Exception as e:  # never leak internals
            log("internal error", self.rid, type(e).__name__, e)
            self._send(500, {"error": {"code": "internal", "message": "internal error", "retryable": True}, "request_id": self.rid})
        finally:
            if self.server.access_log:
                log(f"req={self.rid} {method} {u.path} principal={role} ms={int((time.time() - t0) * 1000)}")

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")


def make_server(host, port, data_dir, tokens, lease_seconds=180, access_log=True):
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    srv.store = Store(data_dir, lease_seconds)
    srv.tokens = tokens
    srv.access_log = access_log
    return srv


def main():
    load_env()
    # comma list, e.g. "127.0.0.1,<PC_TAILNET_IP>": loopback for MCP/dashboard + tailnet for Muse; one shared Store
    hosts = [h.strip() for h in os.environ.get("BRIDGE_BIND_HOST", "127.0.0.1").split(",") if h.strip()]
    port = int(os.environ.get("BRIDGE_PORT", "8765"))
    data = os.environ.get("BRIDGE_DATA_DIR") or os.path.join(ROOT, "data")
    tokens = load_tokens()
    if not tokens:
        raise SystemExit("no BRIDGE_TOKEN_<ROLE> configured; see config/env.example")
    if any(h in ("0.0.0.0", "::") for h in hosts) and os.environ.get("BRIDGE_ALLOW_WILDCARD_BIND") != "1":
        raise SystemExit("refusing wildcard bind; set BRIDGE_BIND_HOST to 127.0.0.1 and/or the Tailscale IP")
    first = make_server(hosts[0], port, data, tokens, int(os.environ.get("BRIDGE_LEASE_SECONDS", "180")))
    for h in hosts[1:]:
        s = ThreadingHTTPServer((h, port), Handler)
        s.daemon_threads, s.store, s.tokens, s.access_log = True, first.store, tokens, True
        threading.Thread(target=s.serve_forever, daemon=True).start()
    log(f"bridge listening on {','.join(hosts)}:{port} roles={sorted(set(tokens.values()))} data={data}")
    first.serve_forever()


if __name__ == "__main__":
    main()
