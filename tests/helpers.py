import os
import shutil
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in ("lib", "server", "claude", "muse", "dashboard"):
    sys.path.insert(0, os.path.join(ROOT, p))

from bridgelib import BridgeClient  # noqa: E402
import bridge_server  # noqa: E402

TOKENS = {r: f"test-token-{r}-" + "x" * 24 for r in bridge_server.ROLES}


class BridgeCase(unittest.TestCase):
    lease_seconds = 180

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bridge-test-")
        self.start()

    def start(self):
        toks = {bridge_server.sha(v): r for r, v in TOKENS.items()}
        self.srv = bridge_server.make_server("127.0.0.1", 0, os.path.join(self.tmp, "data"), toks, self.lease_seconds, access_log=False)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.srv.store.db.close()

    def tearDown(self):
        self.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def c(self, role, component=None):
        return BridgeClient(self.url, TOKENS[role] if role else "bad-token", timeout=5, component=component)

    def new_task(self, role="claude", **kw):
        body = {"title": "Teste", "objective": "Verificar algo sem efeitos externos", "acceptance_criteria": "relatório"}
        body.update(kw)
        return self.c(role).request("POST", "/task", body)
