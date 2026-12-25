"""Coordinates templates, CPU workers, submission and observable state.

The browser only controls this coordinator; hashes run in separate processes.
Core owns consensus validation. A null submitblock result means accepted by
that node, not a confirmed or spendable reward.
"""

from __future__ import annotations

from collections import deque
import math
import multiprocessing
import queue
import secrets
import threading
import time

from .bitcoin import build_candidate
from .config import Settings
from .rpc import BitcoinRPC
from .store import Store
from .worker import run_worker


class _Cancelled(Exception):
    pass


class MinerEngine:
    def __init__(self, settings: Settings, store: Store, rpc=None, max_blocks: int | None = None):
        self.settings = settings
        self.store = store
        self.rpc = rpc if rpc is not None else BitcoinRPC(settings)
        self.chain = "demo" if settings.mode == "demo" else settings.chain
        self.max_blocks = max_blocks
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._process_stop = None
        self._processes = []
        self._started = self._ended = None
        self._events = deque(store.events(settings.mode, self.chain), maxlen=100)
        self._rates = deque()
        self._history = deque(maxlen=120)
        self._state = "idle"
        self._reset()

    def _reset(self):
        self._total = self._accepted = self._rejected = self._stale = self._found = 0
        self._height = self._target = self._best = self._last = self._error = None
        self._rates.clear()
        self._history.clear()

    def _event(self, kind: str, message: str, **data):
        event = self.store.event(self.settings.mode, self.chain, kind, message, data)
        with self._lock:
            self._events.append(event)

    def start(self) -> bool:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            self._reset()
            self._stop.clear()
            self._started, self._ended = time.monotonic(), None
            self._state = "starting"
            self._thread = threading.Thread(target=self._run, name="miner-coordinator", daemon=True)
            self._thread.start()
            return True

    def stop(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                if self._state != "error":
                    self._state = "stopping"
                self._stop.set()
                if self._process_stop is not None:
                    self._process_stop.set()

    def close(self) -> None:
        self.stop()
        if self._thread:
            self._thread.join(timeout=self.settings.rpc_timeout * 3 + 10)
            if self._thread.is_alive():
                raise RuntimeError("Mining coordinator did not stop before timeout")

    def _check_stop(self):
        if self._stop.is_set():
            raise _Cancelled()

    def _rate(self, now):
        while self._rates and self._rates[0][0] < now - 5:
            self._rates.popleft()
        if self._state != "mining" or not self._rates:
            return 0.0
        duration = min(5.0, max(0.25, now - self._started))
        return sum(value for _, value in self._rates) / duration

    def snapshot(self) -> dict:
        with self._lock:
            now = time.monotonic()
            rate = self._rate(now)
            probability = expected = None
            if self.settings.mode == "core" and self._target and rate > 0:
                per_hash = (self._target + 1) / (1 << 256)
                probability = -math.expm1(-rate * 600 * per_hash)
                expected = 1 / (rate * per_hash)
            elapsed = (self._ended or now) - self._started if self._started else 0
            return {
                "mode": self.settings.mode, "chain": self.chain,
                "running": self._state in ("starting", "mining", "stopping"),
                "state": self._state, "hashrate": rate, "total_hashes": self._total,
                "accepted_blocks": self._accepted, "rejected_blocks": self._rejected,
                "stale_blocks": self._stale, "session_found_blocks": self._found,
                "height": self._height,
                "target": f"{self._target:064x}" if self._target else None,
                "best_hash": self._best, "last_hash": self._last,
                "uptime_seconds": max(0, elapsed), "workers": self.settings.workers,
                "payout_address": self.settings.payout_address or None,
                "last_error": self._error, "success_probability_10m": probability,
                "expected_seconds": expected, "events": list(self._events),
                "history": list(self._history),
            }

    def _demo_template(self, height: int, previous: str) -> dict:
        return {"version": 0x20000000, "previousblockhash": previous,
                "height": height, "curtime": int(time.time()), "bits": "1e0fffff",
                "coinbasevalue": 0, "transactions": [], "rules": ["segwit"],
                "coinbaseaux": {}, "weightlimit": 4_000_000}

    def _prepare_core(self) -> bytes:
        info = self.rpc.call("getblockchaininfo")
        self._check_stop()
        if info["chain"] != self.settings.chain:
            raise ValueError(f"Node chain is {info['chain']}; configuration expects {self.settings.chain}")
        if self.settings.chain != "regtest" and info.get("initialblockdownload", True):
            raise ValueError("Bitcoin Core is still syncing. Wait for initial block download to finish.")
        address = self.rpc.call("validateaddress", [self.settings.payout_address])
        self._check_stop()
        if not address.get("isvalid") or not address.get("scriptPubKey"):
            raise ValueError("Payout address is not valid for this node's chain")
        return bytes.fromhex(address["scriptPubKey"])

    def _template(self):
        template = self.rpc.call("getblocktemplate", [{"rules": ["segwit"]}])
        self._check_stop()
        return template

    def _record_metrics(self, message):
        with self._lock:
            self._total += message["hashes"]
            self._rates.append((time.monotonic(), message["hashes"]))
            self._last = message["last_hash"]
            if self._best is None or message["best_hash"] < self._best:
                self._best = message["best_hash"]

    def _submit(self, candidate, nonce, previous) -> str:
        self._check_stop()
        block_hash = candidate.hash_hex(nonce)
        if int(block_hash, 16) > candidate.target:
            raise ValueError("Worker produced an invalid proof of work")
        with self._lock:
            self._found += 1
        block_hex = candidate.block(nonce).hex()
        # Persist BEFORE the network call: an ambiguous timeout never loses a solution.
        record_id = self.store.save_block(self.settings.mode, self.chain, candidate.height,
                                          block_hash, "found", block_hex)
        if candidate.previous_hash != previous:
            outcome = "stale"
        elif self.settings.mode == "demo":
            outcome = "demo-solved"
        elif self.rpc.call("getbestblockhash") != candidate.previous_hash:
            outcome = "stale"
        else:
            self._check_stop()
            try:
                result = self.rpc.call("submitblock", [block_hex])
            except Exception:
                self.store.set_result(record_id, "submission-unknown")
                self._event("submission-unknown", "Submission result unknown; candidate saved for recovery.",
                            hash=block_hash, record_id=record_id)
                raise
            outcome = "accepted" if result is None else "rejected"
            if result is not None:
                self._event("rejected", "Bitcoin Core rejected a candidate.", hash=block_hash,
                            reason=str(result)[:200], record_id=record_id)
        self.store.set_result(record_id, outcome)
        with self._lock:
            if outcome in ("accepted", "demo-solved"):
                self._accepted += 1
            elif outcome == "stale":
                self._stale += 1
            else:
                self._rejected += 1
        self._event(outcome, "Demo proof solved — no bitcoin earned." if outcome == "demo-solved"
                    else "Block accepted by your node; reward is unconfirmed." if outcome == "accepted"
                    else "Candidate was stale." if outcome == "stale" else "Candidate rejected.",
                    hash=block_hash, height=candidate.height, record_id=record_id)
        return block_hash

    def _run(self):
        inboxes, outbox = [], None
        try:
            self._event("starting", "Starting demo hashing." if self.settings.mode == "demo"
                        else "Checking Bitcoin Core and payout address.")
            payout = b"\x51" if self.settings.mode == "demo" else self._prepare_core()
            template = self._demo_template(1, "00" * 32) if self.settings.mode == "demo" else self._template()
            self._check_stop()
            ctx = multiprocessing.get_context("spawn")
            self._process_stop = ctx.Event()
            outbox = ctx.Queue(maxsize=256)
            for index in range(self.settings.workers):
                inbox = ctx.Queue(maxsize=1)
                process = ctx.Process(target=run_worker,
                                      args=(inbox, outbox, self._process_stop, self.settings.batch_size),
                                      name=f"forge-worker-{index + 1}", daemon=True)
                inboxes.append(inbox)
                process.start()
                self._processes.append(process)
            self._check_stop()
            jobs = {}
            sequence = 0
            session_nonce = secrets.token_bytes(8)

            def dispatch():
                nonlocal sequence
                for inbox in inboxes:
                    sequence += 1
                    candidate = build_candidate(template, payout, session_nonce + sequence.to_bytes(8, "little"))
                    job_id = sequence
                    jobs[job_id] = candidate
                    job = (job_id, candidate.header_prefix, candidate.target)
                    try:
                        inbox.put_nowait(job)
                    except queue.Full:
                        try:
                            inbox.get(timeout=0.1)
                        except queue.Empty:
                            pass
                        inbox.put(job, timeout=1)
                # Retain recent old-template solutions: they may still extend the same tip.
                while len(jobs) > max(32, self.settings.workers * 8):
                    del jobs[next(iter(jobs))]
                with self._lock:
                    self._height = candidate.height
                    self._target = candidate.target

            dispatch()
            with self._lock:
                self._state = "mining"
            self._event("mining", "Hashing continuously. Each hash is a new independent attempt.",
                        workers=self.settings.workers)
            refreshed = tip_checked = sampled = time.monotonic()
            while not self._stop.is_set():
                try:
                    message = outbox.get(timeout=0.05)
                except queue.Empty:
                    message = None
                self._check_stop()
                refresh = False
                if message:
                    self._record_metrics(message)
                    candidate = jobs.get(message["job_id"])
                    if message["kind"] == "found":
                        self._check_stop()
                        if candidate:
                            block_hash = self._submit(candidate, message["nonce"], template["previousblockhash"])
                            if self.settings.mode == "demo" and candidate.previous_hash == template["previousblockhash"]:
                                template = self._demo_template(candidate.height + 1, block_hash)
                            refresh = True
                        else:
                            with self._lock:
                                self._stale += 1
                        if self.max_blocks and self._accepted >= self.max_blocks:
                            self._stop.set()
                            break
                    elif message["kind"] == "exhausted":
                        refresh = True
                now = time.monotonic()
                if now - sampled >= 1:
                    with self._lock:
                        self._history.append({"time": time.time(), "hashrate": self._rate(now)})
                    sampled = now
                    if any(not process.is_alive() for process in self._processes):
                        self._check_stop()
                        raise RuntimeError("A hashing worker exited unexpectedly. Stop and restart the session.")
                if self.settings.mode == "core":
                    if now - tip_checked >= 1:
                        refresh |= self.rpc.call("getbestblockhash") != template["previousblockhash"]
                        self._check_stop()
                        tip_checked = now
                    refresh |= now - refreshed >= self.settings.refresh_seconds
                    if refresh:
                        template = self._template()
                if refresh:
                    self._check_stop()
                    dispatch()
                    refreshed = now
        except _Cancelled:
            pass
        except Exception as exc:
            with self._lock:
                self._error = str(exc)[:400] or type(exc).__name__
                self._state = "error"
            self._event("error", self._error)
        finally:
            if self._process_stop is not None:
                self._process_stop.set()
            # Join all together; forced termination is a fallback for a damaged worker.
            deadline = time.monotonic() + 3
            for process in self._processes:
                process.join(timeout=max(0, deadline - time.monotonic()))
            for process in self._processes:
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=1)
            self._processes.clear()
            for channel in [*inboxes, outbox]:
                if channel is not None:
                    channel.cancel_join_thread()
                    channel.close()
            with self._lock:
                self._ended = time.monotonic()
                if self._state != "error":
                    self._state = "idle"
            self._event("stopped", "Hashing stopped.")
