"""Registro de ofertas vistas (DATA_DIR/careers.db): deduplicación entre corridas,
qué se notificó y el estado que marca el Creador (postulé, descartada...).

La tabla applications sigue cada postulación (careers/apply.py): su id corto va en los
botones de Discord, porque la clave de la oferta puede pasar los 100 caracteres.

Cada nodo tiene la suya: careers.db está excluida de push/pull en sync_oci.py.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List, Optional

from careers.models import JobPosting

STATUSES = ("nueva", "interesa", "postulé", "entrevista", "oferta", "descartada", "cerrada")
# propuesta: se ofreció en un DM. lista: paquete hecho. llenando/enviando: Rigel trabaja.
# revisar: formulario lleno, espera el "dale". manual: el Creador postula por su cuenta.
APP_STATUSES = (
    "propuesta",
    "preparando",
    "lista",
    "llenando",
    "revisar",
    "enviando",
    "enviada",
    "manual",
    "descartada",
    "fallida",
    "cancelada",
)
APP_OPEN = ("propuesta", "preparando", "lista", "llenando", "revisar", "enviando")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    key TEXT PRIMARY KEY,
    source TEXT, ext_id TEXT, url TEXT, title TEXT, company TEXT, location TEXT,
    remote INTEGER, remote_scope TEXT, salary TEXT, salary_usd_month REAL, seniority TEXT,
    lang TEXT, posted_at TEXT, tags TEXT, description TEXT, guard_verdict TEXT,
    score INTEGER, gate TEXT, reasons TEXT,
    status TEXT DEFAULT 'nueva', note TEXT DEFAULT '',
    first_seen TEXT, last_seen TEXT, notified_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_url ON jobs(url);
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT UNIQUE NOT NULL,
    status TEXT NOT NULL DEFAULT 'propuesta',
    portal TEXT DEFAULT '', lang TEXT DEFAULT '',
    package TEXT DEFAULT '{}',
    task_id TEXT DEFAULT '', task_phase TEXT DEFAULT '', task_sent_at TEXT,
    result TEXT DEFAULT '',
    reminder_id INTEGER,
    created_at TEXT, updated_at TEXT, sent_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_app_status ON applications(status);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_db_path() -> Path:
    import config

    return Path(config.DATA_DIR) / "careers.db"


class JobStore:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000;")
        return conn

    def upsert(self, jobs: Iterable[JobPosting]) -> List[str]:
        """Guarda/actualiza ofertas. Devuelve las claves que no existían (nuevas).

        Una oferta ya vista con otra clave pero la misma URL cuenta como vista.
        """
        new_keys: List[str] = []
        now = _now()
        with self._conn() as c:
            for j in jobs:
                key = j.key
                row = c.execute(
                    "SELECT key FROM jobs WHERE key = ? OR (url != '' AND url = ?)", (key, j.url)
                ).fetchone()
                values = (
                    j.source,
                    j.ext_id,
                    j.url,
                    j.title,
                    j.company,
                    j.location,
                    None if j.remote is None else int(j.remote),
                    j.remote_scope,
                    j.salary_label(),
                    j.salary_usd_month(),
                    j.seniority,
                    j.lang,
                    j.posted_at,
                    json.dumps(j.tags, ensure_ascii=False),
                    j.description,
                    j.guard_verdict,
                    j.score,
                    j.gate,
                    json.dumps(j.reasons, ensure_ascii=False),
                )
                if row:
                    c.execute(
                        """UPDATE jobs SET source=?, ext_id=?, url=?, title=?, company=?, location=?, remote=?,
                                 remote_scope=?, salary=?, salary_usd_month=?, seniority=?, lang=?, posted_at=?, tags=?,
                                 description=CASE WHEN ? != '' THEN ? ELSE description END,
                                 guard_verdict=CASE WHEN ? != '' THEN ? ELSE guard_verdict END,
                                 score=?, gate=?, reasons=?, last_seen=? WHERE key=?""",
                        values[:14]
                        + (j.description, j.description, j.guard_verdict, j.guard_verdict)
                        + values[16:]
                        + (now, row["key"]),
                    )
                else:
                    c.execute(
                        """INSERT INTO jobs (source, ext_id, url, title, company, location, remote, remote_scope,
                                 salary, salary_usd_month, seniority, lang, posted_at, tags, description, guard_verdict,
                                 score, gate, reasons, key, first_seen, last_seen)
                                 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        values + (key, now, now),
                    )
                    new_keys.append(key)
        return new_keys

    def get(self, key_or_url: str) -> Optional[sqlite3.Row]:
        with self._conn() as c:
            return c.execute(
                "SELECT * FROM jobs WHERE key = ? OR url = ? OR ext_id = ?", (key_or_url, key_or_url, key_or_url)
            ).fetchone()

    def find(self, text: str) -> Optional[sqlite3.Row]:
        """Busca por clave/URL/id, y si no, por coincidencia en título o empresa (la más reciente)."""
        row = self.get(text)
        if row:
            return row
        like = f"%{text.strip()}%"
        with self._conn() as c:
            return c.execute(
                "SELECT * FROM jobs WHERE title LIKE ? OR company LIKE ? ORDER BY last_seen DESC LIMIT 1", (like, like)
            ).fetchone()

    def set_status(self, key: str, status: str, note: str = "") -> bool:
        with self._conn() as c:
            cur = c.execute(
                "UPDATE jobs SET status = ?, note = CASE WHEN ? != '' THEN ? ELSE note END WHERE key = ?",
                (status, note, note, key),
            )
            return cur.rowcount > 0

    def set_detail(
        self, key: str, description: str, guard_verdict: str, seniority: str = "", active: Optional[bool] = None
    ) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE jobs SET description = ?, guard_verdict = ?, seniority = CASE WHEN ? != '' THEN ? ELSE seniority END WHERE key = ?",
                (description, guard_verdict, seniority, seniority, key),
            )
            if active is False:
                c.execute("UPDATE jobs SET status = 'cerrada' WHERE key = ? AND status = 'nueva'", (key,))

    def pending_alerts(self, keys: Iterable[str], min_score: int) -> List[sqlite3.Row]:
        keys = list(keys)
        if not keys:
            return []
        with self._conn() as c:
            return c.execute(
                """SELECT * FROM jobs WHERE key IN (SELECT value FROM json_each(?)) AND notified_at IS NULL
                                AND status = 'nueva' AND gate != 'FAIL' AND score >= ?
                                ORDER BY score DESC""",
                (json.dumps(keys), min_score),
            ).fetchall()

    def mark_notified(self, keys: Iterable[str]) -> None:
        now = _now()
        with self._conn() as c:
            c.executemany("UPDATE jobs SET notified_at = ? WHERE key = ?", [(now, k) for k in keys])

    # ------------------------------------------------------------------
    # Postulaciones
    # ------------------------------------------------------------------
    _APP_FIELDS = (
        "status",
        "portal",
        "lang",
        "package",
        "task_id",
        "task_phase",
        "task_sent_at",
        "result",
        "reminder_id",
        "sent_at",
    )

    def app_for_job(self, key: str) -> sqlite3.Row:
        """La postulación de una oferta; la crea como 'propuesta' si no existe."""
        now = _now()
        with self._conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO applications (key, status, created_at, updated_at) VALUES (?, 'propuesta', ?, ?)",
                (key, now, now),
            )
            return c.execute("SELECT * FROM applications WHERE key = ?", (key,)).fetchone()

    def app_get(self, app_id: int) -> Optional[sqlite3.Row]:
        with self._conn() as c:
            return c.execute("SELECT * FROM applications WHERE id = ?", (int(app_id),)).fetchone()

    def app_update(self, app_id: int, **changes) -> None:
        cols = [k for k in changes if k in self._APP_FIELDS]
        if not cols:
            return
        values = [
            json.dumps(changes[k], ensure_ascii=False)
            if k == "package" and not isinstance(changes[k], str)
            else changes[k]
            for k in cols
        ]
        sets = ", ".join(f"{k} = ?" for k in cols)  # nombres de columna de la lista fija _APP_FIELDS
        with self._conn() as c:
            c.execute(  # safe-sql: columnas de _APP_FIELDS, valores con ?
                f"UPDATE applications SET {sets}, updated_at = ? WHERE id = ?",
                (*values, _now(), int(app_id)),
            )

    def apps_by_status(self, statuses: Iterable[str], limit: int = 50) -> List[sqlite3.Row]:
        with self._conn() as c:
            return c.execute(
                """SELECT a.*, j.title, j.company, j.url, j.score FROM applications a
                                LEFT JOIN jobs j ON j.key = a.key
                                WHERE a.status IN (SELECT value FROM json_each(?))
                                ORDER BY a.updated_at DESC LIMIT ?""",
                (json.dumps(list(statuses)), limit),
            ).fetchall()

    def apps_sent_since(self, since_iso: str, portal: str = "") -> int:
        """Postulaciones enviadas (o mandadas a llenar) desde una fecha, para el tope diario."""
        with self._conn() as c:
            row = c.execute(
                """SELECT COUNT(*) FROM applications WHERE task_sent_at >= ?
                               AND (? = '' OR portal = ?)""",
                (since_iso, portal, portal),
            ).fetchone()
            return int(row[0])

    def by_status(self, statuses: Iterable[str], limit: int = 20) -> List[sqlite3.Row]:
        with self._conn() as c:
            return c.execute(
                "SELECT * FROM jobs WHERE status IN (SELECT value FROM json_each(?)) ORDER BY last_seen DESC LIMIT ?",
                (json.dumps(list(statuses)), limit),
            ).fetchall()
