import hashlib
import os
import unittest
from urllib.parse import quote

from helpers import BridgeCase
from bridgelib import BridgeError
import mcp_server


class Artifacts(BridgeCase):
    def claimed(self):
        tid = self.new_task()["task_id"]
        return tid, self.c("muse").request("POST", f"/task/{tid}/claim")["lease_token"]

    def up(self, tid, name, data, tok, role="muse"):
        return self.c(role).request("POST", f"/task/{tid}/artifacts?name={quote(name)}", raw=data, headers={"X-Lease-Token": tok} if tok else {})

    def test_q12_roundtrip_both_directions_local(self):
        # Claude -> Muse: requester attaches input while pending
        tid = self.new_task()["task_id"]
        data_in = "a,b\n1,2\n".encode()
        rec = self.up(tid, "in.csv", data_in, None, role="claude")
        got = self.c("muse").request("GET", f"/task/{tid}/artifacts/{rec['id']}")
        self.assertEqual(hashlib.sha256(got).hexdigest(), hashlib.sha256(data_in).hexdigest())
        # Muse -> Claude: executor output, downloaded to staging with hash check
        tok = self.c("muse").request("POST", f"/task/{tid}/claim")["lease_token"]
        data = ("relatório ✓\n" * 1000).encode()
        rec = self.up(tid, "rel.md", data, tok)
        self.c("muse").request("POST", f"/task/{tid}/result", {"lease_token": tok, "status": "done", "result": "ok", "artifacts": [rec["id"]]})
        staging = os.path.join(self.tmp, "staging")
        out = mcp_server.download_artifact(self.c("claude"), tid, rec["id"], staging)
        self.assertTrue(out["verified"])
        self.assertEqual(open(out["path"], "rb").read(), data)
        self.assertEqual(out["sha256"], hashlib.sha256(data).hexdigest())
        with self.assertRaises(FileExistsError):  # never overwrite
            mcp_server.download_artifact(self.c("claude"), tid, rec["id"], staging)

    def test_q13_traversal_types_size(self):
        tid, tok = self.claimed()
        rec = self.up(tid, "../../../etc/passwd.txt", b"x", tok)
        self.assertEqual(rec["name"], "passwd.txt")  # basename only; stored under server-generated id
        stored = os.listdir(self.srv.store.artifact_dir)
        self.assertIn(rec["id"], stored)
        for bad in ("evil.exe", "x.zip", ".hidden.txt", "noext", "a.sh"):
            with self.assertRaises(BridgeError) as cm:
                self.up(tid, bad, b"x", tok)
            self.assertEqual(cm.exception.status, 422, bad)
        before = set(os.listdir(self.srv.store.artifact_dir))
        try:  # server answers 413 before reading the body; the OS may abort the still-sending client
            self.up(tid, "big.txt", b"0" * (20 * 1024 * 1024 + 1), tok)
            self.fail("oversized upload accepted")
        except BridgeError as e:
            self.assertEqual(e.status, 413)
        except OSError:
            pass
        self.assertEqual(set(os.listdir(self.srv.store.artifact_dir)), before)
        with self.assertRaises(BridgeError) as cm:  # invalid lease
            self.up(tid, "ok.txt", b"x", "wrong")
        self.assertEqual(cm.exception.status, 409)
        with self.assertRaises(BridgeError):  # artifact id of path form
            self.c("claude").request("GET", f"/task/{tid}/artifacts/..%2F..%2Fbridge.db")
        self.assertFalse(any(n.startswith("..") for n in os.listdir(os.path.dirname(self.srv.store.artifact_dir))))

    def test_q28_missing_file_signaled(self):
        tid, tok = self.claimed()
        rec = self.up(tid, "a.txt", b"hi", tok)
        os.remove(os.path.join(self.srv.store.artifact_dir, rec["id"]))
        with self.assertRaises(BridgeError) as cm:
            self.c("claude").request("GET", f"/task/{tid}/artifacts/{rec['id']}")
        self.assertEqual(cm.exception.status, 410)


if __name__ == "__main__":
    unittest.main()
