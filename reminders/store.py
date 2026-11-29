"""Recordatorios y avisos de SLA ya enviados (DATA_DIR/reminders.db).

Cada nodo tiene la suya: está en data/ y sync_oci.py no sube SQLite de data/.
"""

from __future__ import annotations

import contextlib
import sqlite3
import time
from pathlib import Path
from typing import Dict, Iterator, List, Optional

REPEATS = ("", "diario", "habiles", "semanal", "mensual")
STATUSES = ("pendiente", "avisado", "hecho", "cancelado")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    due_at REAL NOT NULL,
    repeat TEXT DEFAULT '',
    status TEXT DEFAULT 'pendiente',
    created_at REAL,
    notified_at REAL,
    channel_id INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders(status, due_at);
CREATE TABLE IF NOT EXISTS sla_state (
    item_id TEXT PRIMARY KEY,
    level TEXT,
    notified_at REAL,
    closed INTEGER DEFAULT 0,
    snoozed_until REAL DEFAULT 0
);
"""


def default_db_path() -> Path:
    try:
        import config

        return Path(config.DATA_DIR) / "reminders.db"
    except Exception:
        return Path(__file__).resolve().parent.parent / "data" / "reminders.db"


class ReminderStore:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(_SCHEMA)

    @contextlib.contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        with contextlib.closing(sqlite3.connect(str(self.db_path), timeout=30)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    # -- recordatorios --------------------------------------------------------
    def add(self, user_id: int, text: str, due_at: float, repeat: str = "", channel_id: int = 0) -> int:
        if repeat not in REPEATS:
            raise ValueError(f"repeat debe ser uno de {REPEATS}")
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO reminders (user_id, text, due_at, repeat, created_at, channel_id) VALUES (?, ?, ?, ?, ?, ?)",
                (int(user_id), text.strip()[:500], float(due_at), repeat, time.time(), int(channel_id or 0)),
            )
            return int(cur.lastrowid)

    def get(self, rid: int) -> Optional[Dict]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (int(rid),)).fetchone()
        return dict(row) if row else None

    def list_open(self, user_id: Optional[int] = None, limit: int = 30) -> List[Dict]:
        sql = "SELECT * FROM reminders WHERE status IN ('pendiente', 'avisado')"
        args: list = []
        if user_id is not None:
            sql += " AND user_id = ?"
            args.append(int(user_id))
        sql += " ORDER BY due_at LIMIT ?"
        args.append(int(limit))
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, args)]

    def due(self, now: Optional[float] = None) -> List[Dict]:
        now = now if now is not None else time.time()
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM reminders WHERE status = 'pendiente' AND due_at <= ? ORDER BY due_at", (now,)
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_notified(self, rid: int, next_due: Optional[float] = None) -> None:
        """Avisado: si se repite, se reprograma; si no, queda 'avisado' hasta que lo marquen hecho."""
        with self._conn() as conn:
            if next_due is not None:
                conn.execute(
                    "UPDATE reminders SET due_at = ?, notified_at = ? WHERE id = ? AND status = 'pendiente'",
                    (float(next_due), time.time(), int(rid)),
                )
            else:
                conn.execute(
                    "UPDATE reminders SET status = 'avisado', notified_at = ? WHERE id = ? AND status = 'pendiente'",
                    (time.time(), int(rid)),
                )

    def set_status(self, rid: int, status: str, user_id: Optional[int] = None) -> bool:
        if status not in STATUSES:
            raise ValueError(f"status debe ser uno de {STATUSES}")
        sql = "UPDATE reminders SET status = ? WHERE id = ?"
        args: list = [status, int(rid)]
        if user_id is not None:
            sql += " AND user_id = ?"
            args.append(int(user_id))
        with self._conn() as conn:
            return conn.execute(sql, args).rowcount > 0

    def snooze(self, rid: int, due_at: float, user_id: Optional[int] = None) -> bool:
        sql = (
            "UPDATE reminders SET due_at = ?, status = 'pendiente' WHERE id = ? AND status IN ('pendiente', 'avisado')"
        )
        args: list = [float(due_at), int(rid)]
        if user_id is not None:
            sql += " AND user_id = ?"
            args.append(int(user_id))
        with self._conn() as conn:
            return conn.execute(sql, args).rowcount > 0

    # -- SLA ----------------------------------------------------------------------
    def sla_states(self) -> Dict[str, Dict]:
        with self._conn() as conn:
            return {r["item_id"]: dict(r) for r in conn.execute("SELECT * FROM sla_state")}

    def sla_set(self, item_id: str, **fields) -> None:
        cols = ("level", "notified_at", "closed", "snoozed_until")
        data = {k: v for k, v in fields.items() if k in cols}
        if not data:
            return
        with self._conn() as conn:
            conn.execute("INSERT OR IGNORE INTO sla_state (item_id) VALUES (?)", (item_id,))
            set_clause = ", ".join(f"{k} = ?" for k in data)
            sql = f"UPDATE sla_state SET {set_clause} WHERE item_id = ?"
            conn.execute(sql, (*data.values(), item_id))  # safe-sql: columnas validadas contra tupla cerrada cols
