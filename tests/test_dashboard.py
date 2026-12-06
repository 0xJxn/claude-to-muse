import http.client
import json
import os
import threading
import unittest
from urllib.parse import quote

from helpers import BridgeCase, TOKENS
from bridgelib import BridgeClient
import server as dash  # dashboard/server.py


class Dashboard(BridgeCase):
    def setUp(self):
        super().setUp()
        self.d = dash.make_server(0, BridgeClient(self.url, TOKENS["observer"], component="dashboard"), "nonce-123")
        self.port = self.d.server_address[1]
        self.d.allowed_hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        threading.Thread(target=self.d.serve_forever, daemon=True).start()
        self.cookie = None

    def tearDown(self):
        self.d.shutdown()
        self.d.server_close()
        super().tearDown()

    def get(self, path, method="GET", headers=None, login=True):
        if login and not self.cookie:
            r = self.get("/login?t=nonce-123", login=False)
            self.cookie = r[2]["Set-Cookie"].split(";")[0]
        h = {"Host": f"127.0.0.1:{self.port}"}
        if self.cookie and login:
            h["Cookie"] = self.cookie
        h.update(headers or {})
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, headers=h)
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body, dict(r.getheaders())

    def test_q21_bind_session_no_secret(self):
        self.assertEqual(self.d.server_address[0], "127.0.0.1")
        self.assertEqual(self.get("/", login=False)[0], 401)
        st, body, h = self.get("/")
        self.assertEqual(st, 200)
        self.assertIn("default-src 'none'", h["Content-Security-Policy"])
        self.assertEqual(self.get("/login?t=nonce-123", login=False)[0], 403)  # one-time
        self.new_task(title="dash")
        for p in ("/", "/app.js", "/api/tasks", "/api/events", "/api/agents", "/api/metrics", "/api/health"):
            st, body, _ = self.get(p)
            self.assertEqual(st, 200, p)
            for tok in TOKENS.values():
                self.assertNotIn(tok.encode(), body)

    def test_q22_q23_matches_bridge_and_correlates(self):
        tid = self.new_task(title="corr")["task_id"]
        m = self.c("muse")
        tok = m.request("POST", f"/task/{tid}/claim")["lease_token"]
        m.request("POST", f"/task/{tid}/result", {"lease_token": tok, "status": "done", "result": "resp"})
        api = json.loads(self.get("/api/tasks?status=done")[1])
        canon = self.c("observer").request("GET", "/tasks?status=done")
        self.assertEqual([t["id"] for t in api["tasks"]], [t["id"] for t in canon["tasks"]])
        det = json.loads(self.get(f"/api/tasks/{tid}")[1])
        msgs = [(e["actor"], e["recipient"], e["type"]) for e in det["events"] if e["kind"] == "message"]
        self.assertEqual(msgs, [("claude", "muse", "task.requested"), ("muse", "claude", "task.result")])
        self.assertTrue(all(e["task_id"] == tid and e["trace_id"] == det["task"]["trace_id"] for e in det["events"]))
        self.assertNotIn("_final_lease", json.dumps(det))

    def test_q25_isolation(self):
        self.assertEqual(self.get("/", headers={"Host": "evil.com"})[0], 421)
        self.assertEqual(self.get("/api/tasks", headers={"Origin": "http://evil.com"})[0], 403)
        self.assertEqual(self.get("/api/tasks", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        for m in ("POST", "PUT", "DELETE"):
            self.assertEqual(self.get("/api/tasks", method=m)[0], 405)
        self.assertEqual(self.get("/api/tasks/" + quote("../etc"))[0], 404)
        self.assertEqual(self.get("/api/../../server.py")[0], 404)
        tid = self.new_task(title="<img src=x onerror=alert(1)>")["task_id"]
        body = self.get(f"/api/tasks/{tid}")[1]
        self.assertEqual(json.loads(body)["task"]["title"], "<img src=x onerror=alert(1)>")  # delivered as JSON data
        js = open(os.path.join(os.path.dirname(dash.__file__), "app.js"), encoding="utf-8").read()
        self.assertNotIn("innerHTML", js)

    def test_q28_artifact_by_id_only(self):
        tid = self.new_task()["task_id"]
        m = self.c("muse")
        tok = m.request("POST", f"/task/{tid}/claim")["lease_token"]
        rec = m.request("POST", f"/task/{tid}/artifacts?name=r.md", raw=b"# ok", headers={"X-Lease-Token": tok})
        m.request("POST", f"/task/{tid}/result", {"lease_token": tok, "status": "done", "artifacts": [rec["id"]]})
        st, body, h = self.get(f"/api/tasks/{tid}/artifacts/{rec['id']}")
        self.assertEqual((st, body), (200, b"# ok"))
        self.assertIn("attachment", h["Content-Disposition"])
        self.assertEqual(self.get(f"/api/tasks/{tid}/artifacts/{'0' * 32}")[0], 404)

    def test_q27_bridge_down_distinguishable(self):
        self.stop()
        st, body, _ = self.get("/api/health")
        self.assertEqual(st, 503)
        self.start()  # tearDown stops again


if __name__ == "__main__":
    unittest.main()
