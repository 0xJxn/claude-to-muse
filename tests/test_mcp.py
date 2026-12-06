import unittest.mock
import json
import os
import subprocess
import sys
import unittest

from helpers import BridgeCase, TOKENS, ROOT


class MCP(BridgeCase):
    def rpc(self, msgs):
        env = dict(os.environ, MUSE_BRIDGE_URL=self.url, BRIDGE_TOKEN_CLAUDE=TOKENS["claude"], BRIDGE_ENV_FILE=os.devnull)
        p = subprocess.run([sys.executable, os.path.join(ROOT, "claude", "mcp_server.py")],
                           input="\n".join(json.dumps(m) for m in msgs) + "\n", capture_output=True, text=True, env=env, timeout=30)
        lines = [l for l in p.stdout.splitlines() if l.strip()]
        return [json.loads(l) for l in lines], p.stderr  # json.loads fails if anything else hits stdout (Q16)

    def test_q01_protocol_and_tools(self):
        out, _ = self.rpc([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "delegate_to_muse", "arguments": {"title": "MCP", "objective": "teste", "idempotency_key": "mcp-1"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 5, "method": "bogus"},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "bridge_health", "arguments": {}}},
        ])
        self.assertEqual([o["id"] for o in out], [1, 2, 3, 4, 5, 6])  # notification got no response
        self.assertEqual(out[0]["result"]["protocolVersion"], "2025-06-18")
        names = {t["name"] for t in out[1]["result"]["tools"]}
        self.assertTrue({"delegate_to_muse", "get_muse_result", "list_muse_tasks"} <= names)
        tid = json.loads(out[2]["result"]["content"][0]["text"])["task_id"]
        self.assertEqual(out[3]["error"]["code"], -32602)
        self.assertEqual(out[4]["error"]["code"], -32601)
        self.assertIn('"auth": "ok"', out[5]["result"]["content"][0]["text"])
        out, _ = self.rpc([{"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "get_muse_result", "arguments": {"task_id": tid}}},
                           {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "list_muse_tasks", "arguments": {"status": "pending"}}}])
        self.assertEqual(json.loads(out[0]["result"]["content"][0]["text"])["status"], "pending")
        self.assertIn(tid, out[1]["result"]["content"][0]["text"])

    def test_q16_stdout_clean_on_errors(self):
        out, err = self.rpc([{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_muse_result", "arguments": {"task_id": "does-not-exist"}}},
                             "not json at all"])
        self.assertTrue(out[0]["result"]["isError"])
        self.assertEqual(out[1]["error"]["code"], -32600)
        self.assertNotIn(TOKENS["claude"], err)


if __name__ == "__main__":
    unittest.main()


class MuseToClaude(BridgeCase):
    def test_claude_answers_muse_task_via_mcp(self):
        import mcp_server
        tid = self.new_task("muse", target="claude", title="pergunta do Muse")["task_id"]
        with unittest.mock.patch.object(mcp_server, "client", lambda: self.c("claude")), \
             unittest.mock.patch.object(mcp_server, "ROOT", self.tmp):
            inbox = mcp_server.call_tool("muse_inbox", {"status": "pending"})
            self.assertEqual([t["id"] for t in inbox["tasks"]], [tid])
            r = mcp_server.call_tool("answer_muse_task", {"task_id": tid, "result": "resposta"})
            self.assertEqual((r["status"], r["duplicate"]), ("done", False))
            self.assertTrue(mcp_server.call_tool("answer_muse_task", {"task_id": tid, "result": "resposta"})["duplicate"])
            mcp_server.call_tool("message_muse", {"task_id": tid, "text": "obrigado"})
        self.assertEqual(self.c("muse").request("GET", f"/result/{tid}")["result"], "resposta")
