import contextlib
import logging
import os
import re
import sqlite3
import unicodedata
from typing import List, Optional

logger = logging.getLogger("orionXn.memory.mem0")

try:
    from mem0 import Memory
except ImportError:
    Memory = None


def _normalize(text: str) -> str:
    if not text:
        return ""
    t = unicodedata.normalize("NFKD", text).encode("ASCII", "ignore").decode("utf-8").lower()
    return re.sub(r"[^\w\s]", " ", t).strip()


class Mem0MemoryAdapter:
    """
    Capa de memoria episódica adaptativa basada en Mem0 con persistencia SQLite y fallback fail-safe.
    Garantiza modo WAL, busy_timeout >= 30s y extracción/recuperación rápida de hechos por usuario.
    """

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or os.environ.get("HERMES_DB_PATH", "data/hermes_memory.db")
        self.mem0_client = None
        self._init_store()

    def close(self) -> None:
        """Cierra de forma segura las conexiones SQLite persistentes para evitar locks en Windows."""
        if getattr(self, "_conn", None):
            with contextlib.suppress(Exception):
                self._conn.close()
            self._conn = None

    def _init_store(self) -> None:
        if self.db_path != ":memory:":
            parent = os.path.dirname(self.db_path)
            if parent:
                os.makedirs(parent, exist_ok=True)

        # Crear conexión local de verificación y esquema
        self._conn = sqlite3.connect(self.db_path, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA busy_timeout = 30000;")
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS mem0_facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    fact TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_mem0_user ON mem0_facts(user_id);")

        # Intentar inicializar Mem0 si está disponible
        if Memory is not None:
            try:
                config = {
                    "vector_store": {
                        "provider": "qdrant",
                        "config": {"path": self.db_path + "_qdrant" if self.db_path != ":memory:" else ":memory:"},
                    }
                }
                self.mem0_client = Memory.from_config(config)
                logger.info("🧠 [Mem0] Cliente nativo inicializado con éxito.")
            except Exception as e:
                logger.debug(f"ℹ️ [Mem0] No se pudo inicializar Mem0 nativo ({e}). Usando fallback SQLite.")
                self.mem0_client = None

    def add_fact(self, user_id: str, fact_text: str) -> bool:
        if not user_id or not fact_text or not fact_text.strip():
            return False

        clean_fact = fact_text.strip()

        # Intentar con Mem0 nativo primero
        if self.mem0_client:
            try:
                self.mem0_client.add(clean_fact, user_id=user_id)
            except Exception as e:
                logger.debug(f"Aviso al guardar con Mem0 nativo: {e}")

        # Almacenar en tabla relacional con WAL
        try:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO mem0_facts (user_id, fact) VALUES (?, ?)",
                    (user_id, clean_fact),
                )
            return True
        except Exception as e:
            logger.error(f"❌ [Mem0] Error al insertar hecho en SQLite: {e}")
            return False

    def get_relevant_memories(self, user_id: str, query: str, limit: int = 5) -> List[str]:
        if not user_id or not query:
            return []

        # Intentar búsqueda con Mem0 nativo
        if self.mem0_client:
            try:
                results = self.mem0_client.search(query, filters={"user_id": user_id})
                if results and isinstance(results, list):
                    texts = [r.get("memory", "") for r in results if isinstance(r, dict) and r.get("memory")]
                    if texts:
                        return texts[:limit]
            except Exception as e:
                logger.debug(f"Aviso en búsqueda Mem0 nativo: {e}")

        # Fallback de búsqueda sobre SQLite
        try:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT fact FROM mem0_facts WHERE user_id = ? ORDER BY id DESC LIMIT 50",
                (user_id,),
            )
            rows = cur.fetchall()
            if not rows:
                return []

            q_words = set(_normalize(query).split())
            scored = []
            for r in rows:
                fact_str = r["fact"]
                f_words = set(_normalize(fact_str).split())
                score = len(q_words & f_words)
                scored.append((score, fact_str))

            # Ordenar por mayor coincidencia y antigüedad
            scored.sort(key=lambda x: x[0], reverse=True)
            return [text for score, text in scored if score > 0][:limit] or [r["fact"] for r in rows[:limit]]
        except Exception as e:
            logger.error(f"❌ [Mem0] Error consultando hechos: {e}")
            return []

    def delete_user_memories(self, user_id: str) -> bool:
        if not user_id:
            return False
        try:
            with self._conn:
                self._conn.execute("DELETE FROM mem0_facts WHERE user_id = ?", (user_id,))
            return True
        except Exception as e:
            logger.error(f"❌ [Mem0] Error borrando hechos: {e}")
            return False
