import os
import unittest
from unittest import mock

import helpers  # noqa: F401  (sys.path)
from bridgelib import tailnet_proxy


class Proxy(unittest.TestCase):
    def test_tailnet_derives_port_3130(self):
        with mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://u:p@proxy.local:8080"}, clear=True):
            self.assertEqual(tailnet_proxy("http://100.101.102.103:8765"), "http://u:p@proxy.local:3130")
            self.assertIsNone(tailnet_proxy("http://127.0.0.1:8765"))
            self.assertIsNone(tailnet_proxy("http://example.com:8765"))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(tailnet_proxy("http://100.101.102.103:8765"))


if __name__ == "__main__":
    unittest.main()
