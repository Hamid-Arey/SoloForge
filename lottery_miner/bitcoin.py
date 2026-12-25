"""Bitcoin block assembly, with byte order and consensus limits kept explicit.

This module consumes a trusted Bitcoin Core ``getblocktemplate`` response. It
does not validate transaction scripts or the UTXO set: Bitcoin Core does that.
Transactions are included, in the node's order, without modifying their bytes.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import struct
from typing import Any


MAX_MONEY = 21_000_000 * 100_000_000
MAX_BLOCK_WEIGHT = 4_000_000
UINT32_MAX = (1 << 32) - 1
SUPPORTED_RULES = frozenset({"bip34", "bip65", "bip66", "csv", "segwit", "taproot"})
WITNESS_COMMITMENT_PREFIX = bytes.fromhex("6a24aa21a9ed")


def sha256d(data: bytes) -> bytes:
    """Return SHA256(SHA256(data)) in digest order, without byte reversal."""
    return sha256(sha256(data).digest()).digest()


def compact_to_target(bits: str | int) -> int:
    """Decode Bitcoin's nBits; reject zero, negative, or 256-bit overflow."""
    if isinstance(bits, str):
        if len(bits) != 8 or any(c not in "0123456789abcdefABCDEF" for c in bits):
            raise ValueError("bits must be exactly eight hexadecimal characters")
        compact = int(bits, 16)
    elif isinstance(bits, int) and not isinstance(bits, bool) and 0 <= bits <= UINT32_MAX:
        compact = bits
    else:
        raise ValueError("bits must be a uint32 or eight-character hexadecimal string")
    exponent = compact >> 24
    mantissa = compact & 0x007FFFFF
    if compact & 0x00800000:
        raise ValueError("negative compact target")
    target = (mantissa >> (8 * (3 - exponent)) if exponent <= 3
              else mantissa << (8 * (exponent - 3)))
    if not 0 < target < (1 << 256):
        raise ValueError("compact target is zero or overflows 256 bits")
    return target


