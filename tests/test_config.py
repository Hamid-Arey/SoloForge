"""Configuration failures must be caught before starting mining workers."""

from pathlib import Path
import tempfile
import unittest

from lottery_miner.config import ConfigError, Settings, load_settings


class ConfigTests(unittest.TestCase):
    def test_defaults_are_local_and_do_not_start_real_mining(self):
        settings = load_settings()
        self.assertEqual(settings.mode, "demo")
        self.assertEqual(settings.host, "127.0.0.1")
        self.assertEqual(settings.workers, 1)

    def test_flat_toml_and_overrides_resolve_cookie_relative_to_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "miner.toml"
            path.write_text('mode = "core"\nworkers = 2\nrpc_cookie = "node/.cookie"\n', encoding="utf-8")
            settings = load_settings(path, {"workers": 3})
            self.assertEqual(settings.mode, "core")
            self.assertEqual(settings.workers, 3)
            self.assertEqual(settings.rpc_cookie, str((path.parent / "node/.cookie").resolve()))

    def test_unknown_option_catches_passwords_and_typos(self):
        for name in ("rpc_password", "worker", "mining"):
            with self.subTest(name=name), self.assertRaises(ConfigError):
                load_settings(overrides={name: "do-not-repeat-this-value"})

    def test_missing_and_invalid_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "miner.toml"
            with self.assertRaises(ConfigError):
                load_settings(path)
            path.write_text('workers = [', encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_settings(path)

    def test_credentials_not_in_public_settings(self):
        public = Settings(rpc_user="private-name", rpc_password_env="PRIVATE_PASSWORD").public()
        self.assertNotIn("rpc_user", public)
        self.assertNotIn("rpc_password_env", public)
        self.assertNotIn("rpc_cookie", public)
        self.assertNotIn("rpc_url", public)
        self.assertEqual(public["port"], 8787)

    def test_only_loopback_rpc_without_embedded_secrets(self):
        for url in (
            "http://127.0.0.1:8332/", "http://localhost:8332", "http://[::1]:18443",
        ):
            with self.subTest(url=url):
                Settings(rpc_url=url)
        for url in (
            "http://example.com:8332", "https://127.0.0.1:8332", "http://127.0.0.1.evil:8332",
            "http://user:password@127.0.0.1:8332", "http://127.0.0.1:8332?password=secret",
            "http://127.0.0.1:8332#secret", "http://127.0.0.1:70000", "http://127.0.0.1:0",
            "http://127.0.0.1:8332?", "http://127.0.0.1:8332#",
            "http://127.0.0.1:abc", "http://127.0.0.1\\@evil.com", "http://127.0.0.1\n/",
        ):
            with self.subTest(url=url), self.assertRaises(ConfigError):
                Settings(rpc_url=url)

    def test_types_and_bounds(self):
        for kwargs in (
            {"workers": 0}, {"workers": 33}, {"workers": True}, {"port": 65536}, {"port": "8787"},
            {"host": "0.0.0.0"}, {"mode": "auto"}, {"chain": "signet"},
            {"refresh_seconds": 0.1}, {"refresh_seconds": float("nan")},
            {"rpc_timeout": float("inf")}, {"rpc_timeout": True}, {"batch_size": 1},
            {"rpc_cookie": 1}, {"rpc_cookie": ""}, {"rpc_user": "a:b"},
            {"rpc_cookie": "cookie", "rpc_user": "user"}, {"rpc_password_env": "A-B"},
            {"payout_address": False},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ConfigError):
                Settings(**kwargs)
        self.assertEqual(Settings(port=0).port, 0)


if __name__ == "__main__":
    unittest.main()
