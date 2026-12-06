"""Runner with a FAKE claude binary (local). Real Claude Code execution is a separate, opt-in check."""
import json
import os
import sys
import unittest
from unittest import mock

from helpers import BridgeCase
import runner

FAKE = r'''
import json, os, sys
args = sys.argv[1:]
assert "--allowedTools" in args and "Bash" in args[args.index("--disallowedTools"):]
open(os.path.join(os.getcwd(), "fake_ran.txt"), "w").write("cwd=" + os.getcwd())
assert not any(k.startswith("BRIDGE_TOKEN") for k in os.environ), "token leaked to session"
print(json.dumps({"result": "análise read-only concluída", "is_error": False}))
'''


class Runner(BridgeCase):
    def setUp(self):
        super().setUp()
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.proj)
        fake = os.path.join(self.tmp, "fake_claude.py")
        open(fake, "w", encoding="utf-8").write(FAKE)
        cfg = os.path.join(self.tmp, "projects.json")
        json.dump({"sandbox": {"path": self.proj}}, open(cfg, "w"))
        self.env = mock.patch.dict(os.environ, {"CLAUDE_PROJECTS_CONFIG": cfg, "CLAUDE_BIN": json.dumps([sys.executable, fake]),
                                                "BRIDGE_TOKEN_RUNNER": "should-not-leak"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        super().tearDown()

    def test_q19_disabled_and_allowlist(self):
        tid = self.new_task("muse", project_id="sandbox")["task_id"]
        other = self.new_task("muse", project_id="secretproj", title="fora")["task_id"]
        with mock.patch.dict(os.environ, {"CLAUDE_RUNNER_ENABLED": "false"}):
            self.assertEqual(runner.once(self.c("runner")), {"enabled": False, "processed": 0})
        self.assertEqual(self.c("observer").request("GET", f"/task/{tid}")["status"], "pending")
        with mock.patch.dict(os.environ, {"CLAUDE_RUNNER_ENABLED": "true"}):
            self.assertEqual(runner.once(self.c("runner"))["processed"], 1)
        self.assertEqual(self.c("observer").request("GET", f"/task/{other}")["status"], "pending")  # not allowlisted

    def test_q10_local_fake_binary(self):
        tid = self.new_task("muse", project_id="sandbox", title="Analisar projeto")["task_id"]
        with mock.patch.dict(os.environ, {"CLAUDE_RUNNER_ENABLED": "true"}):
            runner.once(self.c("runner"))
        r = self.c("muse").request("GET", f"/result/{tid}")  # result reachable by the requester (Muse)
        self.assertEqual((r["status"], r["result"]), ("done", "análise read-only concluída"))
        self.assertTrue(os.path.exists(os.path.join(self.proj, "fake_ran.txt")))
        types = [e["type"] for e in self.c("observer").request("GET", f"/events?task_id={tid}")["events"]]
        self.assertIn("worker.wake_confirmed", types)

    def test_write_tools_filtered(self):
        cmd = runner.build_cmd({"title": "t", "objective": "o"}, {"allowed_tools": ["Read", "Bash", "Edit"]})
        i = cmd.index("--allowedTools")
        self.assertEqual(cmd[i + 1:cmd.index("--disallowedTools")], ["Read"])


if __name__ == "__main__":
    unittest.main()
