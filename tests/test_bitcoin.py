"""Consensus serialization checks, including fixed external Bitcoin vectors."""

import copy
import struct
import unittest

from lottery_miner.bitcoin import (
    BlockCandidate, WITNESS_COMMITMENT_PREFIX, build_candidate,
    compact_size, compact_to_target, merkle_root, sha256d, _transaction_parts,
)


def template(**changes):
    result = {
        "version": 0x20000000,
        "rules": ["csv", "!segwit", "taproot"],
        "previousblockhash": "12" * 32,
        "bits": "207fffff",
        "height": 101,
        "curtime": 1_700_000_000,
        "mintime": 1_699_999_000,
        "coinbasevalue": 5_000_000_000,
        "transactions": [],
        "coinbaseaux": {"flags": "062f503253482f"},
        "default_witness_commitment": (
            WITNESS_COMMITMENT_PREFIX + sha256d(b"\x00" * 64)
        ).hex(),
        "sigoplimit": 80_000,
        "weightlimit": 4_000_000,
        "sizelimit": 4_000_000,
    }
    result.update(changes)
    return result


def transaction(witness=False):
    # One input, one OP_TRUE output. Script validity is Core's responsibility;
    # these fixtures isolate framing, hashing and witness handling.
    body = (b"\x01" + b"\x11" * 32 + b"\x00" * 4 + b"\x00" + b"\xff" * 4
            + b"\x01" + struct.pack("<Q", 1) + b"\x01\x51")
    stripped = b"\x02\x00\x00\x00" + body + b"\x00" * 4
    raw = (b"\x02\x00\x00\x00\x00\x01" + body + b"\x01\x02\xab\xcd" + b"\x00" * 4
           if witness else stripped)
    return {"data": raw.hex(), "txid": sha256d(stripped)[::-1].hex(),
            "hash": sha256d(raw)[::-1].hex(), "weight": len(stripped) * 3 + len(raw),
            "sigops": 0}


