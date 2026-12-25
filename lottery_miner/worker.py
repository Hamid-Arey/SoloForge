"""Replaceable CPU backend. Worker processes never receive RPC credentials.

A worker gets only a job ID, a 76-byte header prefix and a target. Each job has
a distinct coinbase extranonce, so workers cannot repeat each other's work.
"""

from __future__ import annotations

import hashlib
import queue
import secrets
import struct
import time


def hash_batch(prefix: bytes, target: int, start: int, count: int) -> dict:
    """Try up to count nonces. Hashes are compared as Bitcoin little-endian ints."""
    base = hashlib.sha256(prefix)
    best_value = 1 << 256
    best = last = b""
    for offset in range(count):
        nonce = (start + offset) & 0xFFFFFFFF
        first = base.copy()
        first.update(struct.pack("<I", nonce))
        last = hashlib.sha256(first.digest()).digest()
        value = int.from_bytes(last, "little")
        if value < best_value:
            best_value, best = value, last
        if value <= target:
            return {"hashes": offset + 1, "last_hash": last[::-1].hex(),
                    "best_hash": best[::-1].hex(), "nonce": nonce}
    return {"hashes": count, "last_hash": last[::-1].hex(),
            "best_hash": best[::-1].hex(), "nonce": None}


def run_worker(inbox, outbox, stop, batch_size: int) -> None:
    """Top-level function for Windows' multiprocessing spawn model."""
    def send(message):
        while not stop.is_set():
            try:
                outbox.put(message, timeout=0.1)
                return
            except queue.Full:
                continue

    job = None
    while not stop.is_set():
        if job is None:
            try:
                job = inbox.get(timeout=0.1)
            except queue.Empty:
                continue
            nonce = secrets.randbits(32)
            tried = pending = 0
            best = None
            reported = time.monotonic()
        result = hash_batch(job[1], job[2], nonce, min(batch_size, (1 << 32) - tried))
        tried += result["hashes"]
        pending += result["hashes"]
        nonce = (nonce + result["hashes"]) & 0xFFFFFFFF
        if best is None or result["best_hash"] < best:
            best = result["best_hash"]
        found = result["nonce"] is not None
        exhausted = tried == (1 << 32)
        now = time.monotonic()
        replacement = None
        try:
            replacement = inbox.get_nowait()
        except queue.Empty:
            pass
        if found or exhausted or replacement or now - reported >= 0.25:
            send({"kind": "found" if found else "exhausted" if exhausted else "stats",
                  "job_id": job[0], "hashes": pending, "last_hash": result["last_hash"],
                  "best_hash": best, "nonce": result["nonce"]})
            pending = 0
            reported = now
        if replacement:
            job = replacement
            nonce = secrets.randbits(32)
            tried = pending = 0
            best = None
            reported = now
        elif found or exhausted:
            job = None
