"""Local E2E: real bridge + real Muse scripts (poll_remote / sync_results) in a temp queue. Not the remote VM."""
import json
import os
import unittest
from unittest import mock

from helpers import BridgeCase
import poll_remote
import sync_results


class Sync(BridgeCase):
    def setUp(self):
        super().setUp()
        self.q = os.path.join(self.tmp, "queue")
        os.environ["MUSE_QUEUE_DIR"] = self.q
        os.environ["MUSE_ARTIFACT_ROOT"] = os.path.join(self.q, "files")
        self.d = poll_remote.dirs()
        self.m = self.c("muse", "poller")

    def tearDown(self):
        os.environ.pop("MUSE_QUEUE_DIR", None)
        os.environ.pop("MUSE_ARTIFACT_ROOT", None)
        super().tearDown()

    def test_q09_local_e2e_same_id(self):
        tid = self.new_task(title="E2E local")["task_id"]
        self.assertEqual(poll_remote.poll_once(self.m, self.d), {"remote_pending": 1, "imported": 1})
        self.assertTrue(os.path.exists(os.path.join(self.d["inbox"], f"{tid}.json")))
        inbox = open(os.path.join(self.d["inbox"], f"{tid}.json")).read()
        self.assertNotIn("lease_token", inbox)
        poll_remote.post_event(self.m, self.d, tid, "worker.wake_confirmed", "acordou", event_id=f"wake-{tid}")
        poll_remote.post_event(self.m, self.d, tid, "task.message", "lendo docs")
        self.assertIn(tid, poll_remote.heartbeat_all(self.m, self.d, "50%"))
        os.makedirs(os.path.join(self.q, "files"), exist_ok=True)
        f = os.path.join(self.q, "files", "rel.md")
        open(f, "w").write("# relatório\n")
        json.dump({"status": "done", "result": "feito", "files": [f]}, open(os.path.join(self.d["outbox"], f"{tid}.json"), "w"))
        out = sync_results.sync_all(self.m, self.d)
        self.assertEqual(out[0]["status"], "done")
        r = self.c("claude").request("GET", f"/result/{tid}")
        self.assertEqual((r["id"], r["result"], len(r["artifacts"])), (tid, "feito", 1))
        types = [e["type"] for e in self.c("observer").request("GET", f"/events?task_id={tid}")["events"]]
        for t in ("task.requested", "task.claimed", "worker.wake_confirmed", "task.message", "task.result", "sync.ack"):
            self.assertIn(t, types)

    def test_q07_disconnect_before_and_after_publish(self):
        tid = self.new_task()["task_id"]
        poll_remote.poll_once(self.m, self.d)
        json.dump({"status": "done", "result": "r1"}, open(os.path.join(self.d["outbox"], f"{tid}.json"), "w"))
        # 1) network down before publish: outbox preserved
        down = mock.patch.object(self.m, "request", side_effect=OSError("network down"))
        with down, mock.patch("time.sleep"):
            out = sync_results.sync_all(self.m, self.d)
        self.assertIn("error", out[0])
        self.assertTrue(os.path.exists(os.path.join(self.d["outbox"], f"{tid}.json")))
        # 2) publish succeeds but ACK is lost (crash before moving outbox) -> replay is idempotent
        real = self.m.request
        lease = json.load(open(poll_remote.lease_path(self.d, tid)))["lease_token"]
        real("POST", f"/task/{tid}/result", {"lease_token": lease, "status": "done", "result": "r1", "artifacts": [], "error": None, "result_files": []})
        out = sync_results.sync_all(self.m, self.d)
        self.assertEqual(out[0], {"task_id": tid, "status": "done", "duplicate": True})
        evs = [e for e in self.c("observer").request("GET", f"/events?task_id={tid}")["events"] if e["type"] == "task.result"]
        self.assertEqual(len(evs), 1)  # no duplicated result

    def test_poll_dedupe(self):
        self.new_task()
        poll_remote.poll_once(self.m, self.d)
        self.assertEqual(poll_remote.poll_once(self.m, self.d)["imported"], 0)


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(os.name == "nt", "PID liveness check is POSIX-only (VM)")
class Lock(unittest.TestCase):
    def test_stale_lock_removed_live_lock_kept(self):
        import tempfile
        d = tempfile.mkdtemp()
        lock = os.path.join(d, "poller.lock")
        open(lock, "w").write("999999999")  # dead pid
        poll_remote.acquire_lock(lock)
        self.assertEqual(open(lock).read(), str(os.getpid()))
        with self.assertRaises(SystemExit):  # our own (alive) pid holds it
            poll_remote.acquire_lock(lock)
