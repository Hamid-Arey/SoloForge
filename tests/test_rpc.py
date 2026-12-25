"""Transport tests use an actual loopback HTTP server, not a mocked RPC call."""

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from lottery_miner.config import Settings
from lottery_miner.rpc import BitcoinRPC, RPCError


class CoreStub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((request, dict(self.headers)))
        status = 200
        reply = {"id": request["id"], "result": {"chain": "regtest"}, "error": None}
        if self.server.behavior == "error":
            status = 500
            reply.update(result=None, error={"code": -10, "message": "Bitcoin Core is downloading blocks"})
        elif self.server.behavior == "leak":
            status = 500
            auth = self.headers["Authorization"]
            reply.update(result=None, error={"code": -1, "message": f"rpc-user rpc-password rpc-user:rpc-password {auth} http://127.0.0.1:8332/secret"})
        elif self.server.behavior == "unauthorized":
            status = 401
        elif self.server.behavior == "redirect":
            self.send_response(302)
            self.send_header("Location", "/stolen")
            self.end_headers()
            return
        elif self.server.behavior == "mismatch":
            reply["id"] = "different-request"
        elif self.server.behavior == "missing":
            reply.pop("result")
        elif self.server.behavior == "malformed-error":
            reply["error"] = "not-an-object"
        raw = json.dumps(reply).encode("utf-8")
        if self.server.behavior == "malformed":
            raw = b"this is not JSON"
        elif self.server.behavior == "list":
            raw = b"[]"
        elif self.server.behavior == "large":
            raw = b"x" * 1025
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class RPCTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), CoreStub)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        self.server.requests = []
        self.server.behavior = "ok"
        self.settings = Settings(rpc_url=f"http://127.0.0.1:{self.server.server_port}", rpc_user="rpc-user")
        self.environment = patch.dict(os.environ, {"BITCOIN_RPC_PASSWORD": "rpc-password"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.rpc = BitcoinRPC(self.settings)

    def test_sends_request_and_authentication(self):
        self.assertEqual(self.rpc.call("getblockchaininfo"), {"chain": "regtest"})
        request, headers = self.server.requests[-1]
        self.assertEqual(request["params"], [])
        self.assertEqual(request["method"], "getblockchaininfo")
        self.assertEqual(headers["Authorization"], "Basic " + base64.b64encode(b"rpc-user:rpc-password").decode())

    def test_core_error_in_http_500_preserves_code(self):
        self.server.behavior = "error"
        with self.assertRaises(RPCError) as caught:
            self.rpc.call("getblocktemplate", [{"rules": ["segwit"]}])
        self.assertEqual(caught.exception.code, -10)
        self.assertIn("downloading blocks", str(caught.exception))

    def test_error_redacts_credentials_and_endpoint(self):
        self.server.behavior = "leak"
        with self.assertRaises(RPCError) as caught:
            self.rpc.call("getblockchaininfo")
        message = str(caught.exception)
        for secret in ("rpc-user", "rpc-password", "http://", "127.0.0.1", base64.b64encode(b"rpc-user:rpc-password").decode()):
            self.assertNotIn(secret, message)

    def test_cookie_is_reread_after_core_restarts(self):
        with tempfile.TemporaryDirectory() as directory:
            cookie = Path(directory) / ".cookie"
            cookie.write_text("__cookie__:first", encoding="utf-8")
            rpc = BitcoinRPC(Settings(rpc_url=self.settings.rpc_url, rpc_cookie=str(cookie)))
            rpc.call("getblockchaininfo")
            first_auth = self.server.requests[-1][1]["Authorization"]
            cookie.write_text("__cookie__:second\n", encoding="utf-8")
            rpc.call("getblockchaininfo")
            second_auth = self.server.requests[-1][1]["Authorization"]
            self.assertNotEqual(first_auth, second_auth)
            self.assertEqual(second_auth, "Basic " + base64.b64encode(b"__cookie__:second").decode())

    def test_bad_and_missing_cookie(self):
        with tempfile.TemporaryDirectory() as directory:
            cookie = Path(directory) / ".cookie"
            rpc = BitcoinRPC(Settings(rpc_url=self.settings.rpc_url, rpc_cookie=str(cookie)))
            with self.assertRaisesRegex(RPCError, "could not read RPC cookie"):
                rpc.call("getblockchaininfo")
            for value in ("", "no-colon", ":no-user", "user:", "user:pass\nsecond:line"):
                with self.subTest(value=value):
                    cookie.write_text(value, encoding="utf-8")
                    with self.assertRaisesRegex(RPCError, "invalid format"):
                        rpc.call("getblockchaininfo")

    def test_missing_password_never_makes_request(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RPCError, "configure rpc_cookie"):
                self.rpc.call("getblockchaininfo")
        self.assertEqual(self.server.requests, [])

    def test_authentication_failure_is_readable(self):
        self.server.behavior = "unauthorized"
        with self.assertRaisesRegex(RPCError, "rejected RPC authentication"):
            self.rpc.call("getblockchaininfo")

    def test_redirects_never_forward_auth(self):
        self.server.behavior = "redirect"
        with self.assertRaisesRegex(RPCError, "redirects are refused"):
            self.rpc.call("getblockchaininfo")
        self.assertEqual(len(self.server.requests), 1)

    def test_malformed_and_mismatched_responses_are_rejected(self):
        for behavior in ("malformed", "list", "mismatch", "missing", "malformed-error"):
            with self.subTest(behavior=behavior):
                self.server.behavior = behavior
                with self.assertRaises(RPCError):
                    self.rpc.call("getblockchaininfo")

    def test_response_size_is_bounded(self):
        self.server.behavior = "large"
        with patch("lottery_miner.rpc.MAX_RESPONSE_BYTES", 1024):
            with self.assertRaisesRegex(RPCError, "exceeded"):
                self.rpc.call("getblockchaininfo")

    def test_proxy_environment_is_ignored(self):
        with patch.dict(os.environ, {"HTTP_PROXY": "http://invalid.example:1", "http_proxy": "http://invalid.example:1", "NO_PROXY": "", "no_proxy": ""}):
            rpc = BitcoinRPC(self.settings)
            self.assertEqual(rpc.call("getblockchaininfo"), {"chain": "regtest"})

    def test_invalid_params_fail_without_network(self):
        for method, params in (("bad\nmethod", []), ("test", {}), ("test", [float("nan")]), ("test", [object()])):
            with self.subTest(method=method), self.assertRaises(RPCError):
                self.rpc.call(method, params)
        self.assertEqual(self.server.requests, [])

    def test_connection_failure_does_not_expose_secrets(self):
        with patch.object(self.rpc._opener, "open", side_effect=OSError("rpc-password http://sensitive.example")):
            with self.assertRaises(RPCError) as caught:
                self.rpc.call("getblockchaininfo")
        self.assertNotIn("rpc-password", str(caught.exception))
        self.assertNotIn("sensitive.example", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
