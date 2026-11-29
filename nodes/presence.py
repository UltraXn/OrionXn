"""Última señal de cada nodo (DATA_DIR/nodes.db).

La API (cogs/api.py) llama a record_seen() cuando un nodo se conecta por WebSocket, manda
un heartbeat, hace poll, responde una tarea, confirma un sync o pregunta por /api/ask.
Cada nodo tiene su propia base: nodes.db está en data/ y sync_oci.py no sube SQLite de data/.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

from nodes import catalog

logger = logging.getLogger("orionXn.nodes")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS node_seen (
    node_id TEXT PRIMARY KEY,
    first_seen REAL,
    last_seen REAL,
    via TEXT,
    detail TEXT
);
"""

# Escribir a disco como mucho cada tanto por nodo (los heartbeats llegan cada pocos segundos)
WRITE_EVERY_S = 30.0
ACTIVE_S = 5 * 60
RECENT_S = 60 * 60


def default_db_path() -> Path:
    try:
        import config
        return Path(config.DATA_DIR) / "nodes.db"
    except Exception:
        return Path(__file__).resolve().parent.parent / "data" / "nodes.db"


class Presence:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else default_db_path()
        self._lock = threading.Lock()
        self._seen: Dict[str, Dict] = {}
        self._written: Dict[str, float] = {}
        self._ws: Dict[str, int] = {}
        self._loaded = False

    # -- base ---------------------------------------------------------------
    def _conn(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5)
        conn.executescript(_SCHEMA)
        return conn

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            with self._conn() as conn:
                for node_id, first, last, via, detail in conn.execute(
                    "SELECT node_id, first_seen, last_seen, via, detail FROM node_seen"
                ):
                    self._seen[node_id] = {"first_seen": first, "last_seen": last, "via": via, "detail": detail or ""}
                    self._written[node_id] = last or 0.0
        except Exception as e:
            logger.warning("No se pudo leer %s: %s", self.db_path, e)

    def _persist(self, node_id: str, row: Dict) -> None:
        try:
            with self._conn() as conn:
                conn.execute(
                    "INSERT INTO node_seen (node_id, first_seen, last_seen, via, detail) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(node_id) DO UPDATE SET last_seen=excluded.last_seen, via=excluded.via, detail=excluded.detail",
                    (node_id, row["first_seen"], row["last_seen"], row["via"], row["detail"]),
                )
            self._written[node_id] = row["last_seen"]
        except Exception as e:
            logger.warning("No se pudo guardar la señal de %s: %s", node_id, e)

    # -- registro -----------------------------------------------------------
    @staticmethod
    def _node_id(name: str) -> Optional[str]:
        node = catalog.resolve(name)
        if node and node.kind == "nodo":
            return node.node_id
        return None

    def record(self, name: str, via: str, detail: str = "", now: Optional[float] = None) -> Optional[str]:
        """Anota que el nodo dio señal. Devuelve su id técnico, o None si no es un nodo conocido."""
        node_id = self._node_id(name)
        if not node_id:
            return None
        now = now if now is not None else time.time()
        with self._lock:
            self._load()
            prev = self._seen.get(node_id)
            row = {
                "first_seen": prev["first_seen"] if prev else now,
                "last_seen": now,
                "via": str(via)[:40],
                "detail": str(detail or "")[:200],
            }
            self._seen[node_id] = row
            stale = now - self._written.get(node_id, 0.0) >= WRITE_EVERY_S
            if not prev or stale or prev.get("via") != row["via"]:
                self._persist(node_id, row)
        return node_id

    def connected(self, name: str) -> Optional[str]:
        node_id = self.record(name, "websocket", "conectado")
        if node_id:
            with self._lock:
                self._ws[node_id] = self._ws.get(node_id, 0) + 1
        return node_id

    def disconnected(self, name: str) -> Optional[str]:
        node_id = self._node_id(name)
        if node_id:
            with self._lock:
                self._ws[node_id] = max(0, self._ws.get(node_id, 0) - 1)
            self.record(node_id, "websocket", "desconectado")
        return node_id

    # -- consulta -----------------------------------------------------------
    def snapshot(self) -> Dict[str, Dict]:
        with self._lock:
            self._load()
            out = {k: dict(v) for k, v in self._seen.items()}
            for node_id, count in self._ws.items():
                out.setdefault(node_id, {"first_seen": None, "last_seen": None, "via": "", "detail": ""})
                out[node_id]["ws"] = count > 0
        return out

    def status(self, node_id: str, now: Optional[float] = None) -> Dict:
        """Estado legible: {'icon', 'text', 'last_seen', 'via'}."""
        now = now if now is not None else time.time()
        row = self.snapshot().get(node_id)
        if row and row.get("ws"):
            return {"icon": "🟢", "text": "conectado (WebSocket)", "last_seen": row.get("last_seen"), "via": "websocket"}
        if not row or not row.get("last_seen"):
            return {"icon": "⚪", "text": "sin señal registrada", "last_seen": None, "via": ""}
        age = now - float(row["last_seen"])
        via = row.get("via") or ""
        if age <= ACTIVE_S:
            icon, text = "🟢", f"activo, última señal hace {humanize(age)}"
        elif age <= RECENT_S:
            icon, text = "🟡", f"visto hace {humanize(age)}"
        else:
            icon, text = "🔴", f"sin señal desde hace {humanize(age)}"
        if via:
            text += f" ({via})"
        return {"icon": icon, "text": text, "last_seen": row["last_seen"], "via": via}


def humanize(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    if s < 86400:
        return f"{s // 3600} h {s % 3600 // 60} min"
    return f"{s // 86400} d"


def iso(ts: Optional[float]) -> str:
    if not ts:
        return "-"
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")


_PRESENCE: Optional[Presence] = None


def get_presence() -> Presence:
    global _PRESENCE
    if _PRESENCE is None:
        _PRESENCE = Presence()
    return _PRESENCE


def record_seen(name: str, via: str, detail: str = "") -> Optional[str]:
    """Atajo que nunca lanza: para llamarlo desde los handlers de la API."""
    try:
        return get_presence().record(name, via, detail)
    except Exception as e:
        logger.debug("record_seen(%s) falló: %s", name, e)
        return None
