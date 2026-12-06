"""Local read-only observability dashboard. Binds 127.0.0.1:8766 only.

Browser -> this backend (same origin, session cookie) -> bridge (observer token, read-only).
The observer token never reaches the browser.
  python dashboard/server.py      (prints a one-time login link)
"""
import hashlib
import json
import os
import re
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, urlencode

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "lib"))
from bridgelib import load_env, BridgeClient, BridgeError, redact, log  # noqa: E402

STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/styles.css": ("styles.css", "text/css; charset=utf-8")}
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
ID = re.compile(r"^[A-Za-z0-9_\-]{3,80}$")
SESSION_TTL = 12 * 3600


def scrub(obj):
    """Second redaction pass + drop anything resembling a lease/token field."""
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items() if "token" not in k.lower() and not k.startswith("_")}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return redact(obj) if isinstance(obj, str) else obj


class Dash(BaseHTTPRequestHandler):
    server_version = "MuseDashboard"
    sys_version = ""

    def log_message(self, *a):
        pass

    def send(self, status, body, ctype="application/json; charset=utf-8", extra=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8", "replace")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def guard(self):
        if self.headers.get("Host") not in self.server.allowed_hosts:
            self.send(421, {"error": "host not allowed"})
            return False
        origin = self.headers.get("Origin")
        if origin and origin not in {f"http://{h}" for h in self.server.allowed_hosts}:
            self.send(403, {"error": "origin not allowed"})
            return False
        if self.headers.get("Sec-Fetch-Site") in ("cross-site",):
            self.send(403, {"error": "cross-site request"})
            return False
        return True

    def session_ok(self):
        m = re.search(r"(?:^|;\s*)muse_dash=([A-Za-z0-9_\-]+)", self.headers.get("Cookie", ""))
        if not m:
            return False
        exp = self.server.sessions.get(hashlib.sha256(m.group(1).encode()).hexdigest())
        return bool(exp and exp > time.time())

    def do_POST(self):
        self.send(405, {"error": "read-only dashboard"}, extra={"Allow": "GET"})

    do_PUT = do_DELETE = do_PATCH = do_POST

    def do_GET(self):
        if not self.guard():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/login":
            t = q.get("t", "")
            if self.server.login_nonce and secrets.compare_digest(t, self.server.login_nonce):
                self.server.login_nonce = None  # one-time
                sid = secrets.token_urlsafe(32)
                self.server.sessions[hashlib.sha256(sid.encode()).hexdigest()] = time.time() + SESSION_TTL
                return self.send(303, b"", "text/plain", {"Location": "/", "Set-Cookie":
                                 f"muse_dash={sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_TTL}"})
            return self.send(403, b"Link de login invalido ou ja usado. Reinicie o painel para gerar outro.", "text/plain; charset=utf-8")
        if not self.session_ok():
            return self.send(401, b"Sessao ausente: use o link de login impresso no terminal do painel.", "text/plain; charset=utf-8")
        if u.path in STATIC:
            fn, ct = STATIC[u.path]
            with open(os.path.join(HERE, fn), "rb") as f:
                return self.send(200, f.read(), ct)
        if u.path.startswith("/api/"):
            return self.api(u.path[5:].split("/"), q)
        self.send(404, {"error": "not found"})

    def api(self, parts, q):
        c = self.server.bridge
        t0 = time.time()
        try:
            if parts == ["tasks"]:
                allowed = {k: q[k] for k in ("target", "status", "created_by", "project_id", "q", "limit", "cursor") if q.get(k)}
                data = c.request("GET", "/tasks?" + urlencode(allowed))
            elif len(parts) == 2 and parts[0] == "tasks" and ID.match(parts[1]):
                tid = parts[1]
                data = {"task": c.request("GET", f"/task/{tid}"),
                        "events": c.request("GET", "/events?" + urlencode({"task_id": tid, "limit": 500}))["events"]}
            elif len(parts) == 4 and parts[0] == "tasks" and parts[2] == "artifacts" and ID.match(parts[1]) and re.fullmatch(r"[0-9a-f]{32}", parts[3]):
                task = c.request("GET", f"/task/{parts[1]}")
                meta = next((a for a in task.get("artifacts", []) + task.get("inputs", []) if a.get("id", a.get("artifact_id")) == parts[3]), None)
                if not meta:
                    return self.send(404, {"error": "artifact not referenced by task"})
                raw = c.request("GET", f"/task/{parts[1]}/artifacts/{parts[3]}")
                name = re.sub(r"[^A-Za-z0-9._\-]", "_", meta.get("name", "artifact"))
                return self.send(200, raw, "application/octet-stream",
                                 {"Content-Disposition": f'attachment; filename="{name}"', "Content-Security-Policy": "sandbox"})
            elif parts == ["events"]:
                allowed = {k: q[k] for k in ("after", "limit", "task_id") if q.get(k)}
                data = c.request("GET", "/events?" + urlencode(allowed))
            elif parts == ["agents"]:
                data = c.request("GET", "/agents/status")
                data["cadence"] = {"poll_seconds": self.server.poll_s, "heartbeat_seconds": self.server.hb_s}
                data["runner_enabled"] = os.environ.get("CLAUDE_RUNNER_ENABLED", "false").lower() == "true"
            elif parts == ["metrics"]:
                data = c.request("GET", "/metrics?" + urlencode({k: q[k] for k in ("from", "to") if q.get(k)}))
            elif parts == ["health"]:
                h = BridgeClient(c.url, "").request("GET", "/health")
                data = {"bridge": h, "latency_ms": int((time.time() - t0) * 1000), "bridge_url": c.url,
                        "mode": "local" if re.match(r"https?://(127\.0\.0\.1|localhost)", c.url) else ("relay" if c.url.startswith("https") else "tailnet")}
            else:
                return self.send(404, {"error": "unknown api route"})
            return self.send(200, scrub(data))
        except BridgeError as e:
            return self.send(502, {"error": "bridge_error", "status": e.status, "code": e.code})
        except OSError as e:
            return self.send(503, {"error": "bridge_unreachable", "detail": type(e).__name__})


def make_server(port, bridge, nonce):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Dash)
    srv.daemon_threads = True
    srv.allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    srv.bridge = bridge
    srv.sessions = {}
    srv.login_nonce = nonce
    srv.poll_s = float(os.environ.get("BRIDGE_POLL_SECONDS", "30"))
    srv.hb_s = float(os.environ.get("BRIDGE_HEARTBEAT_SECONDS", "30"))
    return srv


def main():
    load_env()
    if os.environ.get("DASHBOARD_HOST", "127.0.0.1") != "127.0.0.1":
        raise SystemExit("dashboard binds only to 127.0.0.1")
    port = int(os.environ.get("DASHBOARD_PORT", "8766"))
    tok = os.environ.get("BRIDGE_TOKEN_OBSERVER")
    if not tok:
        raise SystemExit("BRIDGE_TOKEN_OBSERVER not set (read-only token for the dashboard)")
    nonce = secrets.token_urlsafe(24)
    srv = make_server(port, BridgeClient(token=tok, component="dashboard"), nonce)
    # the link is a one-time local login nonce, not a bridge credential
    print(f"Painel: http://127.0.0.1:{port}/login?t={nonce}", file=sys.stderr, flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
