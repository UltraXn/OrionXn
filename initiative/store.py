"""Memoria del motor de iniciativa (DATA_DIR/initiative.db): lo que ya dijo y los temas que sigue."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Dict, List, Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS said (
    key TEXT PRIMARY KEY,
    kind TEXT,
    text TEXT,
    said_at REAL
);
CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT UNIQUE COLLATE NOCASE,
    reason TEXT DEFAULT '',
    added_at REAL,
    last_researched REAL DEFAULT 0,
    active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS state (
    k TEXT PRIMARY KEY,
    v TEXT
);
"""


def default_db_path() -> Path:
    try:
        import config

        return Path(config.DATA_DIR) / "initiative.db"
    except Exception:
        return Path(__file__).resolve().parent.parent / "data" / "initiative.db"


class InitiativeStore:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.row_factory = sqlite3.Row
        return conn

    # -- lo dicho ------------------------------------------------------------------
    def said_at(self, key: str) -> Optional[float]:
        with self._conn() as conn:
            row = conn.execute("SELECT said_at FROM said WHERE key = ?", (key,)).fetchone()
        return float(row[0]) if row else None

    def mark_said(self, key: str, kind: str, text: str, now: Optional[float] = None) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO said (key, kind, text, said_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET text = excluded.text, said_at = excluded.said_at",
                (key, kind, text[:500], now if now is not None else time.time()),
            )

    def said_since(self, since: float) -> List[Dict]:
        with self._conn() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM said WHERE said_at >= ? ORDER BY said_at", (since,))]

    # -- estado ------------------------------------------------------------------------
    def get(self, k: str, default: str = "") -> str:
        with self._conn() as conn:
            row = conn.execute("SELECT v FROM state WHERE k = ?", (k,)).fetchone()
        return row[0] if row else default

    def set(self, k: str, v: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO state (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, str(v))
            )

    # -- temas ----------------------------------------------------------------------------
    def add_topic(self, topic: str, reason: str = "") -> bool:
        topic = " ".join(topic.split())[:200]
        if not topic:
            return False
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO topics (topic, reason, added_at) VALUES (?, ?, ?) "
                "ON CONFLICT(topic) DO UPDATE SET active = 1, reason = CASE WHEN excluded.reason != '' THEN excluded.reason ELSE topics.reason END",
                (topic, reason[:300], time.time()),
            )
            return cur.rowcount > 0

    def remove_topic(self, topic: str) -> bool:
        with self._conn() as conn:
            return (
                conn.execute("UPDATE topics SET active = 0 WHERE topic = ? COLLATE NOCASE", (topic.strip(),)).rowcount
                > 0
            )

    def topics(self) -> List[Dict]:
        with self._conn() as conn:
            return [
                dict(r)
                for r in conn.execute("SELECT * FROM topics WHERE active = 1 ORDER BY last_researched, added_at")
            ]

    def mark_researched(self, topic_id: int, now: Optional[float] = None) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE topics SET last_researched = ? WHERE id = ?",
                (now if now is not None else time.time(), topic_id),
            )
