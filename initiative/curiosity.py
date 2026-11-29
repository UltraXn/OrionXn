"""Cola de curiosidad cognitiva (curiosity_queue en hermes_memory.db).

Desacopla la extracción de temas de interés, dilemas técnicos y tecnologías
emergentes planteadas por Nero de su investigación en segundo plano.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

logger = logging.getLogger("orionXn.initiative.curiosity")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS curiosity_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    context TEXT DEFAULT '',
    extracted_from_msg_id TEXT DEFAULT '',
    status TEXT DEFAULT 'pending',
    priority INTEGER DEFAULT 1,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    investigated_at DATETIME,
    obsidian_note_path TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_curiosity_status ON curiosity_queue(status, priority DESC);
"""


def default_db_path() -> Path:
    """Ruta canónica a hermes_memory.db."""
    try:
        import config

        return Path(getattr(config, "HERMES_DB_PATH", Path(config.DATA_DIR) / "hermes_memory.db"))
    except Exception:
        return Path(__file__).resolve().parent.parent / "data" / "hermes_memory.db"


def _connect(db_path: Optional[Union[Path, str]] = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path else default_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=30.0)
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.row_factory = sqlite3.Row
    return conn


def init_curiosity_table(db_path: Optional[Union[Path, str]] = None) -> None:
    """Inicializa la tabla curiosity_queue si no existe."""
    with _connect(db_path) as conn:
        conn.executescript(_SCHEMA)


def _parse_ts(val: Optional[Union[str, float, int, datetime]]) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, int | float):
        return float(val)
    if isinstance(val, datetime):
        return val.timestamp()
    if isinstance(val, str):
        val = val.strip()
        if not val:
            return None
        try:
            return float(val)
        except ValueError:
            pass
        try:
            dt = datetime.fromisoformat(val)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except Exception:
            try:
                dt = datetime.strptime(val, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                return dt.timestamp()
            except Exception:
                return None
    return None


def reset_stuck_curiosities(
    timeout_seconds: float = 7200.0,
    db_path: Optional[Union[Path, str]] = None,
    now: Optional[Union[datetime, float]] = None,
) -> int:
    """Devuelve a 'pending' las semillas en 'investigating' que lleven más de timeout_seconds (por defecto 2h)."""
    init_curiosity_table(db_path)
    if now is None:
        now_ts = datetime.now(timezone.utc).timestamp()
    elif isinstance(now, datetime):
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now_ts = now.timestamp()
    else:
        now_ts = float(now)

    reset_count = 0
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, status, created_at, investigated_at
            FROM curiosity_queue
            WHERE status = 'investigating'
            """
        ).fetchall()
        for r in rows:
            ts = _parse_ts(r["investigated_at"]) or _parse_ts(r["created_at"])
            if ts is not None and (now_ts - ts) >= timeout_seconds:
                conn.execute(
                    """
                    UPDATE curiosity_queue
                    SET status = 'pending', investigated_at = NULL
                    WHERE id = ?
                    """,
                    (r["id"],),
                )
                reset_count += 1
    if reset_count > 0:
        logger.info(
            "🔄 [CuriosityQueue] Recuperadas %d semillas atascadas en 'investigating' -> 'pending'", reset_count
        )
    return reset_count


reclaim_stuck_curiosities = reset_stuck_curiosities


def enqueue_curiosity(
    topic: str,
    context: str = "",
    extracted_from_msg_id: str = "",
    priority: int = 1,
    db_path: Optional[Union[Path, str]] = None,
) -> int:
    """Encola un nuevo tópico en curiosity_queue. Devuelve el ID generado."""
    clean_topic = (topic or "").strip()
    if not clean_topic:
        raise ValueError("El tópico no puede estar vacío.")

    init_curiosity_table(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO curiosity_queue (topic, context, extracted_from_msg_id, status, priority, created_at)
            VALUES (?, ?, ?, 'pending', ?, ?)
            """,
            (clean_topic, (context or "").strip(), str(extracted_from_msg_id or ""), int(priority), now_iso),
        )
        item_id = cur.lastrowid
    logger.info("🧠 [CuriosityQueue] Semilla encolada #%d: '%s' (prioridad %d)", item_id, clean_topic, priority)
    return int(item_id)


def get_pending_curiosity(
    limit: int = 1,
    db_path: Optional[Union[Path, str]] = None,
    auto_recover_stuck: bool = True,
    stuck_timeout_seconds: float = 7200.0,
) -> List[Dict[str, Any]]:
    """Obtiene semillas en estado 'pending' ordenadas por prioridad DESC e id ASC.

    Por defecto auto-recupera semillas atascadas en 'investigating' por más de 2 horas.
    """
    init_curiosity_table(db_path)
    if auto_recover_stuck:
        reset_stuck_curiosities(timeout_seconds=stuck_timeout_seconds, db_path=db_path)

    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, topic, context, extracted_from_msg_id, status, priority, created_at, investigated_at, obsidian_note_path
            FROM curiosity_queue
            WHERE status = 'pending'
            ORDER BY priority DESC, id ASC
            LIMIT ?
            """,
            (max(1, limit),),
        ).fetchall()
        return [dict(r) for r in rows]


def mark_curiosity_status(
    item_id: int,
    status: str,
    obsidian_note_path: str = "",
    db_path: Optional[Union[Path, str]] = None,
) -> bool:
    """Actualiza el estado de una semilla (ej. 'investigating', 'investigated', 'failed', 'pending')."""
    init_curiosity_table(db_path)
    now_iso = datetime.now(timezone.utc).isoformat() if status in ("investigating", "investigated", "failed") else None
    with _connect(db_path) as conn:
        if status == "pending":
            cur = conn.execute(
                """
                UPDATE curiosity_queue
                SET status = 'pending', investigated_at = NULL
                WHERE id = ?
                """,
                (item_id,),
            )
        else:
            cur = conn.execute(
                """
                UPDATE curiosity_queue
                SET status = ?, obsidian_note_path = COALESCE(NULLIF(?, ''), obsidian_note_path), investigated_at = COALESCE(?, investigated_at)
                WHERE id = ?
                """,
                (status, obsidian_note_path, now_iso, item_id),
            )
        return cur.rowcount > 0


def list_curiosities(
    status: Optional[str] = None,
    limit: int = 50,
    db_path: Optional[Union[Path, str]] = None,
) -> List[Dict[str, Any]]:
    """Lista las semillas registradas con filtro opcional por estado."""
    init_curiosity_table(db_path)
    with _connect(db_path) as conn:
        if status:
            rows = conn.execute(
                """
                SELECT id, topic, context, extracted_from_msg_id, status, priority, created_at, investigated_at, obsidian_note_path
                FROM curiosity_queue
                WHERE status = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (status, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, topic, context, extracted_from_msg_id, status, priority, created_at, investigated_at, obsidian_note_path
                FROM curiosity_queue
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]
