"""Muse side: poll central bridge, claim, mirror into local inbox, heartbeat, wake/message events.

Outbound-only. Single instance per worker (lock file).
  python3 muse/poll_remote.py poll            # one poll cycle -> {"remote_pending": N, "imported": N}
  python3 muse/poll_remote.py loop            # poll + heartbeat + sync forever
  python3 muse/poll_remote.py wake <task_id>  # worker confirms it woke up for the task
  python3 muse/poll_remote.py message <task_id> "<text>"   # public update to Claude
  python3 muse/poll_remote.py heartbeat [progress]
"""
import json
import os
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "lib"))
from bridgelib import load_env, BridgeClient, BridgeError, log, ROOT  # noqa: E402


def dirs():
    base = os.environ.get("MUSE_QUEUE_DIR") or os.path.join(ROOT, "queue")
    d = {k: os.path.join(base, k) for k in ("inbox", "doing", "done", "blocked", "outbox", "sent", "leases")}
    for p in d.values():
        os.makedirs(p, exist_ok=True)
    return d


def write_atomic(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    if path.endswith(".lease.json"):
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def lease_path(d, tid):
    return os.path.join(d["leases"], f"{tid}.lease.json")


def client():
    return BridgeClient(token=os.environ.get("BRIDGE_TOKEN_MUSE") or os.environ.get("BRIDGE_TOKEN", ""), component="poller")


def poll_once(c=None, d=None):
    c, d = c or client(), d or dirs()
    pending = c.request("GET", "/tasks?target=muse&status=pending&limit=20")["tasks"]
    imported = 0
    for t in sorted(pending, key=lambda t: ({"high": 0, "normal": 1, "low": 2}[t["priority"]], t["created_at"])):
        if os.path.exists(lease_path(d, t["id"])):
            continue  # already ours locally
        try:
            r = c.request("POST", f"/task/{t['id']}/claim")
        except BridgeError as e:
            if e.status == 409:
                continue
            raise
        # claim before import; lease stored apart from the task file
        write_atomic(lease_path(d, t["id"]), {"task_id": t["id"], "lease_token": r["lease_token"], "attempt": r["attempt"]})
        task = dict(r["task"], _origin=c.url, _attempt=r["attempt"])
        write_atomic(os.path.join(d["inbox"], f"{t['id']}.json"), task)
        imported += 1
        log("imported", t["id"], "attempt", r["attempt"])
    return {"remote_pending": len(pending), "imported": imported}


def _lease(d, tid):
    p = lease_path(d, tid)
    if not os.path.exists(p):
        raise SystemExit(f"no local lease for {tid}")
    return read(p)["lease_token"]


def post_event(c, d, tid, type_, summary, body="", event_id=None):
    return c.request("POST", f"/task/{tid}/events", {
        "event_id": event_id or f"{type_.replace('.', '-')}-{uuid.uuid4().hex[:12]}", "type": type_,
        "summary": summary, "body": body, "lease_token": _lease(d, tid)})


def heartbeat_all(c=None, d=None, progress=None):
    c, d = c or client(), d or dirs()
    out = {}
    for f in os.listdir(d["leases"]):
        tid = f[:-len(".lease.json")]
        if os.path.exists(os.path.join(d["outbox"], f"{tid}.json")) or os.path.exists(os.path.join(d["sent"], f"{tid}.json")):
            continue
        try:
            r = c.request("POST", f"/task/{tid}/heartbeat", {"lease_token": read(os.path.join(d["leases"], f))["lease_token"], "progress": progress})
            out[tid] = r["lease_expires_at"]
        except BridgeError as e:
            out[tid] = f"{e.status} {e.code}"
            if e.code in ("lease_invalid", "lease_expired", "invalid_state"):
                # lost lease: stop new effects, keep local data for manual reconciliation
                log("LEASE LOST", tid, e.code, "- stop work on this task; data preserved")
                os.replace(os.path.join(d["leases"], f), os.path.join(d["blocked"], f"{tid}.lost-lease.json"))
    return out


def pid_alive(pid):
    if os.name == "nt":  # os.kill(pid, 0) terminates processes on Windows; poller runs on Linux
        return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return True  # exists but not ours / cannot tell: be safe


def acquire_lock(lock):
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return
        except FileExistsError:
            try:
                pid = int(open(lock).read().strip() or 0)
            except (OSError, ValueError):
                pid = 0
            if pid and pid_alive(pid):
                raise SystemExit(f"another poller is running (pid {pid})")
            log("removing stale poller lock", lock, "pid", pid)
            os.remove(lock)
    raise SystemExit("could not acquire poller lock")


def main():
    load_env()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "poll"
    d = dirs()
    c = client()
    if cmd == "poll":
        print(json.dumps(poll_once(c, d)))
    elif cmd == "heartbeat":
        print(json.dumps(heartbeat_all(c, d, sys.argv[2] if len(sys.argv) > 2 else None)))
    elif cmd == "wake":
        tid = sys.argv[2]
        print(json.dumps(post_event(c, d, tid, "worker.wake_confirmed", "Muse acordou e iniciou a tarefa", event_id=f"wake-{tid[:36]}-a{read(lease_path(d, tid))['attempt']}")))
    elif cmd == "delegate":  # delegate <project_id> <title> <objective> -> task for Claude Code runner
        import uuid as _u
        print(json.dumps(c.request("POST", "/task", {"target": "claude", "project_id": sys.argv[2], "title": sys.argv[3],
                                                     "objective": sys.argv[4], "idempotency_key": os.environ.get("IDEMPOTENCY_KEY") or str(_u.uuid4())})))
    elif cmd == "fetch":  # fetch <task_id>: download input artifacts to queue/files/<id>/inputs, verify SHA-256
        import hashlib
        tid = sys.argv[2]
        t = c.request("GET", f"/task/{tid}")
        out_dir = os.path.join(os.path.dirname(d["inbox"]), "files", tid, "inputs")
        os.makedirs(out_dir, exist_ok=True)
        got = []
        for inp in t.get("inputs", []):
            if not isinstance(inp, dict) or "artifact_id" not in inp:
                continue
            data = c.request("GET", f"/task/{tid}/artifacts/{inp['artifact_id']}")
            ok = hashlib.sha256(data).hexdigest() == inp["sha256"]
            name = os.path.basename(inp["name"])
            if ok:
                with open(os.path.join(out_dir, name), "wb") as f:
                    f.write(data)
            got.append({"name": name, "sha256_ok": ok, "size": len(data)})
        print(json.dumps(got))
    elif cmd == "message":
        print(json.dumps(post_event(c, d, sys.argv[2], "task.message", sys.argv[3][:500], sys.argv[3])))
    elif cmd == "loop":
        lock = os.path.join(d["leases"], "..", "poller.lock")
        acquire_lock(lock)
        import signal
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # systemctl stop -> run finally, free lock
        import sync_results
        poll_s = float(os.environ.get("BRIDGE_POLL_SECONDS", "30"))
        hb_s = float(os.environ.get("BRIDGE_HEARTBEAT_SECONDS", "30"))
        last_hb, backoff = 0.0, poll_s
        try:
            while True:
                try:
                    log("poll", poll_once(c, d))
                    if time.time() - last_hb >= hb_s:
                        heartbeat_all(c, d)
                        last_hb = time.time()
                    sync_results.sync_all(c, d)
                    backoff = poll_s
                except (BridgeError, OSError) as e:
                    backoff = min(120.0, backoff * 2)
                    log("poll error", type(e).__name__, e, f"backoff {backoff:.0f}s")
                time.sleep(backoff)
        finally:
            os.remove(lock)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
