"""Real CPU process tests plus a node double, never public-network mining."""

from copy import deepcopy
import struct
import threading
import time
import unittest

from lottery_miner.bitcoin import build_candidate, compact_to_target, sha256d, _transaction_parts
from lottery_miner.config import Settings
from lottery_miner.engine import MinerEngine, _Cancelled
from lottery_miner.rpc import RPCError
from lottery_miner.store import Store
from lottery_miner.worker import hash_batch


def easy_template(previous="00" * 32, height=1):
    return {"version": 0x20000000, "height": height, "previousblockhash": previous,
            "curtime": int(time.time()), "bits": "207fffff", "coinbasevalue": 5_000_000_000,
            "transactions": [], "rules": ["segwit"],
            "default_witness_commitment": "6a24aa21a9ed" + sha256d(b"\x00" * 64).hex()}


def solve(candidate):
    for nonce in range(1000):
        if int(candidate.hash_hex(nonce), 16) <= candidate.target:
            return nonce
    raise AssertionError("easy target did not yield a solution")


class FakeCore:
    """Validates PoW/header/merkle on submitted coinbase-only blocks, not consensus."""
    def __init__(self, chain="regtest", rejection=None, fail_submit=False):
        self.template = easy_template()
        self.chain = chain
        self.rejection = rejection
        self.fail_submit = fail_submit
        self.submissions = []
        self.accepted = []
        self.on_best = None

    def call(self, method, params=None):
        if method == "getblockchaininfo":
            return {"chain": self.chain, "initialblockdownload": False}
        if method == "validateaddress":
            return {"isvalid": bool(params[0]), "scriptPubKey": "0014" + "11" * 20}
        if method == "getblocktemplate":
            return deepcopy(self.template)
        if method == "getbestblockhash":
            if self.on_best:
                self.on_best()
            return self.template["previousblockhash"]
        if method == "submitblock":
            self.submissions.append(params[0])
            if self.fail_submit:
                raise RPCError("simulated submission timeout")
            if self.rejection:
                return self.rejection
            raw = bytes.fromhex(params[0])
            header = raw[:80]
            if header[4:36][::-1].hex() != self.template["previousblockhash"]:
                return "stale-prevblk"
            bits = struct.unpack("<I", header[72:76])[0]
            if int.from_bytes(sha256d(header), "little") > compact_to_target(bits):
                return "high-hash"
            if raw[80] != 1:
                return "test-double-expects-one-transaction"
            stripped, _ = _transaction_parts(raw[81:])
            if header[36:68] != sha256d(stripped):
                return "bad-txnmrklroot"
            block_hash = sha256d(header)[::-1].hex()
            self.accepted.append(block_hash)
            self.template = easy_template(block_hash, self.template["height"] + 1)
            return None
        raise AssertionError(method)


