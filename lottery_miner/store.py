"""Small, durable audit log. No wallet keys or RPC credentials are stored here."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import threading
from datetime import datetime, timezone


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path = "data/forge.sqlite3"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY, time TEXT NOT NULL, mode TEXT NOT NULL,
                chain TEXT NOT NULL, type TEXT NOT NULL, message TEXT NOT NULL,
                data TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS blocks (
                id INTEGER PRIMARY KEY, time TEXT NOT NULL, mode TEXT NOT NULL,
                chain TEXT NOT NULL, height INTEGER NOT NULL, hash TEXT NOT NULL,
                result TEXT NOT NULL, block_hex TEXT NOT NULL
            );
        """)
        self.db.commit()

    def event(self, mode: str, chain: str, kind: str, message: str, data: dict) -> dict:
        timestamp = utc_now()
        with self._lock:
            cursor = self.db.execute(
                "INSERT INTO events(time,mode,chain,type,message,data) VALUES(?,?,?,?,?,?)",
                (timestamp, mode, chain, kind, message, json.dumps(data)),
            )
            # Keep routine event history bounded; found-block records are never pruned.
            self.db.execute("DELETE FROM events WHERE id < (SELECT COALESCE(MAX(id),0)-4999 FROM events)")
            self.db.commit()
            return {"id": cursor.lastrowid, "time": timestamp, "type": kind,
                    "message": message, "data": data}

    def events(self, mode: str, chain: str, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self.db.execute(
                "SELECT id,time,type,message,data FROM events WHERE mode=? AND chain=? ORDER BY id DESC LIMIT ?",
                (mode, chain, limit),
            ).fetchall()
        return [{"id": r[0], "time": r[1], "type": r[2], "message": r[3],
                 "data": json.loads(r[4])} for r in reversed(rows)]

    def save_block(self, mode: str, chain: str, height: int, block_hash: str,
                   result: str, block_hex: str) -> int:
        with self._lock:
            cursor = self.db.execute(
                "INSERT INTO blocks(time,mode,chain,height,hash,result,block_hex) VALUES(?,?,?,?,?,?,?)",
                (utc_now(), mode, chain, height, block_hash, result, block_hex),
            )
            self.db.commit()
            return cursor.lastrowid

    def set_result(self, record_id: int, result: str) -> None:
        with self._lock:
            self.db.execute("UPDATE blocks SET result=? WHERE id=?", (result, record_id))
            self.db.commit()

    def blocks(self, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self.db.execute(
                "SELECT id,time,mode,chain,height,hash,result FROM blocks ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        keys = ("id", "time", "mode", "chain", "height", "hash", "result")
        return [dict(zip(keys, row)) for row in rows]

    def block_hex(self, record_id: int) -> str | None:
        with self._lock:
            row = self.db.execute("SELECT block_hex FROM blocks WHERE id=?", (record_id,)).fetchone()
        return row[0] if row else None

    def close(self) -> None:
        with self._lock:
            self.db.close()
