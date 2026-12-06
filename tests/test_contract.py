import threading
import time
import unittest

from helpers import BridgeCase
from bridgelib import BridgeError


class Contract(BridgeCase):
    def test_q02_invalid_payload(self):
        for bad in ({}, {"title": "x"}, {"title": "x", "objective": "y", "priority": "urgent"},
                    {"title": "x", "objective": "y", "target": "other"}, {"title": "x" * 300, "objective": "y"},
                    {"title": "x", "objective": "y", "id": "../../etc"}, {"title": "x", "objective": "y", "inputs": "notalist"}):
            with self.assertRaises(BridgeError) as cm:
                self.c("claude").request("POST", "/task", bad)
            self.assertIn(cm.exception.status, (400, 413, 422))
        self.assertEqual(self.c("observer").request("GET", "/tasks")["tasks"], [])

    def test_q03_idempotency(self):
        a = self.new_task(idempotency_key="k1")
        b = self.new_task(idempotency_key="k1")
        self.assertEqual(a["task_id"], b["task_id"])
        self.assertTrue(a["created"])
        self.assertFalse(b["created"])
        with self.assertRaises(BridgeError) as cm:
            self.new_task(idempotency_key="k1", objective="diferente")
        self.assertEqual(cm.exception.status, 409)

    def test_q04_concurrent_claims(self):
        tid = self.new_task()["task_id"]
        wins, errs = [], []

        def go():
            try:
                wins.append(self.c("muse").request("POST", f"/task/{tid}/claim"))
            except BridgeError as e:
                errs.append(e.status)
        ts = [threading.Thread(target=go) for _ in range(10)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(wins), 1)
        self.assertEqual(set(errs), {409})

    def test_q06_auth_and_roles(self):
        tid = self.new_task()["task_id"]
        for role in (None,):
            with self.assertRaises(BridgeError) as cm:
                self.c(role).request("GET", "/tasks")
            self.assertEqual(cm.exception.status, 401)
        for role, method, path in (("claude", "POST", f"/task/{tid}/claim"), ("observer", "POST", "/task"),
                                   ("runner", "POST", f"/task/{tid}/claim"), ("claude", "POST", f"/task/{tid}/retry"),
                                   ("claude", "GET", "/agents/status")):
            with self.assertRaises(BridgeError) as cm:
                self.c(role).request(method, path, {"title": "a", "objective": "b"} if path == "/task" else {})
            self.assertEqual(cm.exception.status, 403, (role, path))
        with self.assertRaises(BridgeError) as cm:  # claude cannot delegate to itself
            self.new_task(target="claude")
        self.assertEqual(cm.exception.status, 403)
        self.assertEqual(self.c("observer").request("GET", f"/task/{tid}")["status"], "pending")

    def test_lifecycle_and_result_idempotent(self):
        tid = self.new_task()["task_id"]
        m = self.c("muse")
        cl = m.request("POST", f"/task/{tid}/claim")
        tok = cl["lease_token"]
        self.assertNotIn("lease", str(self.c("observer").request("GET", f"/task/{tid}")).replace("lease_expires_at", ""))
        m.request("POST", f"/task/{tid}/heartbeat", {"lease_token": tok, "progress": "lendo"})
        body = {"lease_token": tok, "status": "done", "result": "ok"}
        r1 = m.request("POST", f"/task/{tid}/result", body)
        r2 = m.request("POST", f"/task/{tid}/result", body)
        self.assertFalse(r1["duplicate"])
        self.assertTrue(r2["duplicate"])
        with self.assertRaises(BridgeError) as cm:
            m.request("POST", f"/task/{tid}/result", dict(body, result="outro"))
        self.assertEqual(cm.exception.status, 409)
        res = self.c("claude").request("GET", f"/result/{tid}")
        self.assertEqual((res["status"], res["result"]), ("done", "ok"))


class Lease(BridgeCase):
    lease_seconds = 1

    def test_q05_expired_lease_cannot_finish(self):
        tid = self.new_task()["task_id"]
        m = self.c("muse")
        tok = m.request("POST", f"/task/{tid}/claim")["lease_token"]
        time.sleep(2.2)
        with self.assertRaises(BridgeError) as cm:
            m.request("POST", f"/task/{tid}/result", {"lease_token": tok, "status": "done", "result": "late"})
        self.assertEqual(cm.exception.status, 409)
        t = self.c("observer").request("GET", f"/task/{tid}")
        self.assertEqual(t["status"], "blocked")  # not retry_safe -> blocked, never silently re-run
        self.assertEqual(t["error"]["code"], "lease_expired")
        # operator retry -> pending -> new claim works; old token still refused
        self.c("operator").request("POST", f"/task/{tid}/retry")
        tok2 = m.request("POST", f"/task/{tid}/claim")["lease_token"]
        with self.assertRaises(BridgeError):
            m.request("POST", f"/task/{tid}/result", {"lease_token": tok, "status": "done", "result": "x"})
        self.assertEqual(m.request("POST", f"/task/{tid}/result", {"lease_token": tok2, "status": "done", "result": "x"})["task"]["attempt"], 2)

    def test_retry_safe_requeues(self):
        tid = self.new_task(retry_safe=True)["task_id"]
        self.c("muse").request("POST", f"/task/{tid}/claim")
        time.sleep(2.2)
        self.assertEqual(self.c("observer").request("GET", f"/task/{tid}")["status"], "pending")