def wait_until(predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("timed out waiting for mining state")


class WorkerTests(unittest.TestCase):
    def test_batch_hashes_wrap_without_byte_order_errors(self):
        prefix = bytes(range(76))
        result = hash_batch(prefix, 1, 0xFFFFFFFF, 3)
        hashes = [sha256d(prefix + struct.pack("<I", n))[::-1].hex() for n in (0xFFFFFFFF, 0, 1)]
        self.assertEqual(result["hashes"], 3)
        self.assertEqual(result["last_hash"], hashes[-1])
        self.assertEqual(result["best_hash"], min(hashes))
        self.assertIsNone(result["nonce"])

    def test_batch_counts_the_successful_attempt(self):
        result = hash_batch(b"\x00" * 76, (1 << 256) - 1, 73, 100)
        self.assertEqual(result["hashes"], 1)
        self.assertEqual(result["nonce"], 73)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.engines = []

    def tearDown(self):
        for engine in self.engines:
            engine.close()
        self.store.close()

    def engine(self, settings=None, rpc=None, max_blocks=None):
        engine = MinerEngine(settings or Settings(), self.store, rpc=rpc, max_blocks=max_blocks)
        self.engines.append(engine)
        return engine

    def test_two_real_processes_mine_and_submit_core_template(self):
        rpc = FakeCore()
        engine = self.engine(Settings(mode="core", workers=2, payout_address="test-address"), rpc, max_blocks=1)
        self.assertTrue(engine.start())
        self.assertFalse(engine.start())
        wait_until(lambda: not engine.snapshot()["running"])
        engine.close()
        status = engine.snapshot()
        self.assertEqual(status["state"], "idle", status["last_error"])
        self.assertEqual(status["accepted_blocks"], 1)
        self.assertGreaterEqual(status["total_hashes"], 1)
        self.assertEqual(len(rpc.accepted), 1)
        self.assertEqual(self.store.blocks()[0]["result"], "accepted")
        self.assertEqual(engine._processes, [])

    def test_stale_demo_solution_does_not_count_as_accepted(self):
        engine = self.engine()
        candidate = build_candidate(easy_template(), b"\x51", b"test")
        engine._submit(candidate, solve(candidate), "ff" * 32)
        self.assertEqual(engine.snapshot()["accepted_blocks"], 0)
        self.assertEqual(engine.snapshot()["stale_blocks"], 1)

    def test_rejection_is_recorded_separately(self):
        rpc = FakeCore(rejection="bad-example")
        engine = self.engine(Settings(mode="core", payout_address="test"), rpc)
        candidate = build_candidate(rpc.template, b"\x51", b"test")
        engine._submit(candidate, solve(candidate), rpc.template["previousblockhash"])
        self.assertEqual(engine.snapshot()["rejected_blocks"], 1)
        self.assertEqual(engine.snapshot()["accepted_blocks"], 0)
        self.assertEqual(self.store.blocks()[0]["result"], "rejected")

    def test_timeout_preserves_raw_candidate_for_recovery(self):
        rpc = FakeCore(fail_submit=True)
        engine = self.engine(Settings(mode="core", payout_address="test"), rpc)
        candidate = build_candidate(rpc.template, b"\x51", b"test")
        nonce = solve(candidate)
        with self.assertRaises(RPCError):
            engine._submit(candidate, nonce, candidate.previous_hash)
        record = self.store.blocks()[0]
        self.assertEqual(record["result"], "submission-unknown")
        self.assertEqual(self.store.block_hex(record["id"]), candidate.block(nonce).hex())

    def test_stop_during_pre_submission_rpc_prevents_submit(self):
        rpc = FakeCore()
        engine = self.engine(Settings(mode="core", payout_address="test"), rpc)
        rpc.on_best = engine._stop.set
        candidate = build_candidate(rpc.template, b"\x51", b"test")
        with self.assertRaises(_Cancelled):
            engine._submit(candidate, solve(candidate), candidate.previous_hash)
        self.assertEqual(rpc.submissions, [])
        self.assertEqual(self.store.blocks()[0]["result"], "found")

    def test_wrong_chain_fails_before_spawning_workers(self):
        engine = self.engine(Settings(mode="core", chain="regtest", payout_address="test"), FakeCore(chain="main"))
        engine.start()
        wait_until(lambda: engine.snapshot()["state"] == "error")
        engine.close()
        self.assertIn("configuration expects regtest", engine.snapshot()["last_error"])
        self.assertEqual(engine._processes, [])

    def test_missing_payout_is_an_explicit_error(self):
        engine = self.engine(Settings(mode="core"), FakeCore())
        engine.start()
        wait_until(lambda: engine.snapshot()["state"] == "error")
        self.assertIn("Payout address", engine.snapshot()["last_error"])

    def test_stop_then_restart_and_worker_crash_cleanup(self):
        engine = self.engine(Settings(workers=2))
        engine._demo_template = lambda height, prev: dict(easy_template(prev, height), bits="1d00ffff")
        engine.start()
        wait_until(lambda: engine.snapshot()["state"] == "mining")
        first_processes = list(engine._processes)
        engine.stop()
        wait_until(lambda: not engine.snapshot()["running"])
        engine.close()
        self.assertTrue(all(not p.is_alive() for p in first_processes))
        self.assertEqual(engine.snapshot()["state"], "idle")
        self.assertIsNone(engine.snapshot()["last_error"])
        self.assertTrue(engine.start())
        wait_until(lambda: engine.snapshot()["state"] == "mining")
        second_processes = list(engine._processes)
        second_processes[0].terminate()
        wait_until(lambda: engine.snapshot()["state"] == "error")
        engine.close()
        self.assertTrue(all(not p.is_alive() for p in second_processes))
        self.assertIn("worker exited", engine.snapshot()["last_error"])

    def test_probability_uses_current_target_and_measured_rate(self):
        engine = self.engine(Settings(mode="core"), FakeCore())
        engine._state = "mining"
        engine._started = time.monotonic() - 5
        engine._target = (1 << 240) - 1
        engine._rates.append((time.monotonic(), 500))
        status = engine.snapshot()
        self.assertAlmostEqual(status["hashrate"], 100)
        self.assertAlmostEqual(status["expected_seconds"], 655.36)
        self.assertAlmostEqual(status["success_probability_10m"], -__import__("math").expm1(-600 / 655.36))