class HashAndTargetTests(unittest.TestCase):
    def test_genesis_block_header_hash_and_little_endian_pow(self):
        header = bytes.fromhex(
            "01000000" + "00" * 32
            + "3ba3edfd7a7b12b27ac72c3e67768f617fc81bc3888a51323a9fb8aa4b1e5e4a"
            + "29ab5f49ffff001d1dac2b7c"
        )
        self.assertEqual(len(header), 80)
        digest = sha256d(header)
        self.assertEqual(digest[::-1].hex(),
                         "000000000019d6689c085ae165831e934ff763ae46a2a6c172b3f1b60a8ce26f")
        self.assertLessEqual(int.from_bytes(digest, "little"), compact_to_target("1d00ffff"))
        self.assertGreater(int.from_bytes(digest, "big"), compact_to_target("1d00ffff"))
        candidate = BlockCandidate(header[:76], compact_to_target("1d00ffff"), 0,
                                   "00" * 32, b"", (), "00" * 32)
        self.assertEqual(candidate.header(2083236893), header)
        self.assertEqual(candidate.hash_hex(2083236893), digest[::-1].hex())

    def test_compact_targets(self):
        self.assertEqual(compact_to_target("1d00ffff"), 0xFFFF << 208)
        self.assertEqual(compact_to_target(0x207FFFFF), 0x7FFFFF << 232)
        self.assertEqual(compact_to_target("03009234"), 0x9234)
        self.assertEqual(compact_to_target("02008000"), 0x80)
        self.assertEqual(compact_to_target("01010000"), 1)

    def test_invalid_targets(self):
        for value in ("00000000", "01800000", "1d80ffff", "23000001", "22000100",
                      "01000001", "abcd", " 1d00ffff", "1d00fffg", -1, 1 << 32, True, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                compact_to_target(value)

    def test_merkle_single_and_odd_leaf(self):
        a, b, c = [sha256d(value) for value in (b"a", b"b", b"c")]
        leaves = [a, b, c]
        self.assertEqual(merkle_root([a]), a)
        expected = sha256d(sha256d(a + b) + sha256d(c + c))
        self.assertEqual(merkle_root(leaves), expected)
        self.assertEqual(leaves, [a, b, c])  # No caller list mutation.
        for invalid in ([], [b"short"], ["x" * 32]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                merkle_root(invalid)

    def test_compact_size_boundaries(self):
        for value, expected in ((252, "fc"), (253, "fdfd00"), (65535, "fdffff"),
                                (65536, "fe00000100"), (1 << 32, "ff0000000001000000")):
            self.assertEqual(compact_size(value).hex(), expected)
        for value in (-1, True, 1 << 64):
            with self.assertRaises(ValueError):
                compact_size(value)


class BlockAssemblyTests(unittest.TestCase):
    def test_coinbase_payout_witness_and_merkle(self):
        candidate = build_candidate(template(), b"\x00\x14" + b"\x22" * 20, b"\x01\x02\x03\x04")
        self.assertEqual(len(candidate.header_prefix), 76)
        self.assertEqual(candidate.height, 101)
        self.assertEqual(candidate.previous_hash, "12" * 32)
        self.assertEqual(candidate.coinbase[:6], b"\x02\x00\x00\x00\x00\x01")
        stripped, witness = _transaction_parts(candidate.coinbase)
        self.assertTrue(witness)
        self.assertEqual(candidate.coinbase_txid, sha256d(stripped)[::-1].hex())
        self.assertNotEqual(candidate.coinbase_txid, sha256d(candidate.coinbase)[::-1].hex())
        self.assertEqual(candidate.header_prefix[36:68], sha256d(stripped))
        self.assertIn(struct.pack("<Q", 5_000_000_000) + b"\x16\x00\x14" + b"\x22" * 20,
                      candidate.coinbase)
        self.assertIn(bytes.fromhex(template()["default_witness_commitment"]), candidate.coinbase)
        self.assertEqual(candidate.coinbase[-38:], b"\x01\x20" + b"\x00" * 36)
        self.assertEqual(candidate.block(42)[:80], candidate.header(42))
        self.assertEqual(candidate.block(42)[80], 1)
        self.assertEqual(candidate.header(42)[76:], b"\x2a\x00\x00\x00")

    def test_bip34_minimal_height_encoding(self):
        for height, expected in ((1, b"\x51"), (16, b"\x60"), (17, b"\x01\x11"),
                                 (127, b"\x01\x7f"), (128, b"\x02\x80\x00"),
                                 (8388608, b"\x04\x00\x00\x80\x00")):
            candidate = build_candidate(template(height=height), b"\x51", b"test")
            stripped, _ = _transaction_parts(candidate.coinbase)
            script_length = stripped[41]
            script = stripped[42:42 + script_length]
            self.assertTrue(script.startswith(expected), (height, script.hex()))
            self.assertIn(bytes.fromhex(template()["coinbaseaux"]["flags"]), script)

    def test_non_witness_coinbase_without_commitment(self):
        data = template(rules=["csv"], coinbaseaux={})
        del data["default_witness_commitment"]
        candidate = build_candidate(data, b"\x51", b"unique")
        stripped, witness = _transaction_parts(candidate.coinbase)
        self.assertFalse(witness)
        self.assertEqual(candidate.coinbase, stripped)

    def test_transactions_unchanged_and_txids_used_for_merkle(self):
        tx = transaction(witness=True)
        wtxid = bytes.fromhex(tx["hash"])[::-1]
        commitment = WITNESS_COMMITMENT_PREFIX + sha256d(merkle_root([b"\x00" * 32, wtxid]) + b"\x00" * 32)
        data = template(transactions=[tx], default_witness_commitment=commitment.hex())
        original = copy.deepcopy(data)
        candidate = build_candidate(data, b"\x51", b"extra")
        self.assertEqual(data, original)
        self.assertEqual(candidate.transactions, (bytes.fromhex(tx["data"]),))
        self.assertTrue(candidate.block(0).endswith(bytes.fromhex(tx["data"])))
        cb_hash = bytes.fromhex(candidate.coinbase_txid)[::-1]
        self.assertEqual(candidate.header_prefix[36:68],
                         merkle_root([cb_hash, bytes.fromhex(tx["txid"])[::-1]]))
        self.assertNotEqual(tx["txid"], tx["hash"])
        self.assertEqual(candidate.block(0)[80], 2)

    def test_extra_nonce_changes_merkle_and_work(self):
        first = build_candidate(template(), b"\x51", b"nonce-one")
        second = build_candidate(template(), b"\x51", b"nonce-two")
        self.assertNotEqual(first.coinbase_txid, second.coinbase_txid)
        self.assertNotEqual(first.header_prefix, second.header_prefix)

    def test_version_required_bits_are_set(self):
        candidate = build_candidate(template(vbrequired=4), b"\x51", b"x")
        self.assertEqual(struct.unpack("<I", candidate.header_prefix[:4])[0], 0x20000004)

    def test_unknown_mandatory_rules_and_signet_fail_closed(self):
        for changes in ({"rules": ["!futurefork"]}, {"vbavailable": {"!futurefork": 5}},
                        {"rules": ["signet"]}, {"signet_challenge": "51"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                build_candidate(template(**changes), b"\x51", b"x")
        # Optional unknown rules can safely preserve Core's template unchanged.
        build_candidate(template(rules=["!segwit", "future-restriction"]), b"\x51", b"x")

    def test_coinbase_limits_and_value_bounds(self):
        for changes in ({"coinbasevalue": -1}, {"coinbasevalue": 21_000_000 * 100_000_000 + 1},
                        {"coinbasevalue": True}, {"height": 0}, {"curtime": -1},
                        {"curtime": 100}, {"maxtime": 100}, {"previousblockhash": "00"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                build_candidate(template(**changes), b"\x51", b"x")
        with self.assertRaisesRegex(ValueError, "scriptSig"):
            build_candidate(template(), b"\x51", b"x" * 100)
        with self.assertRaisesRegex(ValueError, "payout_script"):
            build_candidate(template(), b"", b"x")

    def test_weight_and_size_and_sigop_limits(self):
        candidate = build_candidate(template(), b"\x51", b"x")
        stripped, _ = _transaction_parts(candidate.coinbase)
        expected_weight = (80 + 1 + len(stripped)) * 3 + len(candidate.block(0))
        build_candidate(template(weightlimit=expected_weight), b"\x51", b"x")
        with self.assertRaisesRegex(ValueError, "weightlimit"):
            build_candidate(template(weightlimit=expected_weight - 1), b"\x51", b"x")
        with self.assertRaisesRegex(ValueError, "sizelimit"):
            build_candidate(template(sizelimit=len(candidate.block(0)) - 1), b"\x51", b"x")
        with self.assertRaisesRegex(ValueError, "sigoplimit"):
            build_candidate(template(sigoplimit=3), b"\xac", b"x")
        build_candidate(template(sigoplimit=4), b"\xac", b"x")
        # CHECKSIG bytes embedded in pushed miner data do not spend sigops.
        build_candidate(template(sigoplimit=0, coinbaseaux={}), b"\x51", b"\xac" * 10)

    def test_template_transaction_corruption_rejected(self):
        good_tx = transaction()
        data = template(transactions=[good_tx])
        data["default_witness_commitment"] = (
            WITNESS_COMMITMENT_PREFIX
            + sha256d(merkle_root([b"\x00" * 32, bytes.fromhex(good_tx["hash"])[::-1]]) + b"\x00" * 32)
        ).hex()
        build_candidate(data, b"\x51", b"x")
        for field, bad in (("txid", "00" * 32), ("hash", "00" * 32),
                           ("weight", 1), ("data", good_tx["data"][:-2])):
            corrupt = copy.deepcopy(data)
            corrupt["transactions"][0][field] = bad
            with self.subTest(field=field), self.assertRaises(ValueError):
                build_candidate(corrupt, b"\x51", b"x")
        missing = copy.deepcopy(data)
        del missing["transactions"][0]["sigops"]
        with self.assertRaisesRegex(ValueError, "sigops"):
            build_candidate(missing, b"\x51", b"x")

    def test_witness_commitment_corruption_and_absence(self):
        for changes in ({"default_witness_commitment": "6a"},
                        {"default_witness_commitment": (WITNESS_COMMITMENT_PREFIX + b"\x11" * 32).hex()},
                        {"rules": []}, {"target": "00" * 32}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                build_candidate(template(**changes), b"\x51", b"x")
        data = template(transactions=[transaction(witness=True)])
        del data["default_witness_commitment"]
        with self.assertRaisesRegex(ValueError, "require default_witness_commitment"):
            build_candidate(data, b"\x51", b"x")

    def test_nonce_bounds(self):
        candidate = build_candidate(template(), b"\x51", b"x")
        self.assertEqual(len(candidate.header((1 << 32) - 1)), 80)
        for nonce in (-1, 1 << 32, True, 0.5):
            with self.subTest(nonce=nonce), self.assertRaises(ValueError):
                candidate.header(nonce)


if __name__ == "__main__":
    unittest.main()
