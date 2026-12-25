import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest

from lottery_miner.config import Settings
from lottery_miner.engine import MinerEngine
from lottery_miner.server import make_server
from lottery_miner.store import Store


class StoreTests(unittest.TestCase):
    def test_reopen_preserves_candidates_outcomes_and_scoped_events(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "audit.sqlite3"
            store = Store(path)
            record_id = store.save_block("core", "regtest", 3, "aa", "found", "001122")
            store.set_result(record_id, "submission-unknown")
            store.event("demo", "demo", "demo-solved", "demo only", {})
            store.event("core", "regtest", "accepted", "node accepted", {"record_id": record_id})
            store.close()
            store = Store(path)
            try:
                self.assertEqual(store.blocks()[0]["result"], "submission-unknown")
                self.assertEqual(store.block_hex(record_id), "001122")
                self.assertEqual(len(store.events("core", "regtest")), 1)
                self.assertEqual(store.events("demo", "demo")[0]["type"], "demo-solved")
            finally:
                store.close()


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.settings = Settings(port=0)
        self.engine = MinerEngine(self.settings, self.store)
        self.server = make_server(self.settings, self.engine, self.store)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.engine.close()
        self.store.close()

    def request(self, path, method="GET", body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def test_dashboard_and_module_assets_and_public_state(self):
        for path in ("/", "/styles.css", "/app.js", "/visualization.js"):
            status, headers, data = self.request(path)
            self.assertEqual(status, 200)
            self.assertGreater(len(data), 100)
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        status, _, data = self.request("/api/status")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(data)["running"])
        _, _, data = self.request("/api/config")
        config = json.loads(data)
        self.assertEqual(config["chain"], "demo")
        self.assertNotIn("rpc_url", config)
        self.assertEqual(self.request("/../config.py")[0], 404)

    def test_cross_origin_rebinding_and_no_token_cannot_start(self):
        self.assertEqual(self.request("/api/start", "POST", "{}")[0], 403)
        self.assertEqual(self.request("/api/start", "POST", "{}", {"X-Miner-Token": "\u00e9"})[0], 403)
        self.assertEqual(self.request("/api/session", headers={"Host": "attacker.invalid"})[0], 403)
        self.assertEqual(self.request("/api/session", headers={"Origin": "https://attacker.invalid"})[0], 403)
        self.assertEqual(self.request("/api/session", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertFalse(self.engine.snapshot()["running"])
        self.assertEqual(self.request("http://[invalid", headers={"Host": f"127.0.0.1:{self.port}"})[0], 404)

    def test_token_control_and_request_validation(self):
        _, _, data = self.request("/api/session")
        token = json.loads(data)["token"]
        headers = {"Content-Type": "application/json", "X-Miner-Token": token}
        self.assertEqual(self.request("/api/stop", "POST", "{}", headers)[0], 200)
        self.assertEqual(self.request("/api/start", "POST", '{"workers":32}', headers)[0], 400)
        self.assertEqual(self.request("/api/start", "POST", "[]", headers)[0], 400)
        self.assertEqual(self.request("/api/start", "POST", "{" * 1025, headers)[0], 400)
        self.assertEqual(self.request("/api/start", "POST", "not json", headers)[0], 400)
        self.assertEqual(self.request("/api/unknown", "POST", "{}", headers)[0], 404)