def compact_size(value: int) -> bytes:
    """Encode a Bitcoin CompactSize integer (not a script number)."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 1 << 64:
        raise ValueError("CompactSize value must be a uint64")
    if value < 0xFD:
        return bytes([value])
    if value <= 0xFFFF:
        return b"\xfd" + struct.pack("<H", value)
    if value <= UINT32_MAX:
        return b"\xfe" + struct.pack("<I", value)
    return b"\xff" + struct.pack("<Q", value)


def merkle_root(hashes: list[bytes]) -> bytes:
    """Build the txid merkle root from hashes already in digest order."""
    if not hashes or any(not isinstance(h, bytes) or len(h) != 32 for h in hashes):
        raise ValueError("merkle tree needs one or more 32-byte hashes")
    level = list(hashes)
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [sha256d(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
    return level[0]


def _integer(value: Any, name: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer between {low} and {high}")
    return value


def _hex(value: Any, name: str, length: int | None = None) -> bytes:
    if not isinstance(value, str) or len(value) % 2 or any(
            c not in "0123456789abcdefABCDEF" for c in value):
        raise ValueError(f"{name} must be hexadecimal")
    result = bytes.fromhex(value)
    if length is not None and len(result) != length:
        raise ValueError(f"{name} must contain {length} bytes")
    return result


def _push(data: bytes) -> bytes:
    if len(data) < 76:
        return bytes([len(data)]) + data
    if len(data) <= 255:
        return b"\x4c" + bytes([len(data)]) + data
    raise ValueError("coinbase data push is too long")


def _height_script(height: int) -> bytes:
    # CScript's integer insertion uses OP_1..OP_16 for these small values.
    if height == 0:
        return b"\x00"
    if height <= 16:
        return bytes([0x50 + height])
    encoded = height.to_bytes((height.bit_length() + 7) // 8, "little")
    if encoded[-1] & 0x80:
        encoded += b"\x00"
    return _push(encoded)


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def take(self, size: int) -> bytes:
        end = self.pos + size
        if end > len(self.data):
            raise ValueError("truncated template transaction")
        result = self.data[self.pos:end]
        self.pos = end
        return result

    def size(self) -> int:
        prefix = self.take(1)[0]
        if prefix < 0xFD:
            return prefix
        width = {0xFD: 2, 0xFE: 4, 0xFF: 8}[prefix]
        value = int.from_bytes(self.take(width), "little")
        if value < {2: 0xFD, 4: 0x10000, 8: 0x100000000}[width]:
            raise ValueError("noncanonical CompactSize in template transaction")
        return value


def _transaction_parts(raw: bytes) -> tuple[bytes, bool]:
    """Return stripped serialization and witness presence, validating framing."""
    if len(raw) > MAX_BLOCK_WEIGHT:
        raise ValueError("template transaction exceeds maximum block size")
    reader = _Reader(raw)
    version = reader.take(4)
    witness = raw[4:6] == b"\x00\x01"
    if witness:
        reader.take(2)
    body_start = reader.pos
    inputs = reader.size()
    if inputs == 0 or inputs > len(raw) // 41:
        raise ValueError("invalid template transaction input count")
    for _ in range(inputs):
        reader.take(36)
        reader.take(reader.size())
        reader.take(4)
    outputs = reader.size()
    if outputs == 0 or outputs > len(raw) // 9:
        raise ValueError("invalid template transaction output count")
    for _ in range(outputs):
        reader.take(8)
        reader.take(reader.size())
    body_end = reader.pos
    if witness:
        has_nonempty_witness = False
        for _ in range(inputs):
            items = reader.size()
            if items > len(raw):
                raise ValueError("invalid transaction witness item count")
            has_nonempty_witness |= items > 0
            for _ in range(items):
                reader.take(reader.size())
        if not has_nonempty_witness:
            raise ValueError("superfluous witness serialization")
    locktime = reader.take(4)
    if reader.pos != len(raw):
        raise ValueError("trailing data in template transaction")
    return version + raw[body_start:body_end] + locktime, witness


def _sigops(script: bytes) -> int:
    """Count legacy sigops while skipping pushed data (multisig counts 20)."""
    count, position = 0, 0
    while position < len(script):
        opcode = script[position]
        position += 1
        if opcode <= 75:
            position += opcode
        elif opcode in (76, 77, 78):
            width = {76: 1, 77: 2, 78: 4}[opcode]
            if position + width > len(script):
                break
            size = int.from_bytes(script[position:position + width], "little")
            position += width + size
        elif opcode in (172, 173):
            count += 1
        elif opcode in (174, 175):
            count += 20
    return count


@dataclass(frozen=True, slots=True)
class BlockCandidate:
    """Immutable block data; workers need only header_prefix and target."""

    header_prefix: bytes
    target: int
    height: int
    previous_hash: str
    coinbase: bytes
    transactions: tuple[bytes, ...]
    coinbase_txid: str

    def header(self, nonce: int) -> bytes:
        return self.header_prefix + struct.pack("<I", _integer(nonce, "nonce", 0, UINT32_MAX))

    def block(self, nonce: int) -> bytes:
        return (self.header(nonce) + compact_size(1 + len(self.transactions))
                + self.coinbase + b"".join(self.transactions))

    def hash_hex(self, nonce: int) -> str:
        return sha256d(self.header(nonce))[::-1].hex()


def build_candidate(template: dict, payout_script: bytes, extra_nonce: bytes,
                    tag: bytes = b"/LotteryMiner/") -> BlockCandidate:
    """Assemble a BIP34/BIP141 block without changing the node's transactions.

    A witness commitment supplied by Core is checked against all wtxids and a
    zero reserved value. A template containing witness transactions must supply
    that commitment. Unknown mandatory rules fail closed. The node remains the
    authority for script validity, UTXOs, chain context, and eventual acceptance.
    """
    if not isinstance(template, dict):
        raise ValueError("block template must be an object")
    if not isinstance(payout_script, bytes) or not 1 <= len(payout_script) <= 10_000:
        raise ValueError("payout_script must contain between 1 and 10000 bytes")
    if not isinstance(extra_nonce, bytes) or not isinstance(tag, bytes):
        raise ValueError("extra_nonce and tag must be bytes")
    rules = template.get("rules", [])
    available = template.get("vbavailable", {})
    if not isinstance(rules, list) or not all(isinstance(rule, str) for rule in rules):
        raise ValueError("template rules must be strings")
    if not isinstance(available, dict) or not all(isinstance(rule, str) for rule in available):
        raise ValueError("template vbavailable must be an object")
    for rule in [*rules, *available]:
        if rule.lstrip("!") == "signet":
            raise ValueError("signet block signing is not supported")
        if rule.startswith("!") and rule[1:] not in SUPPORTED_RULES:
            raise ValueError(f"unsupported mandatory template rule: {rule}")
    if "signet_challenge" in template:
        raise ValueError("signet block signing is not supported")
    segwit = any(rule.lstrip("!") == "segwit" for rule in rules)
    try:
        height = _integer(template["height"], "height", 1, 0x7FFFFFFF)
        previous = _hex(template["previousblockhash"], "previousblockhash", 32)
        version = _integer(template["version"], "version", -(1 << 31), UINT32_MAX) & UINT32_MAX
        version |= _integer(template.get("vbrequired", 0), "vbrequired", 0, UINT32_MAX)
        timestamp = _integer(template["curtime"], "curtime", 0, UINT32_MAX)
        bits_value = template["bits"]
        target = compact_to_target(bits_value)
        value = _integer(template["coinbasevalue"], "coinbasevalue", 0, MAX_MONEY)
    except KeyError as error:
        raise ValueError(f"missing template field: {error.args[0]}") from error
    if timestamp < _integer(template.get("mintime", 0), "mintime", 0, UINT32_MAX):
        raise ValueError("template curtime precedes mintime")
    if timestamp > _integer(template.get("maxtime", UINT32_MAX), "maxtime", 0, UINT32_MAX):
        raise ValueError("template curtime exceeds maxtime")
    if "target" in template and int.from_bytes(_hex(template["target"], "target", 32), "big") != target:
        raise ValueError("template target disagrees with bits")

    transaction_entries = template.get("transactions", [])
    if not isinstance(transaction_entries, list):
        raise ValueError("template transactions must be a list")
    raw_transactions, stripped_transactions, txids, wtxids = [], [], [], []
    any_witness = False
    transaction_sigops = 0
    for entry in transaction_entries:
        if not isinstance(entry, dict) or "data" not in entry or "txid" not in entry:
            raise ValueError("template transactions need data and txid")
        raw = _hex(entry["data"], "transaction data")
        stripped, has_witness = _transaction_parts(raw)
        txid = sha256d(stripped)
        if txid != _hex(entry["txid"], "transaction txid", 32)[::-1]:
            raise ValueError("template transaction txid does not match data")
        wtxid = sha256d(raw)
        if "hash" in entry and wtxid != _hex(entry["hash"], "transaction hash", 32)[::-1]:
            raise ValueError("template transaction witness hash does not match data")
        weight = 3 * len(stripped) + len(raw)
        if "weight" in entry and _integer(entry["weight"], "transaction weight", 0, MAX_BLOCK_WEIGHT) != weight:
            raise ValueError("template transaction weight does not match data")
        if "sigops" not in entry:
            raise ValueError("template transaction lacks sigops; cannot verify block sigop limit")
        transaction_sigops += _integer(entry["sigops"], "transaction sigops", 0, 80_000)
        raw_transactions.append(raw)
        stripped_transactions.append(stripped)
        txids.append(txid)
        wtxids.append(wtxid)
        any_witness |= has_witness

    commitment = b""
    if "default_witness_commitment" in template:
        if not segwit:
            raise ValueError("witness commitment requires the segwit template rule")
        commitment = _hex(template["default_witness_commitment"], "default_witness_commitment")
        expected = sha256d(merkle_root([b"\x00" * 32, *wtxids]) + b"\x00" * 32)
        if (len(commitment) < 38 or not commitment.startswith(WITNESS_COMMITMENT_PREFIX)
                or commitment[6:38] != expected):
            raise ValueError("template witness commitment does not match transactions")
    elif any_witness:
        raise ValueError("witness transactions require default_witness_commitment")
    if any_witness and not segwit:
        raise ValueError("witness transactions require the segwit template rule")

    auxiliary = template.get("coinbaseaux", {})
    if not isinstance(auxiliary, dict):
        raise ValueError("coinbaseaux must be an object")
    flags = b"".join(_hex(item, "coinbaseaux value") for item in auxiliary.values())
    script_sig = _height_script(height) + flags + _push(extra_nonce) + _push(tag)
    if not 2 <= len(script_sig) <= 100:
        raise ValueError("coinbase scriptSig must be between 2 and 100 bytes")
    tx_input = (b"\x01" + b"\x00" * 32 + b"\xff" * 4
                + compact_size(len(script_sig)) + script_sig + b"\xff" * 4)
    outputs = struct.pack("<Q", value) + compact_size(len(payout_script)) + payout_script
    if commitment:
        outputs += b"\x00" * 8 + compact_size(len(commitment)) + commitment
    tx_body = tx_input + compact_size(2 if commitment else 1) + outputs
    stripped_coinbase = struct.pack("<I", 2) + tx_body + b"\x00" * 4
    coinbase = (struct.pack("<I", 2) + b"\x00\x01" + tx_body
                + b"\x01\x20" + b"\x00" * 32 + b"\x00" * 4
                if commitment else stripped_coinbase)
    coinbase_hash = sha256d(stripped_coinbase)
    count_size = len(compact_size(1 + len(raw_transactions)))
    base_size = 80 + count_size + len(stripped_coinbase) + sum(map(len, stripped_transactions))
    total_size = 80 + count_size + len(coinbase) + sum(map(len, raw_transactions))
    weight_limit = min(MAX_BLOCK_WEIGHT, _integer(template.get("weightlimit", MAX_BLOCK_WEIGHT),
                                                  "weightlimit", 1, UINT32_MAX))
    if 3 * base_size + total_size > weight_limit:
        raise ValueError("assembled block exceeds weightlimit")
    if total_size > _integer(template.get("sizelimit", MAX_BLOCK_WEIGHT), "sizelimit", 1, UINT32_MAX):
        raise ValueError("assembled block exceeds sizelimit")
    sigop_scale = 4 if segwit else 1
    sigop_limit = min(80_000 if segwit else 20_000,
                      _integer(template.get("sigoplimit", 80_000 if segwit else 20_000),
                               "sigoplimit", 0, UINT32_MAX))
    if transaction_sigops + sigop_scale * (_sigops(script_sig) + _sigops(payout_script) + _sigops(commitment)) > sigop_limit:
        raise ValueError("assembled block exceeds sigoplimit")
    bits = int(bits_value, 16) if isinstance(bits_value, str) else bits_value
    prefix = (struct.pack("<I", version) + previous[::-1]
              + merkle_root([coinbase_hash, *txids]) + struct.pack("<II", timestamp, bits))
    return BlockCandidate(prefix, target, height, previous.hex(), coinbase,
                          tuple(raw_transactions), coinbase_hash[::-1].hex())
