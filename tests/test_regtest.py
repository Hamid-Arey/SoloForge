"""Optional acceptance tests against a real, isolated Bitcoin Core node.

Set BITCOIND to the absolute executable path, or put bitcoind on PATH. These
tests never attach to an existing node: they create a temporary regtest data
directory, disable peer discovery/connections/listening, use cookie auth and a
temporary wallet, then stop their own child process and remove its files.

No Bitcoin Core executable is downloaded by this test. Without one, the tests
are reported as skipped rather than claiming consensus integration coverage.
"""

from dataclasses import replace
from decimal import Decimal
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import unittest

from lottery_miner.bitcoin import build_candidate
from lottery_miner.config import Settings
from lottery_miner.engine import MinerEngine
from lottery_miner.rpc import BitcoinRPC, RPCError
from lottery_miner.store import Store
from lottery_miner.worker import hash_batch


BITCOIND = os.environ.get("BITCOIND") or shutil.which("bitcoind")


def _unused_loopback_port():
    # Core owns the port after launch. An unlikely bind race produces a clear
    # startup failure instead of connecting to any unrelated service.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _bip34_prefix(height):
    if 1 <= height <= 16:
        return bytes([0x50 + height])
    value = height.to_bytes((height.bit_length() + 7) // 8, "little")
    if value[-1] & 0x80:
        value += b"\x00"
    return bytes([len(value)]) + value


@unittest.skipUnless(BITCOIND, "real Core integration: set BITCOIND to an absolute bitcoind executable path")
class BitcoinCoreRegtestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        executable = Path(BITCOIND).expanduser()
        if not executable.is_absolute() or not executable.is_file():
            raise RuntimeError("BITCOIND must name an existing absolute bitcoind executable path")
        cls.directory = tempfile.TemporaryDirectory(prefix="lottery-miner-regtest-")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.datadir = Path(cls.directory.name)
        cls.output_path = cls.datadir / "test-node-output.log"
        cls.output = cls.output_path.open("wb")
        cls.addClassCleanup(cls.output.close)
        cls.settings = Settings(
            mode="core", chain="regtest", workers=1, batch_size=256,
            refresh_seconds=1, rpc_timeout=2,
            rpc_url=f"http://127.0.0.1:{_unused_loopback_port()}",
            rpc_cookie=str(cls.datadir / "regtest" / ".cookie"),
        )
        rpc_port = cls.settings.rpc_url.rsplit(":", 1)[1]
        command = [
            str(executable), "-regtest", "-server", f"-datadir={cls.datadir}",
            f"-rpcport={rpc_port}", "-rpcbind=127.0.0.1", "-rpcallowip=127.0.0.1",
            "-listen=0", "-connect=0", "-dnsseed=0", "-fixedseeds=0", "-discover=0",
            "-persistmempool=0", "-fallbackfee=0.0002", "-printtoconsole=1",
        ]
        cls.process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=cls.output, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        cls.rpc = BitcoinRPC(cls.settings)
        cls.addClassCleanup(cls._stop_node)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if cls.process.poll() is not None:
                cls.output.flush()
                tail = cls.output_path.read_text(encoding="utf-8", errors="replace")[-3000:]
                raise RuntimeError(f"isolated bitcoind exited during startup:\n{tail}")
            try:
                info = cls.rpc.call("getblockchaininfo")
                if info["chain"] != "regtest":
                    raise RuntimeError("integration node must use regtest")
                break
            except RPCError:
                time.sleep(0.1)
        else:
            raise RuntimeError("isolated regtest node did not become ready within 20 seconds")
        cls.rpc.call("createwallet", ["lottery-test-wallet"])
        cls.wallet = BitcoinRPC(replace(cls.settings, rpc_url=cls.settings.rpc_url + "/wallet/lottery-test-wallet"))
        cls.address = cls.wallet.call("getnewaddress", ["", "bech32"])
        cls.payout_script = bytes.fromhex(cls.rpc.call("validateaddress", [cls.address])["scriptPubKey"])

    @classmethod
    def _stop_node(cls):
        if cls.process.poll() is None:
            try:
                cls.rpc.call("stop")
            except (RPCError, OSError):
                pass
            try:
                cls.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.process.terminate()
                try:
                    cls.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    cls.process.kill()
                    cls.process.wait(timeout=3)

    def _mine_candidate(self, block_template):
        self.assertEqual(self.rpc.call("getblockchaininfo")["chain"], "regtest")
        candidate = build_candidate(block_template, self.payout_script, secrets.token_bytes(16))
        result = hash_batch(candidate.header_prefix, candidate.target, 0, 1024)
        self.assertIsNotNone(result["nonce"], "regtest proof unexpectedly exceeded 1024 hashes")
        nonce = result["nonce"]
        block_hex = candidate.block(nonce).hex()
        # Proposal validation is an additional consensus check before submission.
        self.assertIsNone(self.rpc.call("getblocktemplate", [
            {"mode": "proposal", "rules": ["segwit"], "data": block_hex}
        ]))
        self.assertIsNone(self.rpc.call("submitblock", [block_hex]))
        block = self.rpc.call("getblock", [candidate.hash_hex(nonce), 2])
        self.assertEqual(block["height"], candidate.height)
        self.assertEqual(block["hash"], candidate.hash_hex(nonce))
        self.assertEqual(block["merkleroot"], candidate.header_prefix[36:68][::-1].hex())
        self.assertEqual(block["bits"], block_template["bits"])
        coinbase = block["tx"][0]
        self.assertEqual(coinbase["txid"], candidate.coinbase_txid)
        self.assertTrue(bytes.fromhex(coinbase["vin"][0]["coinbase"]).startswith(_bip34_prefix(candidate.height)))
        self.assertEqual(coinbase["vin"][0]["txinwitness"], ["00" * 32])
        self.assertEqual(coinbase["vout"][0]["scriptPubKey"]["hex"], self.payout_script.hex())
        paid_satoshis = int(Decimal(str(coinbase["vout"][0]["value"])) * Decimal(100_000_000))
        self.assertEqual(paid_satoshis, block_template["coinbasevalue"])
        return candidate, block

    def test_coinbase_and_header_accepted_by_real_core(self):
        before = self.rpc.call("getblockcount")
        block_template = self.rpc.call("getblocktemplate", [{"rules": ["segwit"]}])
        candidate, block = self._mine_candidate(block_template)
        self.assertEqual(self.rpc.call("getblockcount"), before + 1)
        self.assertEqual(self.rpc.call("getbestblockhash"), block["hash"])
        self.assertEqual(len(block["tx"]), 1 + len(candidate.transactions))

    def test_multiprocess_engine_submits_one_real_regtest_block(self):
        before = self.rpc.call("getblockcount")
        store = Store(self.datadir / "integration-miner.sqlite3")
        self.addCleanup(store.close)
        engine = MinerEngine(replace(self.settings, payout_address=self.address), store, max_blocks=1)
        self.addCleanup(engine.close)
        self.assertTrue(engine.start())
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and engine.snapshot()["running"]:
            time.sleep(0.05)
        engine.close()
        snapshot = engine.snapshot()
        self.assertIsNone(snapshot["last_error"])
        self.assertEqual(snapshot["accepted_blocks"], 1)
        self.assertEqual(snapshot["rejected_blocks"], 0)
        self.assertEqual(snapshot["stale_blocks"], 0)
        self.assertGreater(snapshot["total_hashes"], 0)
        self.assertEqual(self.rpc.call("getblockcount"), before + 1)
        records = store.blocks()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["result"], "accepted")
        self.assertEqual(records[0]["chain"], "regtest")
        self.assertEqual(self.rpc.call("getbestblockhash"), records[0]["hash"])
        self.assertTrue(store.block_hex(records[0]["id"]))

    def test_witness_spend_and_fee_payout_accepted_by_real_core(self):
        # Only this ephemeral regtest wallet is used. Generate enough maturity
        # before spending its bech32 coinbase outputs so witness data is real.
        self.rpc.call("generatetoaddress", [101, self.address])
        recipient = self.wallet.call("getnewaddress", ["", "bech32"])
        txid = self.wallet.call("sendtoaddress", [recipient, 1])
        mempool_tx = self.rpc.call("getrawtransaction", [txid, True])
        self.assertTrue(any(item.get("txinwitness") for item in mempool_tx["vin"]))
        block_template = self.rpc.call("getblocktemplate", [{"rules": ["segwit"]}])
        self.assertIn(txid, [item["txid"] for item in block_template["transactions"]])
        candidate, block = self._mine_candidate(block_template)
        mined_tx = next(item for item in block["tx"] if item["txid"] == txid)
        self.assertNotEqual(mined_tx["hash"], mined_tx["txid"])
        self.assertTrue(any(item.get("txinwitness") for item in mined_tx["vin"]))
        self.assertEqual(len(candidate.transactions), len(block_template["transactions"]))
        self.assertEqual(self.rpc.call("getrawmempool"), [])


if __name__ == "__main__":
    unittest.main()
