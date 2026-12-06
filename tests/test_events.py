import unittest

from helpers import BridgeCase
from bridgelib import BridgeError


class Events(BridgeCase):
    def test_q24_q26_cursor_dedupe_restart(self):
        for i in range(5):
            self.new_task(title=f"e{i}")
        o = self.c("observer")
        page1 = o.request("GET", "/events?after=0&limit=2")
        self.assertTrue(page1["has_more"])
        seqs = [e["sequence"] for e in page1["events"]]
        after = page1["next_after"]
        rest = []
        while True:
            p = o.request("GET", f"/events?after={after}&limit=2")
            rest += [e["sequence"] for e in p["events"]]
            after = p["next_after"]
            if not p["has_more"]:
                break
        allseq = seqs + rest
        self.assertEqual(allseq, sorted(set(allseq)))  # monotonic, no duplicates
        self.assertEqual(len(allseq), 5)
        self.stop()
        self.start()
        self.assertEqual([e["sequence"] for e in self.c("observer").request("GET", "/events")["events"]], allseq)
        self.assertEqual(self.c("observer").request("GET", f"/events?after={after}")["events"], [])

    def test_event_idempotency_and_scope(self):
        tid = self.new_task()["task_id"]
        c = self.c("claude")
        e1 = c.request("POST", f"/task/{tid}/events", {"event_id": "msg-001", "type": "task.message", "summary": "oi"})
        e2 = c.request("POST", f"/task/{tid}/events", {"event_id": "msg-001", "type": "task.message", "summary": "oi"})
        self.assertEqual(e1["sequence"], e2["sequence"])
        with self.assertRaises(BridgeError) as cm:
            c.request("POST", f"/task/{tid}/events", {"event_id": "msg-001", "type": "task.message", "summary": "outro"})
        self.assertEqual(cm.exception.status, 409)
        with self.assertRaises(BridgeError) as cm:  # forging bridge-only types
            c.request("POST", f"/task/{tid}/events", {"event_id": "x-002", "type": "task.result"})
        self.assertEqual(cm.exception.status, 422)
        with self.assertRaises(BridgeError) as cm:  # wake without lease
            self.c("muse").request("POST", f"/task/{tid}/events", {"event_id": "w-1", "type": "worker.wake_confirmed"})
        self.assertEqual(cm.exception.status, 409)
        ev = self.c("observer").request("GET", f"/events?task_id={tid}")["events"]
        self.assertEqual(ev[-1]["actor"], "claude")  # actor from credential, not payload

    def test_q27_agents_signal(self):
        self.c("muse", "poller").request("GET", "/tasks")
        a = {x["component"]: x for x in self.c("observer").request("GET", "/agents/status")["agents"]}
        self.assertIn("muse:poller", a)
        self.assertNotIn("runner", a)  # never seen -> dashboard shows "sem sinal"

    def test_metrics_basis(self):
        tid = self.new_task()["task_id"]
        tok = self.c("muse").request("POST", f"/task/{tid}/claim")["lease_token"]
        self.c("muse").request("POST", f"/task/{tid}/result", {"lease_token": tok, "status": "done", "result": "x"})
        m = self.c("observer").request("GET", "/metrics")
        self.assertEqual((m["total"], m["by_status"], m["by_direction"], m["exec_samples"]), (1, {"done": 1}, {"claude->muse": 1}, 1))


if __name__ == "__main__":
    unittest.main()


class Surrogates(BridgeCase):
    def test_lone_surrogate_does_not_break_responses(self):
        import json as _j
        import urllib.request
        body = _j.dumps({"title": "x\udc81y", "objective": "o"}).encode()  # ASCII-escaped lone surrogate
        req = urllib.request.Request(self.url + "/task", data=body, method="POST",
                                     headers={"Authorization": "Bearer " + __import__("helpers").TOKENS["claude"], "Content-Type": "application/json"})
        tid = _j.loads(urllib.request.urlopen(req).read())["task_id"]
        self.assertIn("x", self.c("observer").request("GET", f"/task/{tid}")["title"])
        self.c("observer").request("GET", "/events")