class Restart(BridgeCase):
    def test_q08_restart_during_claim(self):
        tid = self.new_task()["task_id"]
        tok = self.c("muse").request("POST", f"/task/{tid}/claim")["lease_token"]
        self.stop()
        self.start()  # same data dir
        t = self.c("observer").request("GET", f"/task/{tid}")
        self.assertEqual((t["status"], t["attempt"]), ("doing", 1))
        self.c("muse").request("POST", f"/task/{tid}/result", {"lease_token": tok, "status": "done", "result": "after restart"})
        self.assertEqual(self.c("claude").request("GET", f"/result/{tid}")["result"], "after restart")


class Safety(BridgeCase):
    def test_q14_external_effects_blocked(self):
        r = self.new_task(external_effects=True, approval_required=False)
        self.assertEqual(r["status"], "blocked")
        with self.assertRaises(BridgeError) as cm:
            self.c("muse").request("POST", f"/task/{r['task_id']}/claim")
        self.assertEqual(cm.exception.status, 409)
        with self.assertRaises(BridgeError):  # operator retry also refused without approval mechanism
            self.c("operator").request("POST", f"/task/{r['task_id']}/retry")
        self.assertEqual(self.c("muse").request("GET", "/tasks?status=pending")["tasks"], [])

    def test_q15_depth_cycle_children(self):
        root = self.new_task()["task_id"]
        m = self.c("muse")
        m.request("POST", f"/task/{root}/claim")
        child = self.new_task("muse", parent_task_id=root, target="claude", objective="revisar trecho")["task_id"]
        with self.assertRaises(BridgeError):  # claude can't create children for a muse-executed parent
            self.new_task("claude", parent_task_id=root)
        rn = self.c("runner")
        rn.request("POST", f"/task/{child}/claim")
        grand = self.new_task("claude", parent_task_id=child, objective="sub")["task_id"]
        m.request("POST", f"/task/{grand}/claim")
        with self.assertRaises(BridgeError) as cm:
            self.new_task("muse", parent_task_id=grand, target="claude", objective="deeper")
        self.assertEqual(cm.exception.code, "depth_exceeded")
        with self.assertRaises(BridgeError) as cm:  # cycle: same objective back to same executor
            self.new_task("claude", parent_task_id=child, objective="Verificar algo sem efeitos externos")
        self.assertEqual(cm.exception.code, "delegation_cycle")
        for i in range(2):
            self.new_task("claude", parent_task_id=child, objective=f"sub{i}")
        with self.assertRaises(BridgeError) as cm:
            self.new_task("claude", parent_task_id=child, objective="sub-extra")
        self.assertEqual(cm.exception.code, "too_many_children")

    def test_q16_secrets_redacted(self):
        tid = self.new_task(context="use token=supersecretvalue123 e sk-ant-abcdefghijklmnop")["task_id"]
        evs = str(self.c("observer").request("GET", f"/events?task_id={tid}"))
        self.assertNotIn("sk-ant-abcdefghijklmnop", evs)
        tok = self.c("muse").request("POST", f"/task/{tid}/claim")["lease_token"]
        self.c("muse").request("POST", f"/task/{tid}/result", {"lease_token": tok, "status": "done", "result": "Bearer abcdefghijklmnopqrstu"})
        dump = str(self.c("observer").request("GET", f"/task/{tid}")) + str(self.c("observer").request("GET", "/events"))
        self.assertNotIn("abcdefghijklmnopqrstu", dump)
        self.assertNotIn(tok, dump)

    def test_q20_light_load(self):
        ids = [self.new_task(idempotency_key=f"load-{i}", title=f"t{i}")["task_id"] for i in range(10)]
        m = self.c("muse")
        claimed = []

        def worker():
            while True:
                pend = m.request("GET", "/tasks?target=muse&status=pending&limit=50")["tasks"]
                if not pend:
                    return
                for t in pend:
                    try:
                        tok = m.request("POST", f"/task/{t['id']}/claim")["lease_token"]
                    except BridgeError:
                        continue
                    claimed.append(t["id"])
                    m.request("POST", f"/task/{t['id']}/result", {"lease_token": tok, "status": "done", "result": t["id"]})
        ts = [threading.Thread(target=worker) for _ in range(3)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(claimed), sorted(ids))  # no loss, no double execution
        for tid in ids:
            r = self.c("claude").request("GET", f"/result/{tid}")
            self.assertEqual((r["status"], r["result"], r["attempt"]), ("done", tid, 1))


if __name__ == "__main__":
    unittest.main()
