import contextlib
import gc
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import struct
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import config

logger = logging.getLogger("orionXn.memory")


def _normalize_temporal_ts(val: Optional[str]) -> str:
    """Normaliza timestamps ISO/SQLite a formato UTC compatible con SQLite ('YYYY-MM-DD HH:MM:SS' o 'YYYY-MM-DD')."""
    if not val:
        return ""
    raw = str(val).strip()
    if not raw:
        return ""
    if len(raw) == 10 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return raw
    candidate = f"{raw[:-1]}+00:00" if raw.endswith("Z") else raw
    try:
        dt = datetime.fromisoformat(candidate)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return raw


def _build_current_fact_sql(alias: str = "") -> str:
    """Cláusula SQL compartida que valida estado activo y no expiración temporal en tiempo de lectura."""
    prefix = f"{alias}." if alias else ""
    vu = f"{prefix}valid_until"
    vu_trim = f"trim({vu})"
    return (
        f"{prefix}is_current = 1 "
        f"AND COALESCE(NULLIF({prefix}status, ''), 'active') = 'active' "
        f"AND ({vu} IS NULL OR {vu_trim} = '' "
        f"OR (length({vu_trim}) = 10 AND date({vu_trim}) >= date('now')) "
        f"OR (length({vu_trim}) > 10 AND julianday({vu_trim}) > julianday('now')))"
    )


def _build_expired_fact_sql(alias: str = "") -> str:
    """Cláusula SQL compartida para identificar hechos con valid_until vencido."""
    prefix = f"{alias}." if alias else ""
    vu = f"{prefix}valid_until"
    vu_trim = f"trim({vu})"
    return (
        f"{vu} IS NOT NULL AND {vu_trim} != '' "
        f"AND ((length({vu_trim}) = 10 AND date({vu_trim}) < date('now')) "
        f"OR (length({vu_trim}) > 10 AND julianday({vu_trim}) <= julianday('now')))"
    )


def _build_as_of_fact_sql(as_of: str, alias: str = "") -> Tuple[str, List[str]]:
    """Cláusula SQL [valid_from, valid_until) parametrizada para consultas históricas time-travel."""
    ts = _normalize_temporal_ts(as_of)
    prefix = f"{alias}." if alias else ""
    vf = f"{prefix}valid_from"
    vu = f"{prefix}valid_until"
    vf_trim = f"trim({vf})"
    vu_trim = f"trim({vu})"
    clause = (
        f"({vf} IS NULL OR {vf_trim} = '' OR julianday({vf_trim}) <= julianday(?)) "
        f"AND ({vu} IS NULL OR {vu_trim} = '' "
        f"OR (length({vu_trim}) = 10 AND date({vu_trim}) > date(?)) "
        f"OR (length({vu_trim}) > 10 AND julianday({vu_trim}) > julianday(?)))"
    )
    return clause, [ts, ts, ts]


_CURRENT_FACT_SQL = _build_current_fact_sql()
_EXPIRED_FACT_SQL = _build_expired_fact_sql()

# Intentar cargar FastEmbed para embeddings locales de ultra-alta velocidad
try:
    from fastembed import TextEmbedding

    HAS_FASTEMBED = True
except ImportError:
    HAS_FASTEMBED = False
    logger.warning("FastEmbed no está instalado. Usando búsqueda basada en BM25 / Keyword.")

# Intentar cargar FlashRank para Cross-Encoder Reranking
try:
    from flashrank import Ranker, RerankRequest

    HAS_FLASHRANK = True
except ImportError:
    HAS_FLASHRANK = False
    logger.warning("FlashRank no está instalado. El Cross-Encoder estará deshabilitado.")


class GraphAwareMemoryEngine:
    """
    Segundo Cerebro 3.0 (SOTA): Motor de Búsqueda Híbrida Vectorial (FastEmbed) + SQLite FTS5 (BM25),
    Decaimiento Temporal (Curva de Ebbinghaus) y Grafo de Conocimiento (Obsidian Wikilinks).

    Características:
    1. Búsqueda Vectorial Densa (FastEmbed ONNX).
    2. Búsqueda Léxica FTS5 de Alto Rendimiento (Porter Stemmer + Tokenizer).
    3. Fusión Híbrida RRF (Reciprocal Rank Fusion).
    4. Decaimiento Temporal Dinámico (Priorización de memorias recientes y reforzadas).
    5. Grafo de Conocimiento (1-Hop y 2-Hop Wikilink Expansion).
    6. FactStore: Almacenamiento estructurado de hechos (Sujeto -> Predicado -> Objeto).
    7. HyDE (Hypothetical Document Embeddings): Expansión sintética para queries conceptuales.
    8. Cross-Encoder Reranking (FlashRank ONNX): Reordenamiento contextual de alta precisión.
    9. Semantic Chunking: Segmentación dinámica por gradiente de similitud coseno inter-oraciones.
    """

    def __init__(self, db_path: Optional[Path] = None, model_name: str = "BAAI/bge-small-en-v1.5"):
        self.db_path = db_path or config.VECTOR_INDEX_PATH
        self.model_name = model_name
        self.embedding_model = None
        self.reranker = None
        self._indexing_lock = threading.Lock()
        self._init_sqlite_schema()
        self._init_embedding_model()
        self._init_reranker()
        self.mem0: Optional[Any] = None
        try:
            from memory.mem0_adapter import Mem0MemoryAdapter

            self.mem0 = Mem0MemoryAdapter(db_path=f"{self.db_path!s}.mem0.db")
        except Exception:
            self.mem0 = None

    def close(self) -> None:
        """Cierra conexiones y adaptadores subyacentes para liberar descriptores en disco."""
        if self.mem0 and hasattr(self.mem0, "close"):
            with contextlib.suppress(Exception):
                self.mem0.close()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        with contextlib.suppress(Exception):
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout = 30000;")
        return conn

    def _rescue_single_table(
        self, old_cur: sqlite3.Cursor, tbl: str
    ) -> Optional[Tuple[List[str], List[Tuple[Any, ...]]]]:
        try:
            if cols := [c[1] for c in old_cur.execute(f"PRAGMA table_info([{tbl}])").fetchall()]:
                rows = old_cur.execute(  # safe-sql: tbl sale de preserve_tables (lista fija)
                    f"SELECT * FROM [{tbl}]"
                ).fetchall()
                return (cols, rows)
        except Exception as te:
            logger.warning(f"⚠️ No se pudo rescatar tabla {tbl}: {te}")
        return None

    def _rescue_corrupted_tables(
        self, preserve_tables: List[str]
    ) -> Dict[str, Tuple[List[str], List[Tuple[Any, ...]]]]:
        rescued_data: Dict[str, Tuple[List[str], List[Tuple[Any, ...]]]] = {}
        try:
            old_conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            old_cur = old_conn.cursor()
            for tbl in preserve_tables:
                if res := self._rescue_single_table(old_cur, tbl):
                    rescued_data[tbl] = res
            old_conn.close()
        except Exception as e:
            logger.warning(f"⚠️ Error leyendo DB corrupta antes de rotar: {e}")
        return rescued_data

    def _rotate_corrupted_db_files(self, backup_path: Path) -> None:
        for suffix in ["", "-wal", "-shm"]:
            p = Path(str(self.db_path) + suffix)
            if p.exists():
                with contextlib.suppress(Exception):
                    if suffix == "":
                        p.replace(backup_path)
                    else:
                        p.unlink(missing_ok=True)

    @staticmethod
    def _insert_rescued_row(cur: sqlite3.Cursor, query: str, r: Any) -> None:
        with contextlib.suppress(Exception):
            cur.execute(query, r)

    def _restore_rescued_tables(self, rescued_data: Dict[str, Tuple[List[str], List[Tuple[Any, ...]]]]) -> None:
        conn = self._get_connection()
        cur = conn.cursor()
        for tbl, (cols, rows) in rescued_data.items():
            if not rows:
                continue
            placeholders = ", ".join(["?"] * len(cols))
            col_names = ", ".join(cols)
            query = f"INSERT OR IGNORE INTO [{tbl}] ({col_names}) VALUES ({placeholders})"
            for r in rows:
                self._insert_rescued_row(cur, query, r)
        conn.commit()
        conn.close()

    def repair_if_corrupted(self, force: bool = False) -> bool:
        """Detecta y repara corrupción física en vector_store.db rescatando tablas intactas y reconstruyendo el índice."""
        if not self.db_path.exists():
            self._init_sqlite_schema()
            return True

        needs_repair = force
        if not needs_repair:
            try:
                conn = sqlite3.connect(str(self.db_path), timeout=30.0)
                chk = conn.execute("PRAGMA quick_check;").fetchone()
                conn.close()
                if not chk or chk[0] != "ok":
                    needs_repair = True
            except sqlite3.DatabaseError:
                needs_repair = True

        if not needs_repair:
            return False

        logger.warning(f"🛠️ [Self-Heal] Detectada corrupción en {self.db_path}. Iniciando rescate y reconstrucción...")
        backup_path = self.db_path.with_suffix(f".db.corrupt.{int(time.time())}")
        preserve_tables = [
            "agent_facts",
            "agent_observations",
            "agent_observations_history",
            "agent_relations",
            "agent_sessions",
            "sync_apply_deferred",
            "agent_episodes",
            "agent_playbooks",
        ]
        rescued_data = self._rescue_corrupted_tables(preserve_tables)
        self._rotate_corrupted_db_files(backup_path)
        self._init_sqlite_schema()
        self._restore_rescued_tables(rescued_data)
        logger.info(f"✅ [Self-Heal] Base de datos {self.db_path} reconstruida. Rescatadas {len(rescued_data)} tablas.")
        return True

    def _init_sqlite_schema(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._get_connection()
        cur = conn.cursor()
        with contextlib.suppress(Exception):
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA busy_timeout = 30000;")

        # 1. Tabla de Chunks de Texto y Embeddings
        cur.execute("""
            CREATE TABLE IF NOT EXISTS vault_chunks (
                id TEXT PRIMARY KEY,
                file_path TEXT,
                title TEXT,
                chunk_index INTEGER,
                content TEXT,
                mtime REAL,
                embedding BLOB,
                access_count INTEGER DEFAULT 0,
                last_accessed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Migraciones seguras para bases de datos existentes
        with contextlib.suppress(sqlite3.OperationalError):
            cur.execute("ALTER TABLE vault_chunks ADD COLUMN access_count INTEGER DEFAULT 0")
        with contextlib.suppress(sqlite3.OperationalError):
            cur.execute("ALTER TABLE vault_chunks ADD COLUMN last_accessed_at TEXT DEFAULT ''")

        cur.execute("CREATE INDEX IF NOT EXISTS idx_vault_file ON vault_chunks(file_path)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_vault_mtime ON vault_chunks(mtime)")

        # 2. Tabla Virtual FTS5 para Búsqueda Léxica Ultrarrápida (BM25)
        cur.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS vault_chunks_fts USING fts5(
                id UNINDEXED,
                title,
                content,
                file_path UNINDEXED,
                tokenize='porter unicode61'
            )
        """)

        # 3. Tabla de Nodos del Grafo (Notas y Metadatos)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS vault_nodes (
                node_id TEXT PRIMARY KEY,
                title TEXT,
                file_path TEXT,
                tags_json TEXT,
                frontmatter_json TEXT,
                mtime REAL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # 4. Tabla de Aristas del Grafo (Enlaces Bidireccionales [[Wikilinks]])
        cur.execute("""
            CREATE TABLE IF NOT EXISTS vault_edges (
                source_title TEXT,
                target_title TEXT,
                link_type TEXT DEFAULT 'wikilink',
                PRIMARY KEY (source_title, target_title)
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_edge_source ON vault_edges(source_title)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_edge_target ON vault_edges(target_title)")

        # 5. Tabla de Hechos y Entidades Estructuradas (FactStore / Semantic Memory)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS agent_facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT,
                predicate TEXT,
                object_val TEXT,
                confidence REAL DEFAULT 1.0,
                source TEXT,
                access_count INTEGER DEFAULT 0,
                valid_from TEXT DEFAULT '',
                valid_until TEXT DEFAULT '',
                is_current INTEGER DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_accessed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                entity_type TEXT DEFAULT 'general',
                status TEXT DEFAULT 'active',
                superseded_by INTEGER DEFAULT NULL
            )
        """)

        # Migraciones para validez temporal, accesos y ontología semántica
        def _add_col_safe(table: str, col: str, col_def: str) -> None:
            with contextlib.suppress(sqlite3.OperationalError):
                cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")

        for col, col_def in [
            ("access_count", "INTEGER DEFAULT 0"),
            ("last_accessed_at", "TEXT DEFAULT ''"),
            ("valid_from", "TEXT DEFAULT ''"),
            ("valid_until", "TEXT DEFAULT ''"),
            ("is_current", "INTEGER DEFAULT 1"),
            ("entity_type", "TEXT DEFAULT 'general'"),
            ("status", "TEXT DEFAULT 'active'"),
            ("superseded_by", "INTEGER DEFAULT NULL"),
        ]:
            _add_col_safe("agent_facts", col, col_def)
            _add_col_safe("vault_edges", col, col_def)

        cur.execute("CREATE INDEX IF NOT EXISTS idx_facts_subj ON agent_facts(subject)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_facts_status ON agent_facts(status, is_current)")

        # 6. Tabla de Memoria de Procedimientos (Playbooks y Recetas Operativas)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS agent_playbooks (
                playbook_id TEXT PRIMARY KEY,
                name TEXT,
                category TEXT DEFAULT 'general',
                trigger_pattern TEXT,
                steps_json TEXT,
                code_snippet TEXT,
                success_count INTEGER DEFAULT 0,
                failure_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_executed_at TEXT DEFAULT ''
            )
        """)
        cur.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS agent_playbooks_fts USING fts5(
                playbook_id UNINDEXED,
                name,
                category,
                trigger_pattern,
                steps_json,
                code_snippet,
                tokenize='porter unicode61'
            )
        """)

        # 7. Tabla de Reflection Buffer y Prevención de Errores
        cur.execute("""
            CREATE TABLE IF NOT EXISTS agent_reflections (
                reflection_id TEXT PRIMARY KEY,
                category TEXT DEFAULT 'general',
                context_intent TEXT,
                failed_action TEXT,
                error_signature TEXT,
                root_cause TEXT,
                corrective_fix TEXT,
                times_prevented INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_triggered_at TEXT DEFAULT ''
            )
        """)
        cur.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS agent_reflections_fts USING fts5(
                reflection_id UNINDEXED,
                category,
                context_intent,
                failed_action,
                error_signature,
                root_cause,
                corrective_fix,
                tokenize='porter unicode61'
            )
        """)

        # 8. Tabla de Observaciones Curadas (SOTA Engram: Topic Keys + Upsert + Versionado)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS agent_observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic_key TEXT,
                scope TEXT DEFAULT 'project',
                project TEXT DEFAULT 'orionXn',
                type TEXT DEFAULT 'discovery',
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                normalized_hash TEXT,
                revision_count INTEGER DEFAULT 1,
                duplicate_count INTEGER DEFAULT 0,
                session_id TEXT DEFAULT '',
                last_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                deleted_at TEXT DEFAULT NULL
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_obs_topic ON agent_observations(project, scope, topic_key)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_obs_hash ON agent_observations(project, scope, normalized_hash)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_obs_session ON agent_observations(session_id)")

        # FTS5 virtual table para agent_observations
        cur.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS agent_observations_fts USING fts5(
                id UNINDEXED,
                topic_key,
                title,
                content,
                type,
                project,
                tokenize='porter unicode61'
            )
        """)

        # Triggers de sincronización FTS5 para agent_observations
        cur.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_obs_insert AFTER INSERT ON agent_observations BEGIN
                INSERT INTO agent_observations_fts(id, topic_key, title, content, type, project)
                VALUES (new.id, new.topic_key, new.title, new.content, new.type, new.project);
            END;
        """)
        cur.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_obs_delete AFTER DELETE ON agent_observations BEGIN
                DELETE FROM agent_observations_fts WHERE id = old.id;
            END;
        """)
        cur.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_obs_update AFTER UPDATE ON agent_observations BEGIN
                DELETE FROM agent_observations_fts WHERE id = old.id;
                INSERT INTO agent_observations_fts(id, topic_key, title, content, type, project)
                VALUES (new.id, new.topic_key, new.title, new.content, new.type, new.project);
            END;
        """)

        # 9. Histórico de Revisiones de Observaciones (Audit Log de Upserts por Topic Key)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS agent_observations_history (
                history_id INTEGER PRIMARY KEY AUTOINCREMENT,
                observation_id INTEGER,
                revision_number INTEGER,
                title TEXT,
                content TEXT,
                topic_key TEXT,
                modified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_obs_hist_id ON agent_observations_history(observation_id)")

        # 10. Relaciones Semánticas y Arbitraje de Conflictos (Engram: conflicts_with, supersedes)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS agent_relations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sync_id TEXT UNIQUE,
                source_id INTEGER,
                target_id INTEGER,
                relation TEXT NOT NULL,
                judgment_status TEXT DEFAULT 'pending',
                reason TEXT DEFAULT '',
                confidence REAL DEFAULT 1.0,
                session_id TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_rel_source ON agent_relations(source_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_rel_target ON agent_relations(target_id)")

        # 11. Sesiones de Agentes y Handoffs de Compactación
        cur.execute("""
            CREATE TABLE IF NOT EXISTS agent_sessions (
                session_id TEXT PRIMARY KEY,
                project TEXT DEFAULT 'orionXn',
                node_id TEXT DEFAULT 'local',
                goal TEXT DEFAULT '',
                discoveries TEXT DEFAULT '',
                accomplished_json TEXT DEFAULT '[]',
                next_steps_json TEXT DEFAULT '[]',
                files_touched_json TEXT DEFAULT '[]',
                status TEXT DEFAULT 'active',
                started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                ended_at TEXT DEFAULT ''
            )
        """)

        # 12. Cola de Mutaciones Diferidas (SmartMerger / Sync Resilience)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sync_apply_deferred (
                sync_id TEXT PRIMARY KEY,
                entity TEXT NOT NULL,
                payload TEXT NOT NULL,
                apply_status TEXT DEFAULT 'deferred',
                retry_count INTEGER DEFAULT 0,
                last_error TEXT DEFAULT '',
                last_attempted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                first_seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # 13. Tabla de Memoria Episódica (The 5-Layer Playbook: agent_episodes)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS agent_episodes (
                task_id TEXT PRIMARY KEY,
                task_type TEXT DEFAULT 'general',
                task_description TEXT NOT NULL,
                approach TEXT DEFAULT '',
                outcome TEXT DEFAULT 'success',
                key_decisions_json TEXT DEFAULT '[]',
                errors_encountered_json TEXT DEFAULT '[]',
                resolution TEXT DEFAULT '',
                user_feedback TEXT DEFAULT '',
                tokens_used INTEGER DEFAULT 0,
                duration_seconds REAL DEFAULT 0.0,
                is_pinned INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_episodes_type ON agent_episodes(task_type)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_episodes_outcome ON agent_episodes(outcome)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_episodes_created ON agent_episodes(created_at)")

        # FTS5 virtual table para recuperación léxica por similitud de episodios (Pre-task retrieval)
        cur.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS agent_episodes_fts USING fts5(
                task_id UNINDEXED,
                task_type,
                task_description,
                approach,
                resolution,
                key_decisions_json,
                tokenize='porter unicode61'
            )
        """)

        # Triggers para sincronización automática de agent_episodes con FTS5
        cur.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_episodes_insert AFTER INSERT ON agent_episodes BEGIN
                INSERT INTO agent_episodes_fts(task_id, task_type, task_description, approach, resolution, key_decisions_json)
                VALUES (new.task_id, new.task_type, new.task_description, new.approach, new.resolution, new.key_decisions_json);
            END;
        """)
        cur.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_episodes_delete AFTER DELETE ON agent_episodes BEGIN
                DELETE FROM agent_episodes_fts WHERE task_id = old.task_id;
            END;
        """)
        cur.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_episodes_update AFTER UPDATE ON agent_episodes BEGIN
                DELETE FROM agent_episodes_fts WHERE task_id = old.task_id;
                INSERT INTO agent_episodes_fts(task_id, task_type, task_description, approach, resolution, key_decisions_json)
                VALUES (new.task_id, new.task_type, new.task_description, new.approach, new.resolution, new.key_decisions_json);
            END;
        """)

        conn.commit()
        conn.close()

    def _init_embedding_model(self):
        if HAS_FASTEMBED:
            try:
                logger.info(f"🧠 Cargando modelo de embeddings FastEmbed: {self.model_name}...")
                self.embedding_model = TextEmbedding(model_name=self.model_name)
                logger.info("✅ FastEmbed inicializado correctamente en CPU.")
            except Exception as e:
                logger.error(f"Error inicializando FastEmbed: {e}")
                self.embedding_model = None

    def _init_reranker(self):
        if HAS_FLASHRANK:
            try:
                base_data = getattr(config, "DATA_DIR", Path("data"))
                cache_path = getattr(config, "MODELS_DIR", Path(base_data) / "models")
                Path(cache_path).mkdir(parents=True, exist_ok=True)
                self.reranker = Ranker(model_name="ms-marco-TinyBERT-L-2-v2", cache_dir=str(cache_path))
                logger.info("✅ FlashRank Cross-Encoder reranker inicializado correctamente.")
            except Exception as e:
                logger.debug(f"FlashRank init fallback: {e}")
                self.reranker = None

    def _embed_text(self, text: str) -> Optional[List[float]]:
        if not self.embedding_model or not text.strip():
            return None
        try:
            generator = self.embedding_model.embed([text])
            return list(next(generator))
        except Exception as e:
            logger.error(f"Error generando embedding: {e}")
            return None

    def _embed_batch(self, texts: List[str]) -> List[Optional[List[float]]]:
        """Vectoriza un lote de textos en sub-lotes controlados evitando picos de RAM en ONNX."""
        if not self.embedding_model or not texts:
            return [None] * len(texts)
        valid_indices = [i for i, t in enumerate(texts) if t and t.strip()]
        if not valid_indices:
            return [None] * len(texts)
        try:
            valid_texts = [texts[i] for i in valid_indices]
            embeddings: List[Any] = []
            BATCH_SIZE = 32
            for start_idx in range(0, len(valid_texts), BATCH_SIZE):
                batch_slice = valid_texts[start_idx : start_idx + BATCH_SIZE]
                embeddings.extend(list(self.embedding_model.embed(batch_slice, batch_size=BATCH_SIZE)))
            results: List[Optional[List[float]]] = [None] * len(texts)
            for idx, emb in zip(valid_indices, embeddings, strict=False):
                results[idx] = list(emb)
            return results
        except Exception as e:
            logger.error(f"Error generando batch de embeddings: {e}")
            return [self._embed_text(t) for t in texts]

    def _serialize_vec(self, vec: List[float]) -> bytes:
        return struct.pack(f"{len(vec)}f", *vec)

    def _deserialize_vec(self, blob: bytes) -> List[float]:
        num_floats = len(blob) // 4
        return list(struct.unpack(f"{num_floats}f", blob))

    def _cosine_similarity(self, vec_a: List[float], vec_b: List[float]) -> float:
        if len(vec_a) != len(vec_b):
            return 0.0
        dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=True))
        norm_a = math.sqrt(sum(a * a for a in vec_a))
        norm_b = math.sqrt(sum(b * b for b in vec_b))
        return 0.0 if norm_a == 0.0 or norm_b == 0.0 else dot / (norm_a * norm_b)

    def _calculate_temporal_decay(self, mtime: float, lambda_decay: float = 0.015) -> float:
        """
        Calcula el factor de decaimiento temporal basado en la curva de olvido de Ebbinghaus.
        mtime: timestamp POSIX de la última modificación.
        lambda_decay: tasa de decaimiento (0.015 equivale a half-life ~46 días).
        Retorna factor entre 0.25 (piso mínimo para recuerdos históricos) y 1.0 (máxima frescura).
        """
        now = time.time()
        days_elapsed = max(0.0, (now - mtime) / 86400.0)
        decay = math.exp(-lambda_decay * days_elapsed)
        return max(0.25, min(1.0, decay))

    def _parse_frontmatter_and_links(self, content: str) -> Tuple[Dict[str, Any], Set[str], Set[str]]:
        """Extrae Frontmatter YAML, Tags y Enlaces [[Wikilinks]] de una nota de Obsidian."""
        frontmatter = {}
        links = set()

        # 1. Parsear Frontmatter YAML si existe
        if content.startswith("---"):
            parts = content.split("---", 2)
            if len(parts) >= 3:
                yaml_block = parts[1]
                for line in yaml_block.splitlines():
                    if ":" in line:
                        k, v = line.split(":", 1)
                        frontmatter[k.strip().lower()] = v.strip()

        # 2. Parsear Tags (#tema, #proyecto/subproyecto)
        tag_matches = re.findall(r"(?:^|\s)#([a-zA-Z0-9_\-/]+)", content)
        tags = {t.strip() for t in tag_matches}
        # 3. Parsear Wikilinks [[NombreNota]] o [[NombreNota|Alias]]
        link_matches = re.findall(r"\[\[([^\]|#]+)(?:\|[^\]]+)?\]\]", content)
        for link_item in link_matches:
            if target_clean := link_item.strip().replace(".md", ""):
                links.add(target_clean)

        return frontmatter, tags, links

    def _chunk_structural(self, content: str, max_chunk_chars: int = 800) -> List[str]:
        lines = content.splitlines()
        chunks: List[str] = []
        current_chunk: List[str] = []
        current_len = 0

        for line in lines:
            if line.startswith(("# ", "## ", "### ")) and current_len > 300:
                chunks.append("\n".join(current_chunk).strip())
                current_chunk = [line]
                current_len = len(line)
            else:
                current_chunk.append(line)
                current_len += len(line) + 1
                if current_len >= max_chunk_chars:
                    chunks.append("\n".join(current_chunk).strip())
                    current_chunk = []
                    current_len = 0

        if current_chunk:
            chunks.append("\n".join(current_chunk).strip())

        return [c for c in chunks if len(c.strip()) > 20]

    def _split_markdown_sections(self, content: str) -> List[str]:
        """Divide Markdown en secciones por encabezados (# a ####) ignorando comentarios dentro de bloques de código."""
        sections: List[str] = []
        current_lines: List[str] = []
        in_code_fence = False

        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith(("```", "~~~")):
                in_code_fence = not in_code_fence
            elif not in_code_fence and re.match(r"^#{1,4}\s+", line) and current_lines:
                sections.append("\n".join(current_lines).strip())
                current_lines = [line]
                continue
            current_lines.append(line)

        if current_lines:
            sections.append("\n".join(current_lines).strip())
        return [s for s in sections if s]

    def _split_body_into_units(self, body: str) -> List[Tuple[str, str]]:
        """
        Divide el cuerpo de una sección en unidades semánticas (texto, separador),
        preservando bloques de código cercados, saltos de lista y oraciones Unicode en español.
        """
        fence_pattern = re.compile(r"(```[\s\S]*?```|~~~[\s\S]*?~~~)")
        parts = fence_pattern.split(body)
        units: List[Tuple[str, str]] = []

        sent_split_re = re.compile(r"(\n+|(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÜÑ0-9¿¡\*\[`\-•]))")

        for part in parts:
            if not part or not part.strip():
                continue
            if part.startswith(("```", "~~~")):
                units.append((part.strip(), "\n\n"))
                continue

            tokens = sent_split_re.split(part.strip())
            idx = 0
            while idx < len(tokens):
                seg = tokens[idx].strip()
                sep = tokens[idx + 1] if (idx + 1) < len(tokens) else "\n"
                norm_sep = "\n" if "\n" in sep else " "
                if seg:
                    units.append((seg, norm_sep))
                idx += 2

        return units

    def _chunk_semantic(
        self,
        content: str,
        max_chunk_chars: int = 800,
        min_chunk_chars: int = 150,
        similarity_threshold: float = 0.55,
    ) -> List[str]:
        """
        Segmentación Semántica SOTA:
        1. Preserva encabezados Markdown estructurales y bloques de código cercados.
        2. Vectoriza en batch (ONNX) y detecta caídas en la similitud coseno inter-oraciones.
        3. Conserva separadores originales (listas, tablas y saltos de línea).
        """
        if not content.strip():
            return []

        sections = self._split_markdown_sections(content)
        chunks: List[str] = []

        for sec_text in sections:
            lines = sec_text.splitlines()
            if lines and re.match(r"^#{1,4}\s+", lines[0]):
                header_prefix = lines[0].strip() + "\n"
                body = "\n".join(lines[1:]).strip()
            else:
                header_prefix = ""
                body = sec_text

            if not body:
                if len(header_prefix.strip()) > 20:
                    chunks.append(header_prefix.strip())
                continue

            if len(header_prefix) + len(body) <= max_chunk_chars:
                full_sec = f"{header_prefix}{body}".strip()
                if len(full_sec) > 20:
                    chunks.append(full_sec)
                continue

            units = self._split_body_into_units(body)
            if len(units) <= 1 or not self.embedding_model:
                chunks.extend(self._chunk_structural(f"{header_prefix}{body}", max_chunk_chars))
                continue

            unit_texts = [u[0] for u in units]
            sent_vecs = self._embed_batch(unit_texts)
            chunks.extend(
                self._assemble_semantic_chunks(
                    header_prefix, units, sent_vecs, max_chunk_chars, min_chunk_chars, similarity_threshold
                )
            )

        return [c for c in chunks if len(c.strip()) > 20]

    def _assemble_semantic_chunks(
        self,
        header_prefix: str,
        units: List[Tuple[str, str]],
        sent_vecs: List[Optional[List[float]]],
        max_chunk_chars: int,
        min_chunk_chars: int,
        similarity_threshold: float,
    ) -> List[str]:
        """Ensambla unidades semánticas según el gradiente de similitud coseno y límites de longitud."""
        assembled: List[str] = []
        curr_buf = units[0][0]
        curr_sep = units[0][1]
        curr_len = len(header_prefix) + len(curr_buf)

        for i in range(len(units) - 1):
            next_text, next_sep = units[i + 1]
            v_curr, v_next = sent_vecs[i], sent_vecs[i + 1]
            sim = self._cosine_similarity(v_curr, v_next) if (v_curr and v_next) else 1.0

            is_semantic_drop = sim < similarity_threshold and curr_len >= min_chunk_chars
            is_overflow = (curr_len + len(curr_sep) + len(next_text)) > max_chunk_chars

            if is_semantic_drop or is_overflow:
                chunk_text = f"{header_prefix}{curr_buf}".strip()
                if len(chunk_text) > 20:
                    assembled.append(chunk_text)
                curr_buf = next_text
                curr_sep = next_sep
                curr_len = len(header_prefix) + len(next_text)
            else:
                curr_buf = f"{curr_buf}{curr_sep}{next_text}"
                curr_sep = next_sep
                curr_len = len(header_prefix) + len(curr_buf)

        if curr_buf:
            chunk_text = f"{header_prefix}{curr_buf}".strip()
            if len(chunk_text) > 20:
                assembled.append(chunk_text)

        return assembled

    def _chunk_markdown(self, content: str, max_chunk_chars: int = 800, method: str = "semantic") -> List[str]:
        """Segmentación de Markdown compatible con 'semantic' y 'structural'."""
        if method == "semantic" and self.embedding_model:
            return self._chunk_semantic(content, max_chunk_chars=max_chunk_chars)
        return self._chunk_structural(content, max_chunk_chars=max_chunk_chars)

    def _should_auto_hyde(self, query: str) -> bool:
        """Determina si una consulta es conceptual/interrogativa y se beneficia automáticamente de HyDE."""
        q_clean = query.strip().lower()
        if len(q_clean.split()) < 3:
            return False
        interrogative_prefixes = (
            "¿",
            "como ",
            "cómo ",
            "por que ",
            "por qué ",
            "que es ",
            "qué es ",
            "cual ",
            "cuál ",
            "explica",
            "how ",
            "why ",
            "what ",
        )
        return q_clean.endswith("?") or q_clean.startswith(interrogative_prefixes)

    def _gather_local_prf_context(self, keywords: List[str]) -> List[str]:
        """Extrae fragmentos breves del FactStore local para anclar el documento hipotético en vocabulario real."""
        if not keywords:
            return []
        snippets: List[str] = []
        seen: Set[str] = set()
        with contextlib.suppress(Exception):
            conn = self._get_connection()
            cur = conn.cursor()
            for kw in keywords[:6]:
                cur.execute(
                    """
                    SELECT subject, predicate, object_val FROM agent_facts
                    WHERE is_current = 1
                      AND COALESCE(NULLIF(status, ''), 'active') = 'active'
                      AND (valid_until IS NULL OR trim(valid_until) = ''
                           OR (length(trim(valid_until)) = 10 AND date(trim(valid_until)) >= date('now'))
                           OR (length(trim(valid_until)) > 10 AND julianday(trim(valid_until)) > julianday('now')))
                      AND (subject LIKE ? OR object_val LIKE ?)
                    LIMIT 2
                    """,
                    (f"%{kw}%", f"%{kw}%"),
                )
                for subj, pred, obj_val in cur.fetchall():
                    entry = f"{subj} {pred}: {obj_val}"
                    if entry not in seen:
                        seen.add(entry)
                        snippets.append(entry)
            conn.close()
        return snippets[:4]

    def generate_hypothetical_doc(self, query: str, llm_fn: Optional[Any] = None) -> str:
        """
        Genera un borrador hipotético (HyDE) para proyectar la consulta al espacio semántico de respuestas.
        Si se proporciona un llm_fn, lo invoca; de lo contrario, construye un pasaje declarativo
        anclado en hechos activos del grafo local (Knowledge-Grounded PRF) sin sesgo de plantilla.
        """
        if llm_fn:
            try:
                prompt = (
                    f"Escribe un breve fragmento de nota técnica en Markdown (1 a 2 oraciones, denso en hechos) "
                    f"que respondería directamente a esta consulta: {query}"
                )
                res = llm_fn(prompt)
                if res and isinstance(res, str) and len(res.strip()) > 10:
                    return res.strip()
            except Exception as e:
                logger.debug(f"HyDE generator callback error: {e}")

        stopwords = {
            "como",
            "cómo",
            "para",
            "este",
            "esta",
            "cual",
            "cuál",
            "donde",
            "dónde",
            "cuando",
            "cuándo",
            "porque",
            "por",
            "qué",
            "que",
            "con",
            "los",
            "las",
            "del",
            "una",
            "uno",
            "sobre",
            "entre",
            "hace",
            "hacer",
            "funciona",
            "the",
            "how",
            "what",
            "why",
            "with",
        }
        clean_q = re.sub(r"[¿?¡!\"'()\[\]]", " ", query).strip()
        keywords = [w for w in clean_q.split() if len(w) > 3 and w.lower() not in stopwords]
        prf_facts = self._gather_local_prf_context(keywords)
        kw_summary = ", ".join(keywords[:5]) if keywords else clean_q
        base_doc = f"Nota técnica y guía de referencia sobre {clean_q}. Conceptos clave, parámetros y resolución asociados a {kw_summary}."
        if prf_facts:
            return f"{base_doc} Contexto verificado: {'; '.join(prf_facts)}."
        return base_doc

    @staticmethod
    def _should_skip_vault_file(f: str, rel_path: str, excluded_files: set, excluded_dirs: set) -> bool:
        if not f.endswith(".md") or f in excluded_files:
            return True
        path_parts = set(Path(rel_path).parts)
        return bool(path_parts & excluded_dirs)

    def _discover_vault_notes(
        self, target_dir: Path, excluded_dirs: set, excluded_files: set
    ) -> List[Tuple[Path, str, str, float]]:
        notes: List[Tuple[Path, str, str, float]] = []
        for root, dirs, files in os.walk(str(target_dir)):
            dirs[:] = [d for d in dirs if d not in excluded_dirs]
            for f in files:
                full_path = Path(root) / f
                rel_path = str(full_path.relative_to(target_dir)).replace("\\", "/")
                if not self._should_skip_vault_file(f, rel_path, excluded_files, excluded_dirs):
                    notes.append((full_path, rel_path, f[:-3], full_path.stat().st_mtime))
        return notes

    @staticmethod
    def _is_note_outdated(cur: sqlite3.Cursor, rel_path: str, mtime: float) -> bool:
        cur.execute("SELECT mtime FROM vault_nodes WHERE file_path = ? LIMIT 1", (rel_path,))
        row = cur.fetchone()
        return not (row and abs(row[0] - mtime) < 0.01)

    def _index_note_safe(
        self,
        conn: sqlite3.Connection,
        cur: sqlite3.Cursor,
        full_path: Path,
        rel_path: str,
        note_title: str,
        mtime: float,
    ) -> Tuple[int, sqlite3.Connection, sqlite3.Cursor]:
        try:
            indexed = self._index_single_note(cur, full_path, rel_path, note_title, mtime)
            conn.commit()
            return indexed, conn, cur
        except sqlite3.DatabaseError as db_err:
            logger.error(f"Error SQLite indexando nota '{rel_path}': {db_err}")
            if "malformed" in str(db_err).lower() or "corrupt" in str(db_err).lower():
                with contextlib.suppress(Exception):
                    conn.close()
                self.repair_if_corrupted(force=True)
                new_conn = self._get_connection()
                return 0, new_conn, new_conn.cursor()
            return 0, conn, cur
        except Exception as e:
            logger.error(f"Error indexando nota '{rel_path}': {e}")
            return 0, conn, cur

    def _index_single_note(
        self, cur: sqlite3.Cursor, full_path: Path, rel_path: str, note_title: str, mtime: float
    ) -> int:
        with open(full_path, encoding="utf-8", errors="replace") as note_file:
            text = note_file.read()

        frontmatter, tags, links = self._parse_frontmatter_and_links(text)

        chunks = self._chunk_markdown(text)
        chunk_vecs = self._embed_batch(chunks)
        embedded_chunks = []
        for i, (chunk, vec) in enumerate(zip(chunks, chunk_vecs, strict=False)):
            chunk_id = f"{rel_path}#{i}"
            blob = self._serialize_vec(vec) if vec else None
            embedded_chunks.append((chunk_id, i, chunk, blob))

        # 1. Registrar Nodo de Grafo
        cur.execute(
            """
            INSERT OR REPLACE INTO vault_nodes (node_id, title, file_path, tags_json, frontmatter_json, mtime)
            VALUES (?, ?, ?, ?, ?, ?)
        """,
            (rel_path, note_title, rel_path, json.dumps(list(tags)), json.dumps(frontmatter), mtime),
        )

        # 2. Registrar Aristas de Grafo (Wikilinks) con vigencia temporal activa
        cur.execute("DELETE FROM vault_edges WHERE source_title = ?", (note_title,))
        for target_title in links:
            cur.execute(
                """
                INSERT OR IGNORE INTO vault_edges (source_title, target_title, link_type, valid_from, is_current, status)
                VALUES (?, ?, 'wikilink', datetime('now'), 1, 'active')
            """,
                (note_title, target_title),
            )

        # 3. Limpiar Chunks anteriores (Vectoriales y FTS5)
        cur.execute("DELETE FROM vault_chunks WHERE file_path = ?", (rel_path,))
        cur.execute("DELETE FROM vault_chunks_fts WHERE file_path = ?", (rel_path,))

        indexed = 0
        for chunk_id, i, chunk, blob in embedded_chunks:
            # Inserción en Vector Store
            cur.execute(
                """
                INSERT INTO vault_chunks (id, file_path, title, chunk_index, content, mtime, embedding)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
                (chunk_id, rel_path, note_title, i, chunk, mtime, blob),
            )

            # Inserción en FTS5 Full-Text Search
            cur.execute(
                """
                INSERT INTO vault_chunks_fts (id, title, content, file_path)
                VALUES (?, ?, ?, ?)
            """,
                (chunk_id, note_title, chunk, rel_path),
            )
            indexed += 1
        return indexed

    def index_vault(self, vault_dir: Optional[Path] = None) -> int:
        """Indexa completamente el Vault de Obsidian, actualizando Chunks Vectoriales, Nodos, Grafo y FTS5."""
        if hasattr(self, "_indexing_lock") and not self._indexing_lock.acquire(blocking=False):
            logger.info("⏳ [MemoryEngine] index_vault ya está en ejecución. Saltando invocación concurrente.")
            return 0

        try:
            target_dir = vault_dir or config.VAULT_DIR
            if not target_dir.exists():
                logger.info(f"Directorio de Vault {target_dir} no existe aún.")
                return 0

            EXCLUDED_DIRS = {".git", ".trash", "logs", "Logs", "00-Meta", "trajectories", "backups", "backups_brain"}
            EXCLUDED_FILES = {"AGY_Task_Responses.md", "Registro de Sincronizacion.md", "sync_audit.log"}
            notes = self._discover_vault_notes(target_dir, EXCLUDED_DIRS, EXCLUDED_FILES)
            seen_paths = {rel_path for _, rel_path, _, _ in notes}

            indexed_count = 0
            processed_in_batch = 0
            conn = self._get_connection()
            cur = conn.cursor()

            for full_path, rel_path, note_title, mtime in notes:
                if not self._is_note_outdated(cur, rel_path, mtime):
                    continue

                added, conn, cur = self._index_note_safe(conn, cur, full_path, rel_path, note_title, mtime)
                indexed_count += added
                processed_in_batch += 1
                if processed_in_batch % 10 == 0:
                    gc.collect()

            # Salvaguarda: un Vault sin notas (p. ej. volumen no montado) no vacía el índice.
            if seen_paths:
                try:
                    self._purge_missing_vault_notes(cur, seen_paths)
                except sqlite3.DatabaseError as purge_err:
                    logger.error(f"Error purgando notas borradas del índice del Vault: {purge_err}")

            conn.commit()
            conn.close()
            gc.collect()
            if indexed_count > 0:
                logger.info(
                    f"📚 Indexación del Segundo Cerebro 3.0 completada: {indexed_count} fragmentos, FTS5 y grafo actualizados."
                )
            return indexed_count
        finally:
            if hasattr(self, "_indexing_lock"):
                with contextlib.suppress(RuntimeError):
                    self._indexing_lock.release()

    def _purge_missing_vault_notes(self, cur: sqlite3.Cursor, seen_paths: set) -> int:
        """Borra del índice (nodos, chunks, FTS5 y aristas) las notas que el recorrido ya no encontró."""
        indexed = {
            row[0]
            for row in cur.execute(
                "SELECT file_path FROM vault_nodes UNION SELECT file_path FROM vault_chunks "
                "UNION SELECT file_path FROM vault_chunks_fts"
            )
            if row[0]
        }
        stale = sorted(indexed - seen_paths)
        if not stale:
            return 0
        stale_json = json.dumps(stale)
        stale_titles = [
            row[0]
            for row in cur.execute(
                "SELECT DISTINCT title FROM vault_nodes WHERE file_path IN (SELECT value FROM json_each(?))",
                (stale_json,),
            )
        ]
        cur.execute("DELETE FROM vault_nodes WHERE file_path IN (SELECT value FROM json_each(?))", (stale_json,))
        cur.execute("DELETE FROM vault_chunks WHERE file_path IN (SELECT value FROM json_each(?))", (stale_json,))
        cur.execute("DELETE FROM vault_chunks_fts WHERE file_path IN (SELECT value FROM json_each(?))", (stale_json,))
        # Las aristas van por título: solo se borran si ninguna nota viva comparte ese título.
        cur.execute(
            "DELETE FROM vault_edges WHERE source_title IN (SELECT value FROM json_each(?)) "
            "AND source_title NOT IN (SELECT title FROM vault_nodes WHERE title IS NOT NULL)",
            (json.dumps(stale_titles),),
        )
        logger.info(f"🧹 [MemoryEngine] {len(stale)} notas borradas del Vault purgadas del índice.")
        return len(stale)

    def get_linked_context(self, note_title: str, max_depth: int = 1) -> List[str]:
        """Recupera los enlaces directos (salientes y entrantes/backlinks) de una nota."""
        conn = self._get_connection()
        cur = conn.cursor()

        # Enlaces salientes vigentes
        cur.execute(
            "SELECT target_title FROM vault_edges WHERE source_title = ? AND COALESCE(is_current, 1) = 1",
            (note_title,),
        )
        forward_links = [r[0] for r in cur.fetchall()]

        # Enlaces entrantes vigentes (backlinks)
        cur.execute(
            "SELECT source_title FROM vault_edges WHERE target_title = ? AND COALESCE(is_current, 1) = 1",
            (note_title,),
        )
        backlinks = [r[0] for r in cur.fetchall()]

        conn.close()

        results = []
        if forward_links:
            results.append(f"• Enlaces salientes de [[{note_title}]]: {', '.join(forward_links)}")
        if backlinks:
            results.append(f"• Backlinks referenciando a [[{note_title}]]: {', '.join(backlinks)}")
        return results

    def _fetch_fts_rankings(self, cur: sqlite3.Cursor, query: str) -> Dict[str, int]:
        """Ejecuta búsqueda léxica BM25 sobre FTS5 y retorna el mapa {chunk_id: rank}."""
        clean_fts_query = re.sub(r"[^\w\s]", " ", query).strip()
        fts_rankings: Dict[str, int] = {}
        if not clean_fts_query:
            return fts_rankings
        try:
            if terms := [f'"{t}"*' for t in clean_fts_query.split() if len(t) > 1]:
                fts_sql = " OR ".join(terms)
                cur.execute(
                    """
                    SELECT id, rank FROM vault_chunks_fts
                    WHERE vault_chunks_fts MATCH ?
                    ORDER BY rank LIMIT 30
                    """,
                    (fts_sql,),
                )
                for rank_idx, (cid, _) in enumerate(cur.fetchall(), start=1):
                    fts_rankings[cid] = rank_idx
        except Exception as fts_err:
            logger.debug(f"FTS5 query fallback: {fts_err}")
        return fts_rankings

    def _compute_chunk_vector_similarity(
        self,
        blob: Optional[bytes],
        query_vec: Optional[List[float]],
        hyde_vec: Optional[List[float]],
    ) -> float:
        """Calcula similitud coseno combinando el vector de consulta y el vector HyDE cuando está activo."""
        if not blob:
            return 0.0
        doc_vec = self._deserialize_vec(blob)
        if query_vec and hyde_vec:
            sim_q = self._cosine_similarity(query_vec, doc_vec)
            sim_h = self._cosine_similarity(hyde_vec, doc_vec)
            return (0.4 * sim_q) + (0.6 * sim_h)
        if hyde_vec:
            return self._cosine_similarity(hyde_vec, doc_vec)
        return self._cosine_similarity(query_vec, doc_vec) if query_vec else 0.0

    def _apply_cross_encoder_rerank(
        self,
        query: str,
        scored_results: List[Dict[str, Any]],
        top_k: int,
    ) -> List[Dict[str, Any]]:
        """
        Reordena el pool de candidatos mediante FlashRank Cross-Encoder (ONNX)
        manteniendo la escala matemática canónica de RRF [0, 100/61 ≈ 1.6393].
        """
        if not self.reranker or not scored_results:
            return scored_results

        pool_size = max(top_k * 3, 15)
        candidate_pool = scored_results[:pool_size]
        remainder = scored_results[pool_size:]

        try:
            passages = [{"id": item["id"], "text": f"{item['title']}\n{item['content']}"} for item in candidate_pool]
            req = RerankRequest(query=query, passages=passages)
            reranked = self.reranker.rerank(req)
            if not reranked:
                return scored_results

            raw_scores = [float(r["score"]) for r in reranked]
            max_ce = max(raw_scores)
            min_ce = min(raw_scores)
            ce_span = (max_ce - min_ce) if (max_ce - min_ce) > 1e-9 else 1.0
            max_rrf_scale = 100.0 / 61.0  # Escala canónica RRF en rank=1 (k=60)

            ce_meta: Dict[str, Tuple[int, float, float]] = {}
            for ce_rank, r in enumerate(reranked, start=1):
                raw_s = float(r["score"])
                norm_s = (raw_s - min_ce) / ce_span if len(reranked) > 1 else 1.0
                ce_meta[r["id"]] = (ce_rank, raw_s, norm_s)

            for item in candidate_pool:
                ce_rank, ce_raw, ce_norm = ce_meta.get(item["id"], (len(candidate_pool) + 1, 0.0, 0.0))
                item["cross_encoder_score"] = round(ce_raw, 4)

                # Componente RRF del Cross-Encoder + Componente probabilístico normalizado en escala RRF
                ce_rrf = (1.0 / (60.0 + ce_rank)) * 100.0
                ce_prob_scaled = ce_norm * max_rrf_scale
                ce_calibrated = ((0.5 * ce_rrf) + (0.5 * ce_prob_scaled)) * item["temporal_decay"]

                boosts = item.get("_boosts", 0.0)
                base_decayed = max(0.0, item["score"] - boosts)
                item["score"] = round((base_decayed * 0.45) + (ce_calibrated * 0.55) + boosts, 4)

            candidate_pool.sort(key=lambda x: x["score"], reverse=True)
            return candidate_pool + remainder
        except Exception as r_err:
            logger.debug(f"FlashRank reranking error: {r_err}")
            return scored_results

    def _collect_vector_candidates(
        self,
        all_chunks: List[Tuple[Any, ...]],
        query_vec: Optional[List[float]],
        hyde_vec: Optional[List[float]],
        permission_level: int,
    ) -> List[Tuple[str, float, str, str, str, float, int]]:
        private_markers = ("Perfil_Usuario", "Alertas_Seguridad", "Permisos", "DeadManSwitch")
        candidates = []
        for chunk_id, file_path, title, content, mtime, access_count, blob in all_chunks:
            if permission_level != 0 and any(p in file_path for p in private_markers):
                continue
            v_score = self._compute_chunk_vector_similarity(blob, query_vec, hyde_vec)
            candidates.append((chunk_id, v_score, file_path, title, content, mtime, access_count))
        candidates.sort(key=lambda x: x[1], reverse=True)
        return candidates

    def _score_search_candidates(
        self,
        vector_candidates: List[Tuple[str, float, str, str, str, float, int]],
        vector_rankings: Dict[str, int],
        fts_rankings: Dict[str, int],
        query: str,
    ) -> List[Dict[str, Any]]:
        scored_results = []
        q_lower = query.lower()
        k_const = 60

        for chunk_id, v_score, file_path, title, content, mtime, access_count in vector_candidates:
            rank_vec = vector_rankings.get(chunk_id, 999)
            rank_fts = fts_rankings.get(chunk_id, 999)
            if v_score < 0.30 and rank_fts == 999:
                continue

            rrf_vec = 1.0 / (k_const + rank_vec) if rank_vec <= 40 else 0.0
            rrf_fts = 1.0 / (k_const + rank_fts) if rank_fts <= 40 else 0.0
            decay = self._calculate_temporal_decay(mtime or time.time())
            reinforcement_boost = min(0.20, (access_count or 0) * 0.02)
            title_boost = 0.15 if (title and (title.lower() in q_lower or q_lower in title.lower())) else 0.0
            boosts = reinforcement_boost + title_boost

            base_score = (rrf_vec * 0.65 + rrf_fts * 0.35) * 100.0
            final_score = (base_score * decay) + boosts
            snippet = content[:300].strip() + ("..." if len(content) > 300 else "")

            scored_results.append(
                {
                    "id": chunk_id,
                    "file_path": file_path,
                    "title": title,
                    "content": content,
                    "snippet": snippet,
                    "vector_sim": round(v_score, 4),
                    "temporal_decay": round(decay, 3),
                    "score": round(final_score, 4),
                    "_boosts": boosts,
                }
            )

        scored_results.sort(key=lambda x: x["score"], reverse=True)
        return scored_results

    def search(
        self,
        query: str,
        top_k: int = 5,
        permission_level: int = 0,
        expand_graph: bool = True,
        use_hyde: Optional[bool] = None,
        hypothetical_doc: Optional[str] = None,
        rerank: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Búsqueda Híbrida SOTA 4.0:
        1. HyDE (Hypothetical Document Embeddings): Auto-activable en preguntas conceptuales o explícito.
        2. Búsqueda Léxica SQLite FTS5 (BM25 con Porter Stemming).
        3. Búsqueda Vectorial Densa FastEmbed (bge-small-en-v1.5).
        4. Fusión Reciprocal Rank Fusion (RRF k=60).
        5. Decaimiento Temporal de Ebbinghaus y refuerzo por frecuencia de acceso.
        6. Cross-Encoder Reranking calibrado en escala RRF (FlashRank ONNX TinyBERT).
        7. Expansión de Grafo de Conocimiento (1-Hop Obsidian Wikilinks y Backlinks).
        """
        conn = self._get_connection()
        cur = conn.cursor()
        cur.execute("SELECT id, file_path, title, content, mtime, access_count, embedding FROM vault_chunks")
        all_chunks = cur.fetchall()
        fts_rankings = self._fetch_fts_rankings(cur, query)
        conn.close()

        if not all_chunks:
            return []

        active_hyde = self._should_auto_hyde(query) if use_hyde is None else use_hyde
        query_vec = self._embed_text(query)
        hyde_vec = None
        if active_hyde and (hypo_text := hypothetical_doc or self.generate_hypothetical_doc(query)):
            hyde_vec = self._embed_text(hypo_text)

        vector_candidates = self._collect_vector_candidates(all_chunks, query_vec, hyde_vec, permission_level)
        vector_rankings: Dict[str, int] = {item[0]: idx for idx, item in enumerate(vector_candidates, start=1)}
        scored_results = self._score_search_candidates(vector_candidates, vector_rankings, fts_rankings, query)

        if rerank and self.reranker and scored_results:
            scored_results = self._apply_cross_encoder_rerank(query, scored_results, top_k)

        top_results = scored_results[:top_k]
        for item in top_results:
            item.pop("_boosts", None)
            self.record_access(item["id"])  # alimenta reinforcement_boost en futuras búsquedas
            if expand_graph and (links_info := self.get_linked_context(item["title"])):
                item["graph_connections"] = "\n".join(links_info)

        return top_results

    def record_access(self, chunk_id: str):
        """Refuerza un recuerdo incrementando su contador de acceso y actualizando su timestamp."""
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute(
                """
                UPDATE vault_chunks
                SET access_count = access_count + 1, last_accessed_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """,
                (chunk_id,),
            )
            conn.commit()
            conn.close()
        except Exception as e:
            logger.debug(f"Error registrando acceso a chunk {chunk_id}: {e}")

    # --- FactStore: Hechos y Entidades Estructuradas con Validez Temporal ---
    def save_fact(
        self,
        subject: str,
        predicate: str,
        object_val: str,
        source: str = "chat",
        confidence: float = 1.0,
        replace_outdated: bool = True,
        valid_until: str = "",
        entity_type: str = "general",
    ) -> bool:
        """Registra o actualiza un hecho temporal delegando en store_fact_with_supersession (sin duplicados)."""
        if not (subject and subject.strip() and predicate and predicate.strip() and object_val and object_val.strip()):
            return False
        try:
            row_id = self.store_fact_with_supersession(
                entity=subject,
                entity_type=entity_type,
                relation=predicate,
                value=object_val,
                source_episode=source,
                confidence=confidence,
                valid_until=valid_until,
                replace_outdated=replace_outdated,
            )
            return row_id is not None
        except Exception as e:
            logger.error(f"Error guardando hecho en FactStore: {e}")
            return False

    def get_facts_for_subject(
        self, subject: str, only_current: bool = True, as_of: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            query = (
                "SELECT subject, predicate, object_val, confidence, access_count, "
                "is_current, valid_from, valid_until, COALESCE(NULLIF(status, ''), 'active'), entity_type "
                "FROM agent_facts WHERE subject LIKE ?"
            )
            params: List[Any] = [f"%{subject.strip()}%"]
            if as_of and str(as_of).strip():
                as_of_sql, as_of_params = _build_as_of_fact_sql(str(as_of))
                query += f" AND {as_of_sql}"
                params.extend(as_of_params)
            elif only_current:
                query += f" AND {_CURRENT_FACT_SQL}"
            query += " ORDER BY valid_from DESC, id DESC"
            cur.execute(query, tuple(params))
            rows = cur.fetchall()
            return [
                {
                    "subject": r[0],
                    "predicate": r[1],
                    "object": r[2],
                    "confidence": r[3],
                    "access_count": r[4],
                    "is_current": r[5],
                    "valid_from": r[6],
                    "valid_until": r[7],
                    "status": r[8],
                    "entity_type": r[9] or "general",
                }
                for r in rows
            ]
        finally:
            conn.close()

    # --- Procedural Memory (Playbooks) ---
    def save_playbook(
        self, name: str, trigger_pattern: str, steps: Any, code_snippet: Optional[str] = None, category: str = "general"
    ) -> str:
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            playbook_id = f"pb_{re.sub(r'[^a-zA-Z0-9_]', '_', name.lower())[:32]}_{int(time.time())}"
            steps_str = json.dumps(steps, ensure_ascii=False) if isinstance(steps, list | dict) else str(steps)
            code_clean = str(code_snippet or "")

            cur.execute(
                """
                INSERT OR REPLACE INTO agent_playbooks (playbook_id, name, category, trigger_pattern, steps_json, code_snippet, last_executed_at)
                VALUES (?, ?, ?, ?, ?, ?, '')
            """,
                (playbook_id, name.strip(), category.strip(), trigger_pattern.strip(), steps_str, code_clean),
            )

            cur.execute("DELETE FROM agent_playbooks_fts WHERE playbook_id = ?", (playbook_id,))
            cur.execute(
                """
                INSERT INTO agent_playbooks_fts (playbook_id, name, category, trigger_pattern, steps_json, code_snippet)
                VALUES (?, ?, ?, ?, ?, ?)
            """,
                (playbook_id, name.strip(), category.strip(), trigger_pattern.strip(), steps_str, code_clean),
            )

            conn.commit()
            conn.close()
            return playbook_id
        except Exception as e:
            logger.error(f"Error guardando Playbook en memory_engine: {e}")
            return ""

    def lookup_playbook(self, query_or_task: str, limit: int = 3) -> List[Dict[str, Any]]:
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            q_clean = query_or_task.strip()
            tokens = [t for t in re.split(r"\W+", q_clean) if len(t) > 2]
            fts_query = " OR ".join(tokens) if tokens else q_clean

            results = []
            if fts_query:
                with contextlib.suppress(sqlite3.OperationalError):
                    cur.execute(
                        """
                        SELECT p.playbook_id, p.name, p.category, p.trigger_pattern, p.steps_json, p.code_snippet, p.success_count
                        FROM agent_playbooks_fts f
                        JOIN agent_playbooks p ON f.playbook_id = p.playbook_id
                        WHERE agent_playbooks_fts MATCH ?
                        LIMIT ?
                    """,
                        (fts_query, limit),
                    )
                    results = cur.fetchall()

            if not results:
                cur.execute(
                    """
                    SELECT playbook_id, name, category, trigger_pattern, steps_json, code_snippet, success_count
                    FROM agent_playbooks
                    WHERE name LIKE ? OR trigger_pattern LIKE ?
                    ORDER BY success_count DESC
                    LIMIT ?
                """,
                    (f"%{q_clean}%", f"%{q_clean}%", limit),
                )
                results = cur.fetchall()

            conn.close()
            return [
                {
                    "playbook_id": r[0],
                    "name": r[1],
                    "category": r[2],
                    "trigger_pattern": r[3],
                    "steps": r[4],
                    "code_snippet": r[5],
                    "success_count": r[6],
                }
                for r in results
            ]
        except Exception as e:
            logger.error(f"Error buscando Playbooks en memory_engine: {e}")
            return []

    # --- Reflection Buffer & Error Prevention ---
    def record_failure_lesson(
        self,
        context_intent: str,
        failed_action: str,
        error_signature: str,
        root_cause: str,
        corrective_fix: str,
        category: str = "general",
    ) -> str:
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            ref_id = f"ref_{int(time.time() * 1000)}"

            cur.execute(
                """
                INSERT OR REPLACE INTO agent_reflections (reflection_id, category, context_intent, failed_action, error_signature, root_cause, corrective_fix)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    ref_id,
                    category.strip(),
                    context_intent.strip(),
                    failed_action.strip(),
                    error_signature.strip(),
                    root_cause.strip(),
                    corrective_fix.strip(),
                ),
            )

            cur.execute("DELETE FROM agent_reflections_fts WHERE reflection_id = ?", (ref_id,))
            cur.execute(
                """
                INSERT INTO agent_reflections_fts (reflection_id, category, context_intent, failed_action, error_signature, root_cause, corrective_fix)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    ref_id,
                    category.strip(),
                    context_intent.strip(),
                    failed_action.strip(),
                    error_signature.strip(),
                    root_cause.strip(),
                    corrective_fix.strip(),
                ),
            )

            conn.commit()
            conn.close()

            # Mirror hacia Antigravity IDE failure_memory.db si existe
            ide_db_path = Path(r"C:\Users\nacho\.gemini\config\failure_memory.db")
            if ide_db_path.exists():
                with contextlib.suppress(Exception):
                    ide_conn = sqlite3.connect(str(ide_db_path), timeout=30.0)
                    ide_cur = ide_conn.cursor()
                    ide_cur.execute(
                        """
                        INSERT OR REPLACE INTO failure_memory (
                            id, workspace, tool_name, command_or_code, error_output, error_signature, root_cause, corrective_action, prevention_rule, status
                        ) VALUES (?, ?, 'orion_agent', ?, ?, ?, ?, ?, ?, 'RESOLVED')
                    """,
                        (
                            ref_id,
                            category.strip(),
                            failed_action.strip(),
                            failed_action.strip()[:200],
                            error_signature.strip(),
                            root_cause.strip(),
                            corrective_fix.strip(),
                            context_intent.strip(),
                        ),
                    )
                    ide_cur.execute("DELETE FROM failure_memory_fts WHERE id = ?", (ref_id,))
                    ide_cur.execute(
                        """
                        INSERT INTO failure_memory_fts (
                            id, command_or_code, error_output, error_signature, root_cause, corrective_action, prevention_rule
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                        (
                            ref_id,
                            failed_action.strip(),
                            failed_action.strip()[:200],
                            error_signature.strip(),
                            root_cause.strip(),
                            corrective_fix.strip(),
                            context_intent.strip(),
                        ),
                    )
                    ide_conn.commit()
                    ide_conn.close()

            return ref_id
        except Exception as e:
            logger.error(f"Error registrando lección en memory_engine: {e}")
            return ""

    def query_failure_prevention(self, intended_action: str, limit: int = 3) -> List[Dict[str, Any]]:
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            q_clean = intended_action.strip()
            tokens = [t for t in re.split(r"\W+", q_clean) if len(t) > 2]
            fts_query = " OR ".join(tokens) if tokens else q_clean

            results = []
            if fts_query:
                with contextlib.suppress(sqlite3.OperationalError):
                    cur.execute(
                        """
                        SELECT r.reflection_id, r.category, r.context_intent, r.failed_action, r.error_signature, r.root_cause, r.corrective_fix
                        FROM agent_reflections_fts f
                        JOIN agent_reflections r ON f.reflection_id = r.reflection_id
                        WHERE agent_reflections_fts MATCH ?
                        LIMIT ?
                    """,
                        (fts_query, limit),
                    )
                    results = cur.fetchall()

            if not results:
                cur.execute(
                    """
                    SELECT reflection_id, category, context_intent, failed_action, error_signature, root_cause, corrective_fix
                    FROM agent_reflections
                    WHERE failed_action LIKE ? OR context_intent LIKE ? OR error_signature LIKE ?
                    LIMIT ?
                """,
                    (f"%{q_clean}%", f"%{q_clean}%", f"%{q_clean}%", limit),
                )
                results = cur.fetchall()

            conn.close()
            return [
                {
                    "reflection_id": r[0],
                    "category": r[1],
                    "context_intent": r[2],
                    "failed_action": r[3],
                    "error_signature": r[4],
                    "root_cause": r[5],
                    "corrective_fix": r[6],
                }
                for r in results
            ]
        except Exception as e:
            logger.error(f"Error consultando prevención de fallos en memory_engine: {e}")
            return []

    # =========================================================================
    # 🧠 SOTA ENGRAM PROTOCOL: OBSERVACIONES CURADAS, TOPIC KEYS & PROGRESSIVE DISCLOSURE
    # =========================================================================

    def save_observation(
        self,
        title: str,
        content: str,
        type: str = "discovery",
        topic_key: Optional[str] = None,
        scope: str = "project",
        project: str = "orionXn",
        session_id: str = "",
    ) -> Dict[str, Any]:
        """
        Guarda una observación curada siguiendo la filosofía Engram:
        - Si topic_key existe: realiza un UPSERT atómico incrementando revision_count y
          archivando la versión previa en agent_observations_history (fuente única de verdad).
        - Si no hay topic_key: realiza deduplicación por hash rolling window para evitar duplicados.
        """
        if not title.strip() or not content.strip():
            return {"status": "error", "error": "El título y el contenido no pueden estar vacíos."}

        norm_title = title.strip()
        norm_content = content.strip()
        clean_key = topic_key.strip().lower() if topic_key else None

        # Hash normalizado para deduplicación exacta
        hash_seed = f"{project}:{scope}:{type}:{norm_title.lower()}:{norm_content}"
        norm_hash = hashlib.sha256(hash_seed.encode("utf-8", errors="replace")).hexdigest()[:16]

        try:
            conn = self._get_connection()
            cur = conn.cursor()

            # Caso 1: Topic Key presente -> UPSERT con auditoría de revisiones
            if clean_key:
                cur.execute(
                    """
                    SELECT id, revision_count, title, content
                    FROM agent_observations
                    WHERE project = ? AND scope = ? AND topic_key = ? AND deleted_at IS NULL
                """,
                    (project, scope, clean_key),
                )
                if existing := cur.fetchone():
                    obs_id, rev_count, old_title, old_content = existing
                    # Archivar versión previa en histórico
                    cur.execute(
                        """
                        INSERT INTO agent_observations_history (observation_id, revision_number, title, content, topic_key)
                        VALUES (?, ?, ?, ?, ?)
                    """,
                        (obs_id, rev_count, old_title, old_content, clean_key),
                    )

                    new_rev = rev_count + 1
                    cur.execute(
                        """
                        UPDATE agent_observations
                        SET title = ?, content = ?, type = ?, revision_count = ?,
                            updated_at = CURRENT_TIMESTAMP, session_id = ?, normalized_hash = ?
                        WHERE id = ?
                    """,
                        (norm_title, norm_content, type, new_rev, session_id, norm_hash, obs_id),
                    )
                    conn.commit()
                    conn.close()
                    return {
                        "status": "success",
                        "id": obs_id,
                        "action": "updated",
                        "topic_key": clean_key,
                        "revision_count": new_rev,
                        "scope": scope,
                    }
                else:
                    cur.execute(
                        """
                        INSERT INTO agent_observations (
                            topic_key, scope, project, type, title, content,
                            normalized_hash, revision_count, duplicate_count, session_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, ?)
                    """,
                        (clean_key, scope, project, type, norm_title, norm_content, norm_hash, session_id),
                    )
                    obs_id = cur.lastrowid
                    conn.commit()
                    conn.close()
                    return {
                        "status": "success",
                        "id": obs_id,
                        "action": "created",
                        "topic_key": clean_key,
                        "revision_count": 1,
                        "scope": scope,
                    }

            # Caso 2: Sin Topic Key -> Deduplicación por hash
            cur.execute(
                """
                SELECT id, duplicate_count FROM agent_observations
                WHERE project = ? AND scope = ? AND normalized_hash = ? AND deleted_at IS NULL
            """,
                (project, scope, norm_hash),
            )
            if existing_dup := cur.fetchone():
                obs_id, dup_count = existing_dup
                new_dup_count = dup_count + 1
                cur.execute(
                    """
                    UPDATE agent_observations
                    SET duplicate_count = ?, last_seen_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """,
                    (new_dup_count, obs_id),
                )
                conn.commit()
                conn.close()
                return {
                    "status": "success",
                    "id": obs_id,
                    "action": "deduplicated",
                    "duplicate_count": new_dup_count,
                    "scope": scope,
                }

            cur.execute(
                """
                INSERT INTO agent_observations (
                    topic_key, scope, project, type, title, content,
                    normalized_hash, revision_count, duplicate_count, session_id
                ) VALUES (NULL, ?, ?, ?, ?, ?, ?, 1, 0, ?)
            """,
                (scope, project, type, norm_title, norm_content, norm_hash, session_id),
            )
            obs_id = cur.lastrowid
            conn.commit()
            conn.close()
            return {"status": "success", "id": obs_id, "action": "created", "duplicate_count": 0, "scope": scope}
        except Exception as e:
            logger.error(f"Error guardando observación en memory_engine: {e}")
            return {"status": "error", "error": str(e)}

    def search_observations(
        self,
        query: str,
        limit: int = 10,
        scope: Optional[str] = None,
        project: Optional[str] = None,
        compact: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Progressive Disclosure - Capa 1: Búsqueda indexada FTS5 con previews compactos (~80-100 tokens).
        Si compact=False devuelve la memoria completa (Capa 3).
        """
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            clean_q = query.strip()
            tokens = [t for t in re.split(r"\W+", clean_q) if len(t) > 1]
            fts_query = " OR ".join(tokens) if tokens else clean_q

            results = []
            if fts_query:
                with contextlib.suppress(sqlite3.OperationalError):
                    cur.execute(
                        """
                        SELECT o.id, o.topic_key, o.title, o.content, o.type, o.scope, o.project, o.revision_count, o.updated_at
                        FROM agent_observations_fts f
                        JOIN agent_observations o ON f.id = o.id
                        WHERE agent_observations_fts MATCH ? AND o.deleted_at IS NULL
                        ORDER BY o.updated_at DESC
                        LIMIT ?
                    """,
                        (fts_query, limit),
                    )
                    results = cur.fetchall()

            if not results:
                like_pat = f"%{clean_q}%"
                cur.execute(
                    """
                    SELECT id, topic_key, title, content, type, scope, project, revision_count, updated_at
                    FROM agent_observations
                    WHERE (title LIKE ? OR content LIKE ? OR topic_key LIKE ?) AND deleted_at IS NULL
                    ORDER BY updated_at DESC
                    LIMIT ?
                """,
                    (like_pat, like_pat, like_pat, limit),
                )
                results = cur.fetchall()

            conn.close()
            formatted = []
            for r in results:
                obs_id, t_key, title, content, obs_type, obs_scope, obs_proj, rev_count, updated_at = r
                if scope and obs_scope != scope:
                    continue
                if project and obs_proj != project:
                    continue

                item = {
                    "id": obs_id,
                    "topic_key": t_key,
                    "title": title,
                    "type": obs_type,
                    "scope": obs_scope,
                    "project": obs_proj,
                    "revision_count": rev_count,
                    "updated_at": updated_at,
                }
                if compact:
                    snippet = content[:140].strip() + ("..." if len(content) > 140 else "")
                    item["snippet"] = snippet
                else:
                    item["content"] = content

                formatted.append(item)
            return formatted
        except Exception as e:
            logger.error(f"Error buscando observaciones en memory_engine: {e}")
            return []

    def get_observation(self, obs_id: int) -> Optional[Dict[str, Any]]:
        """Progressive Disclosure - Capa 3: Contenido completo e historial de revisiones por ID."""
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id, topic_key, scope, project, type, title, content,
                       revision_count, duplicate_count, session_id, created_at, updated_at
                FROM agent_observations
                WHERE id = ? AND deleted_at IS NULL
            """,
                (obs_id,),
            )
            row = cur.fetchone()
            if not row:
                conn.close()
                return None

            cur.execute(
                """
                SELECT revision_number, title, content, modified_at
                FROM agent_observations_history
                WHERE observation_id = ?
                ORDER BY revision_number DESC
            """,
                (obs_id,),
            )
            history = [{"revision": h[0], "title": h[1], "content": h[2], "modified_at": h[3]} for h in cur.fetchall()]
            conn.close()

            return {
                "id": row[0],
                "topic_key": row[1],
                "scope": row[2],
                "project": row[3],
                "type": row[4],
                "title": row[5],
                "content": row[6],
                "revision_count": row[7],
                "duplicate_count": row[8],
                "session_id": row[9],
                "created_at": row[10],
                "updated_at": row[11],
                "history": history,
            }
        except Exception as e:
            logger.error(f"Error obteniendo observación {obs_id}: {e}")
            return None

    def get_observation_timeline(self, obs_id: int, window: int = 3) -> Dict[str, Any]:
        """Progressive Disclosure - Capa 2: Contexto temporal/vecino alrededor de una observación."""
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute("SELECT id, session_id, created_at FROM agent_observations WHERE id = ?", (obs_id,))
            target = cur.fetchone()
            if not target:
                conn.close()
                return {"target_id": obs_id, "found": False}

            target_id, session_id, created_at = target

            # Observaciones anteriores
            cur.execute(
                """
                SELECT id, topic_key, title, type, created_at
                FROM agent_observations
                WHERE id < ? AND deleted_at IS NULL
                ORDER BY id DESC LIMIT ?
            """,
                (target_id, window),
            )
            before = [
                {"id": r[0], "topic_key": r[1], "title": r[2], "type": r[3], "created_at": r[4]} for r in cur.fetchall()
            ][::-1]

            # Observaciones posteriores
            cur.execute(
                """
                SELECT id, topic_key, title, type, created_at
                FROM agent_observations
                WHERE id > ? AND deleted_at IS NULL
                ORDER BY id ASC LIMIT ?
            """,
                (target_id, window),
            )
            after = [
                {"id": r[0], "topic_key": r[1], "title": r[2], "type": r[3], "created_at": r[4]} for r in cur.fetchall()
            ]

            conn.close()
            return {
                "target_id": target_id,
                "session_id": session_id,
                "created_at": created_at,
                "before": before,
                "after": after,
            }
        except Exception as e:
            logger.error(f"Error obteniendo timeline para observación {obs_id}: {e}")
            return {"error": str(e)}

    # =========================================================================
    # ⚖️ ARBITRAJE DE CONFLICTOS Y RELACIONES SEMÁNTICAS (conflicts_with, supersedes)
    # =========================================================================

    def record_relation(
        self,
        source_id: int,
        target_id: int,
        relation: str,
        reason: str = "",
        confidence: float = 1.0,
        session_id: str = "",
        sync_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Registra una relación semántica entre observaciones o reglas:
        - conflicts_with: Reglas incompatibles que requieren arbitraje.
        - supersedes: La nueva regla invalida formalmente la anterior.
        - compatible: Coexisten sin conflicto.
        - scoped: Válidas simultáneamente pero acotadas a diferentes entornos (Local vs OCI vs Termux).
        - not_conflict: Par evaluado y verificado como libre de contradicción.
        """
        valid_relations = ("conflicts_with", "supersedes", "compatible", "scoped", "not_conflict")
        if relation not in valid_relations:
            return {"status": "error", "error": f"Relación no válida: '{relation}'. Válidas: {valid_relations}"}

        s_id = sync_id or f"rel_{source_id}_{target_id}_{int(time.time())}"
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO agent_relations (
                    sync_id, source_id, target_id, relation, judgment_status, reason, confidence, session_id
                ) VALUES (?, ?, ?, ?, 'judged', ?, ?, ?)
                ON CONFLICT(sync_id) DO UPDATE SET
                    relation = excluded.relation,
                    judgment_status = 'judged',
                    reason = excluded.reason,
                    confidence = excluded.confidence,
                    updated_at = CURRENT_TIMESTAMP
            """,
                (s_id, source_id, target_id, relation, reason, confidence, session_id),
            )
            conn.commit()
            conn.close()
            return {"status": "success", "sync_id": s_id, "relation": relation, "judgment_status": "judged"}
        except Exception as e:
            logger.error(f"Error registrando relación de conflicto: {e}")
            return {"status": "error", "error": str(e)}

    def get_relations(self, obs_id: Optional[int] = None, relation_type: Optional[str] = None) -> List[Dict[str, Any]]:
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            query = "SELECT id, sync_id, source_id, target_id, relation, judgment_status, reason, confidence, created_at FROM agent_relations WHERE 1=1"
            params: List[Any] = []
            if obs_id:
                query += " AND (source_id = ? OR target_id = ?)"
                params.extend([obs_id, obs_id])
            if relation_type:
                query += " AND relation = ?"
                params.append(relation_type)

            query += " ORDER BY created_at DESC LIMIT 50"
            cur.execute(query, params)
            rows = cur.fetchall()
            conn.close()

            return [
                {
                    "id": r[0],
                    "sync_id": r[1],
                    "source_id": r[2],
                    "target_id": r[3],
                    "relation": r[4],
                    "status": r[5],
                    "reason": r[6],
                    "confidence": r[7],
                    "created_at": r[8],
                }
                for r in rows
            ]
        except Exception as e:
            logger.error(f"Error listando relaciones: {e}")
            return []

    # =========================================================================
    # 🔄 SUPERVIVENCIA A COMPACTACIÓN Y HANDOFFS DE SESIÓN
    # =========================================================================

    def save_session_handoff(
        self,
        session_id: str,
        goal: str,
        discoveries: str = "",
        accomplished: Optional[List[str]] = None,
        next_steps: Optional[List[str]] = None,
        files_touched: Optional[List[str]] = None,
        project: str = "orionXn",
        node_id: str = "local",
    ) -> Dict[str, Any]:
        """
        Persiste un resumen de sesión estructurado (handoff) para sobrevivir a la
        compactación del context window y permitir recuperación inmediata en la siguiente sesión.
        """
        acc_json = json.dumps(accomplished or [], ensure_ascii=False)
        next_json = json.dumps(next_steps or [], ensure_ascii=False)
        files_json = json.dumps(files_touched or [], ensure_ascii=False)

        try:
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO agent_sessions (
                    session_id, project, node_id, goal, discoveries, accomplished_json,
                    next_steps_json, files_touched_json, status, ended_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'completed', CURRENT_TIMESTAMP)
                ON CONFLICT(session_id) DO UPDATE SET
                    goal = excluded.goal,
                    discoveries = excluded.discoveries,
                    accomplished_json = excluded.accomplished_json,
                    next_steps_json = excluded.next_steps_json,
                    files_touched_json = excluded.files_touched_json,
                    status = 'completed',
                    ended_at = CURRENT_TIMESTAMP
            """,
                (session_id, project, node_id, goal, discoveries, acc_json, next_json, files_json),
            )
            conn.commit()
            conn.close()
            return {"status": "success", "session_id": session_id, "status_label": "completed"}
        except Exception as e:
            logger.error(f"Error guardando handoff de sesión {session_id}: {e}")
            return {"status": "error", "error": str(e)}

    def get_recent_session_handoffs(self, project: str = "orionXn", limit: int = 3) -> List[Dict[str, Any]]:
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute(
                """
                SELECT session_id, project, node_id, goal, discoveries, accomplished_json,
                       next_steps_json, files_touched_json, status, started_at, ended_at
                FROM agent_sessions
                WHERE project = ?
                ORDER BY started_at DESC LIMIT ?
            """,
                (project, limit),
            )
            rows = cur.fetchall()
            conn.close()

            return [
                {
                    "session_id": r[0],
                    "project": r[1],
                    "node_id": r[2],
                    "goal": r[3],
                    "discoveries": r[4],
                    "accomplished": json.loads(r[5]),
                    "next_steps": json.loads(r[6]),
                    "files_touched": json.loads(r[7]),
                    "status": r[8],
                    "started_at": r[9],
                    "ended_at": r[10],
                }
                for r in rows
            ]
        except Exception as e:
            logger.error(f"Error recuperando handoffs de sesión: {e}")
            return []

    # =========================================================================
    # 🔁 GESTIÓN DE MUTACIONES DIFERIDAS (SYNC RESILIENCE)
    # =========================================================================

    def queue_deferred_mutation(
        self, sync_id: str, entity: str, payload_dict: Dict[str, Any], error_msg: str = ""
    ) -> bool:
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            payload_str = json.dumps(payload_dict, ensure_ascii=False)
            cur.execute(
                """
                INSERT INTO sync_apply_deferred (sync_id, entity, payload, apply_status, last_error)
                VALUES (?, ?, ?, 'deferred', ?)
                ON CONFLICT(sync_id) DO UPDATE SET
                    retry_count = sync_apply_deferred.retry_count + 1,
                    last_error = excluded.last_error,
                    last_attempted_at = CURRENT_TIMESTAMP
            """,
                (sync_id, entity, payload_str, error_msg),
            )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            logger.error(f"Error encolando mutación diferida: {e}")
            return False

    def replay_deferred_mutations(self, max_retries: int = 5) -> Dict[str, int]:
        counts = {"retried": 0, "succeeded": 0, "failed": 0, "dead": 0}
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute("""
                SELECT sync_id, entity, payload, retry_count
                FROM sync_apply_deferred
                WHERE apply_status = 'deferred'
            """)
            pending = cur.fetchall()

            for sync_id, entity, payload_str, retries in pending:
                counts["retried"] += 1
                try:
                    payload = json.loads(payload_str)
                    applied = False
                    if entity == "relation":
                        res = self.record_relation(
                            source_id=payload.get("source_id"),
                            target_id=payload.get("target_id"),
                            relation=payload.get("relation"),
                            reason=payload.get("reason", ""),
                            confidence=payload.get("confidence", 1.0),
                            sync_id=sync_id,
                        )
                        applied = res.get("status") == "success"

                    if applied:
                        cur.execute(
                            "UPDATE sync_apply_deferred SET apply_status = 'applied', last_attempted_at = CURRENT_TIMESTAMP WHERE sync_id = ?",
                            (sync_id,),
                        )
                        counts["succeeded"] += 1
                    else:
                        new_retries = retries + 1
                        status = "dead" if new_retries >= max_retries else "deferred"
                        cur.execute(
                            """
                            UPDATE sync_apply_deferred
                            SET retry_count = ?, apply_status = ?, last_attempted_at = CURRENT_TIMESTAMP
                            WHERE sync_id = ?
                        """,
                            (new_retries, status, sync_id),
                        )
                        if status == "dead":
                            counts["dead"] += 1
                        else:
                            counts["failed"] += 1
                except Exception as ex:
                    new_retries = retries + 1
                    status = "dead" if new_retries >= max_retries else "deferred"
                    cur.execute(
                        """
                        UPDATE sync_apply_deferred
                        SET retry_count = ?, apply_status = ?, last_error = ?, last_attempted_at = CURRENT_TIMESTAMP
                        WHERE sync_id = ?
                    """,
                        (new_retries, status, str(ex), sync_id),
                    )
                    if status == "dead":
                        counts["dead"] += 1
                    else:
                        counts["failed"] += 1

            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f"Error procesando replay_deferred_mutations: {e}")
        return counts

    # =========================================================================
    # 🧠 ARQUITECTURA DE MEMORIA EN 5 CAPAS (The 5-Layer Playbook)
    # =========================================================================

    # -------------------------------------------------------------------------
    # CAPA 1: Working Memory Overflow Handler
    # -------------------------------------------------------------------------
    def _extract_tech_facts_from_content(self, content: str, task_id: str) -> List[Dict[str, Any]]:
        facts: List[Dict[str, Any]] = []
        c_lower = content.lower()
        if ("wal" in c_lower or "journal_mode=wal" in c_lower) and (
            fact_id := self.store_fact_with_supersession(
                entity="sqlite",
                entity_type="architecture",
                relation="journal_mode",
                value="WAL",
                source_episode=task_id,
            )
        ):
            facts.append({"entity": "sqlite", "relation": "journal_mode", "value": "WAL", "fact_id": fact_id})

        if (
            "timeout" in c_lower
            and (m := re.search(r"timeout\s*=?\s*(\d+(?:\.\d+)?)", content, flags=re.IGNORECASE))
            and (
                fact_id := self.store_fact_with_supersession(
                    entity="sqlite",
                    entity_type="architecture",
                    relation="timeout",
                    value=m[1],
                    source_episode=task_id,
                )
            )
        ):
            facts.append({"entity": "sqlite", "relation": "timeout", "value": m[1], "fact_id": fact_id})

        if (
            "python" in c_lower
            and (m := re.search(r"python\s+(\d+\.\d+)", content, flags=re.IGNORECASE))
            and (
                fact_id := self.store_fact_with_supersession(
                    entity="python_runtime",
                    entity_type="system",
                    relation="version",
                    value=m[1],
                    source_episode=task_id,
                )
            )
        ):
            facts.append({"entity": "python_runtime", "relation": "version", "value": m[1], "fact_id": fact_id})
        return facts

    def _store_fallback_decisions(self, decisions: List[Dict[str, Any]], task_id: str) -> List[Dict[str, Any]]:
        facts: List[Dict[str, Any]] = []
        for idx, dec in enumerate(decisions[:5]):
            if fact_id := self.store_fact_with_supersession(
                entity=f"task_context_{task_id or 'session'}",
                entity_type=dec["category"],
                relation=f"decision_{idx + 1}",
                value=dec["content"][:120],
                source_episode=task_id,
            ):
                facts.append(
                    {
                        "entity": f"task_context_{task_id or 'session'}",
                        "relation": f"decision_{idx + 1}",
                        "value": dec["content"][:120],
                        "fact_id": fact_id,
                    }
                )
        return facts

    def _store_fallback_objective(self, messages: List[Dict[str, Any]], task_id: str) -> List[Dict[str, Any]]:
        raw_last_user = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
        last_user = re.sub(r"</?user_turn[^>]*>", "", str(raw_last_user))
        last_user = re.sub(r"\[📌 MENCIONES / IDENTIDADES DETECTADAS[^\]]*\](?:\s*- [^\n]+)*", "", last_user).strip()
        if not last_user:
            return []
        if fact_id := self.store_fact_with_supersession(
            entity="user_objective",
            entity_type="context",
            relation="last_request",
            value=last_user[:140],
            source_episode=task_id,
        ):
            return [
                {
                    "entity": "user_objective",
                    "relation": "last_request",
                    "value": last_user[:140],
                    "fact_id": fact_id,
                }
            ]
        return []

    def extract_overflow_memory(self, messages: List[Dict[str, Any]], task_id: str = "") -> Dict[str, Any]:
        """
        Capa 1: Working Memory Overflow Handler (>85% context budget).
        Analiza los mensajes antes de la compactación/truncamiento y destila
        decisiones arquitectónicas, preferencias y configuraciones clave para que
        no se pierdan entre turnos.
        """
        extracted_facts: List[Dict[str, Any]] = []
        extracted_decisions: List[Dict[str, Any]] = []

        patterns = [
            (r"(?:he decidido|decisión|decidí)\s+([^.\n]+)", "decision"),
            (r"(?:configurar|configuración)\s+([^.\n]+)", "configuration"),
            (r"(?:usar|migrar a|mantener|mantengamos)\s+([^.\n]+)", "requirement"),
            (r"(?:preferencia|prefiero)\s+([^.\n]+)", "preference"),
        ]

        for msg in messages:
            raw_content = msg.get("content", "")
            role = msg.get("role", "")
            if not isinstance(raw_content, str) or not raw_content.strip():
                continue
            content = re.sub(r"</?user_turn[^>]*>", "", raw_content)
            content = re.sub(r"\[📌 MENCIONES / IDENTIDADES DETECTADAS[^\]]*\](?:\s*- [^\n]+)*", "", content).strip()
            if not content:
                continue

            for pattern, category in patterns:
                for match in re.findall(pattern, content, flags=re.IGNORECASE):
                    val = match.strip()
                    if len(val) > 4:
                        extracted_decisions.append({"category": category, "role": role, "content": val})

            extracted_facts.extend(self._extract_tech_facts_from_content(content, task_id))

        if extracted_decisions and not extracted_facts:
            extracted_facts.extend(self._store_fallback_decisions(extracted_decisions, task_id))

        if not extracted_facts and messages:
            extracted_facts.extend(self._store_fallback_objective(messages, task_id))

        return {
            "success": True,
            "task_id": task_id,
            "facts_extracted": extracted_facts,
            "decisions": extracted_decisions,
            "count": len(extracted_facts),
        }

    # -------------------------------------------------------------------------
    # CAPA 2: Episodic Memory (Registro y Pre-task Retrieval)
    # -------------------------------------------------------------------------
    def record_episode(
        self,
        task_id: str,
        task_description: str,
        approach: str = "",
        outcome: str = "success",
        errors_encountered: Optional[List[str]] = None,
        resolution: str = "",
        key_decisions: Optional[List[str]] = None,
        task_type: str = "general",
        user_feedback: str = "",
        tokens_used: int = 0,
        duration_seconds: float = 0.0,
        is_pinned: int = 0,
    ) -> bool:
        """
        Capa 2: Episodic Memory.
        Registra un episodio de ejecución de tarea para permitir aprendizaje continuo
        y consulta previa (pre-task retrieval).
        """
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            decisions_json = json.dumps(key_decisions or [], ensure_ascii=False)
            errors_json = json.dumps(errors_encountered or [], ensure_ascii=False)
            cur.execute(
                """
                INSERT OR REPLACE INTO agent_episodes (
                    task_id, task_type, task_description, approach, outcome,
                    key_decisions_json, errors_encountered_json, resolution,
                    user_feedback, tokens_used, duration_seconds, is_pinned
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    task_id,
                    task_type,
                    task_description,
                    approach,
                    outcome,
                    decisions_json,
                    errors_json,
                    resolution,
                    user_feedback,
                    tokens_used,
                    duration_seconds,
                    is_pinned,
                ),
            )
            conn.commit()
            logger.info(f"💾 [Episodic Memory] Episodio registrado: {task_id} [{outcome}]")
            return True
        except Exception as e:
            logger.error(f"Error registrando episodio {task_id}: {e}")
            return False
        finally:
            conn.close()

    def retrieve_similar_episodes(self, query: str, top_k: int = 3) -> List[Dict[str, Any]]:
        """
        Capa 2: Pre-task Similarity Retrieval para Episodic Memory usando FTS5 BM25.
        Recupera los episodios pasados más relevantes antes de ejecutar una tarea.
        """
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            q_clean = query.strip()
            tokens = [t for t in re.split(r"\W+", q_clean) if len(t) > 2]
            fts_query = " OR ".join(tokens) if tokens else q_clean

            results = []
            if fts_query:
                try:
                    cur.execute(
                        """
                        SELECT e.task_id, e.task_type, e.task_description, e.approach,
                               e.outcome, e.resolution, e.key_decisions_json,
                               e.errors_encountered_json, e.created_at, e.is_pinned,
                               bm25(agent_episodes_fts) as rank
                        FROM agent_episodes_fts fts
                        JOIN agent_episodes e ON fts.task_id = e.task_id
                        WHERE agent_episodes_fts MATCH ?
                        ORDER BY rank
                        LIMIT ?
                    """,
                        (fts_query, top_k),
                    )
                    rows = cur.fetchall()
                    results.extend(
                        {
                            "task_id": r[0],
                            "task_type": r[1],
                            "task_description": r[2],
                            "approach": r[3],
                            "outcome": r[4],
                            "resolution": r[5],
                            "key_decisions": json.loads(r[6] or "[]"),
                            "errors_encountered": json.loads(r[7] or "[]"),
                            "created_at": r[8],
                            "is_pinned": r[9],
                            "score": round(float(r[10]), 4),
                        }
                        for r in rows
                    )
                except Exception as ex:
                    logger.debug(f"FTS5 match falló para episodios: {ex}")

            if not results and tokens:
                like_term = f"%{tokens[0]}%"
                cur.execute(
                    """
                    SELECT task_id, task_type, task_description, approach, outcome,
                           resolution, key_decisions_json, errors_encountered_json,
                           created_at, is_pinned
                    FROM agent_episodes
                    WHERE task_description LIKE ? OR approach LIKE ? OR resolution LIKE ?
                    ORDER BY created_at DESC
                    LIMIT ?
                """,
                    (like_term, like_term, like_term, top_k),
                )
                rows = cur.fetchall()
                results.extend(
                    {
                        "task_id": r[0],
                        "task_type": r[1],
                        "task_description": r[2],
                        "approach": r[3],
                        "outcome": r[4],
                        "resolution": r[5],
                        "key_decisions": json.loads(r[6] or "[]"),
                        "errors_encountered": json.loads(r[7] or "[]"),
                        "created_at": r[8],
                        "is_pinned": r[9],
                        "score": 0.0,
                    }
                    for r in rows
                )
            return results
        except Exception as e:
            logger.error(f"Error recuperando episodios similares: {e}")
            return []
        finally:
            conn.close()

    # -------------------------------------------------------------------------
    # CAPA 3: Semantic Memory (Ontología Tipada y Supersession - Snowflake Pattern)
    # -------------------------------------------------------------------------
    def store_fact_with_supersession(
        self,
        entity: str,
        entity_type: str,
        relation: str,
        value: str,
        source_episode: str = "",
        confidence: float = 1.0,
        valid_until: str = "",
        replace_outdated: bool = True,
    ) -> Optional[int]:
        """
        Capa 3: Semantic Memory con Ontología Tipada y Supersession Automática (Snowflake Pattern).
        Si existe un hecho previo activo con la misma entidad y relación pero diferente valor,
        se marca como 'superseded' y se enlaza con el nuevo ID mediante 'superseded_by'.
        """
        e_clean = (entity or "").strip()
        r_clean = (relation or "").strip()
        v_clean = (value or "").strip()
        if not e_clean or not r_clean or not v_clean:
            return None

        t_clean = (entity_type or "").strip() or "general"
        vu_clean = _normalize_temporal_ts(valid_until)

        conn = self._get_connection()
        try:
            cur = conn.cursor()

            # 0. Verificar si el hecho exacto (subject, predicate, object_val) ya existe
            cur.execute(
                """
                SELECT id, status, is_current FROM agent_facts
                WHERE subject = ? AND predicate = ? AND object_val = ?
                ORDER BY id DESC
                LIMIT 1
            """,
                (e_clean, r_clean, v_clean),
            )
            exact_row = cur.fetchone()

            # 1. Buscar hechos activos existentes para la misma entidad y relación
            cur.execute(
                """
                SELECT id, object_val FROM agent_facts
                WHERE subject = ? AND predicate = ? AND is_current = 1
                  AND COALESCE(NULLIF(status, ''), 'active') = 'active'
            """,
                (e_clean, r_clean),
            )
            existing_active = cur.fetchall()

            if exact_row is not None:
                new_id = int(exact_row[0])
                cur.execute(
                    """
                    UPDATE agent_facts
                    SET status = 'active',
                        is_current = 1,
                        valid_from = CASE
                            WHEN is_current = 1 AND COALESCE(NULLIF(status, ''), 'active') = 'active'
                            THEN valid_from
                            ELSE datetime('now')
                        END,
                        valid_until = ?,
                        superseded_by = NULL,
                        confidence = ?,
                        entity_type = ?,
                        source = COALESCE(NULLIF(?, ''), source),
                        access_count = COALESCE(access_count, 0) + 1,
                        last_accessed_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """,
                    (vu_clean, confidence, t_clean, source_episode, new_id),
                )
            else:
                # 2. Insertar el nuevo hecho activo
                cur.execute(
                    """
                    INSERT INTO agent_facts (
                        subject, predicate, object_val, confidence, source,
                        valid_from, valid_until, is_current, entity_type, status
                    ) VALUES (?, ?, ?, ?, ?, datetime('now'), ?, 1, ?, 'active')
                """,
                    (e_clean, r_clean, v_clean, confidence, source_episode, vu_clean, t_clean),
                )
                new_id = int(cur.lastrowid or 0)

            # 3. Superar hechos previos divergentes (o duplicados previos) si replace_outdated=True
            if replace_outdated:
                for old_id, _old_val in existing_active:
                    if int(old_id) != new_id:
                        cur.execute(
                            """
                            UPDATE agent_facts
                            SET status = 'superseded',
                                is_current = 0,
                                valid_until = datetime('now'),
                                superseded_by = ?
                            WHERE id = ?
                        """,
                            (new_id, old_id),
                        )

            conn.commit()
            if self.mem0 is not None:
                is_active_now = False
                with contextlib.suppress(Exception):
                    check_conn = self._get_connection()
                    try:
                        is_active_now = (
                            check_conn.execute(
                                """
                                SELECT 1 FROM agent_facts
                                WHERE id = ?
                                  AND is_current = 1
                                  AND COALESCE(NULLIF(status, ''), 'active') = 'active'
                                  AND (valid_until IS NULL OR trim(valid_until) = ''
                                       OR (length(trim(valid_until)) = 10 AND date(trim(valid_until)) >= date('now'))
                                       OR (length(trim(valid_until)) > 10 AND julianday(trim(valid_until)) > julianday('now')))
                                """,
                                (new_id,),
                            ).fetchone()
                            is not None
                        )
                    finally:
                        check_conn.close()
                if is_active_now:
                    with contextlib.suppress(Exception):
                        self.mem0.add_fact(e_clean, f"{r_clean}: {v_clean}")
            logger.info(
                f"🏷️ [Semantic Memory] Hecho guardado ID={new_id}: ({e_clean}) -[{r_clean}]-> ({v_clean}) [entity_type={t_clean}]"
            )
            return new_id
        except Exception as e:
            logger.error(f"Error en store_fact_with_supersession: {e}")
            return None
        finally:
            conn.close()

    def get_active_facts_for_entity(self, entity: str) -> List[Dict[str, Any]]:
        """Recupera los hechos activos y temporalmente vigentes de una entidad."""
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id, subject, entity_type, predicate, object_val,
                       COALESCE(NULLIF(status, ''), 'active'), confidence, source, created_at, valid_from, valid_until
                FROM agent_facts
                WHERE subject = ?
                  AND is_current = 1
                  AND COALESCE(NULLIF(status, ''), 'active') = 'active'
                  AND (valid_until IS NULL OR trim(valid_until) = ''
                       OR (length(trim(valid_until)) = 10 AND date(trim(valid_until)) >= date('now'))
                       OR (length(trim(valid_until)) > 10 AND julianday(trim(valid_until)) > julianday('now')))
                ORDER BY created_at DESC, id DESC
            """,
                (entity.strip(),),
            )
            rows = cur.fetchall()
            return [
                {
                    "id": r[0],
                    "entity": r[1],
                    "entity_type": r[2] or "general",
                    "relation": r[3],
                    "value": r[4],
                    "status": r[5],
                    "confidence": r[6],
                    "source": r[7],
                    "created_at": r[8],
                    "valid_from": r[9],
                    "valid_until": r[10],
                }
                for r in rows
            ]
        finally:
            conn.close()

    def detect_semantic_conflicts(self, entity: str, relation: str, new_value: str) -> List[Dict[str, Any]]:
        """Detecta contradicciones semánticas entre un nuevo valor propuesto y hechos activos existentes."""
        active = self.get_active_facts_for_entity(entity)
        return [f for f in active if f["relation"] == relation and f["value"] != new_value]

    def get_relevant_active_facts(
        self,
        user_id: int = 0,
        query: str = "",
        limit: int = 8,
        include_system: bool = True,
    ) -> List[Dict[str, Any]]:
        """Recupera hechos temporales vigentes del usuario activo y entidades técnicas relevantes al mensaje."""
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            user_subj = f"user_{user_id}" if user_id else ""
            if include_system:
                if user_subj:
                    sql_query = """
                        SELECT subject, entity_type, predicate, object_val, valid_from, valid_until
                        FROM agent_facts
                        WHERE is_current = 1
                          AND COALESCE(NULLIF(status, ''), 'active') = 'active'
                          AND (valid_until IS NULL OR trim(valid_until) = ''
                               OR (length(trim(valid_until)) = 10 AND date(trim(valid_until)) >= date('now'))
                               OR (length(trim(valid_until)) > 10 AND julianday(trim(valid_until)) > julianday('now')))
                          AND (subject = ? OR COALESCE(entity_type, 'general') IN ('system', 'project', 'service', 'node', 'tool', 'hardware', 'config'))
                        ORDER BY id DESC
                        LIMIT ?
                    """
                    params: List[Any] = [user_subj, max(limit * 3, limit)]
                else:
                    sql_query = """
                        SELECT subject, entity_type, predicate, object_val, valid_from, valid_until
                        FROM agent_facts
                        WHERE is_current = 1
                          AND COALESCE(NULLIF(status, ''), 'active') = 'active'
                          AND (valid_until IS NULL OR trim(valid_until) = ''
                               OR (length(trim(valid_until)) = 10 AND date(trim(valid_until)) >= date('now'))
                               OR (length(trim(valid_until)) > 10 AND julianday(trim(valid_until)) > julianday('now')))
                          AND COALESCE(entity_type, 'general') IN ('system', 'project', 'service', 'node', 'tool', 'hardware', 'config')
                        ORDER BY id DESC
                        LIMIT ?
                    """
                    params = [max(limit * 3, limit)]
            elif user_subj:
                sql_query = """
                    SELECT subject, entity_type, predicate, object_val, valid_from, valid_until
                    FROM agent_facts
                    WHERE is_current = 1
                      AND COALESCE(NULLIF(status, ''), 'active') = 'active'
                      AND (valid_until IS NULL OR trim(valid_until) = ''
                           OR (length(trim(valid_until)) = 10 AND date(trim(valid_until)) >= date('now'))
                           OR (length(trim(valid_until)) > 10 AND julianday(trim(valid_until)) > julianday('now')))
                      AND subject = ?
                    ORDER BY id DESC
                    LIMIT ?
                """
                params = [user_subj, max(limit * 3, limit)]
            else:
                return []

            cur.execute(sql_query, params)
            rows = cur.fetchall()
            facts = [
                {
                    "subject": r[0],
                    "entity_type": r[1] or "general",
                    "predicate": r[2],
                    "object": r[3],
                    "valid_from": r[4],
                    "valid_until": r[5],
                }
                for r in rows
            ]
            if self.mem0 is not None and user_subj and query and len(facts) < limit:
                inactive_rows = cur.execute(
                    """
                    SELECT predicate, object_val FROM agent_facts
                    WHERE subject = ?
                      AND NOT (
                          is_current = 1
                          AND COALESCE(NULLIF(status, ''), 'active') = 'active'
                          AND (valid_until IS NULL OR trim(valid_until) = ''
                               OR (length(trim(valid_until)) = 10 AND date(trim(valid_until)) >= date('now'))
                               OR (length(trim(valid_until)) > 10 AND julianday(trim(valid_until)) > julianday('now')))
                      )
                    """,
                    (user_subj,),
                ).fetchall()
                blocked_texts = {f"{r[0]}: {r[1]}".lower() for r in inactive_rows} | {
                    f"{f['predicate']}: {f['object']}".lower() for f in facts
                }
                blocked_objects = {str(r[1]).lower() for r in inactive_rows} | {str(f["object"]).lower() for f in facts}
                with contextlib.suppress(Exception):
                    for hit in self.mem0.get_relevant_memories(user_subj, query, limit=max(1, limit)):
                        hit_clean = str(hit or "").strip()
                        hit_low = hit_clean.lower()
                        if not hit_clean or hit_low in blocked_texts or hit_low in blocked_objects:
                            continue
                        facts.append(
                            {
                                "subject": user_subj,
                                "entity_type": "mem0",
                                "predicate": "memoria",
                                "object": hit_clean,
                                "valid_from": "",
                                "valid_until": "",
                            }
                        )
                        blocked_texts.add(hit_low)
                        if len(facts) >= max(limit * 2, limit):
                            break
            if query and facts:
                q_tokens = set(re.findall(r"[a-zA-Z0-9_áéíóúñ]{3,}", query.lower()))

                def _score(item: Dict[str, Any]) -> Tuple[int, int]:
                    is_own = 1 if (user_subj and item["subject"] == user_subj) else 0
                    haystack = f"{item['subject']} {item['predicate']} {item['object']}".lower()
                    overlap = sum(1 for tok in q_tokens if tok in haystack)
                    return (overlap + is_own, 1 if is_own else 0)

                facts.sort(key=_score, reverse=True)
            return facts[:limit]
        except Exception as e:
            logger.debug(f"Error recuperando hechos temporales relevantes: {e}")
            return []
        finally:
            conn.close()

    # -------------------------------------------------------------------------
    # CAPA 4: Procedural Memory (Skill Auto-Promotion & Matching)
    # -------------------------------------------------------------------------
    def check_skill_promotion(self, task_type: str, threshold: int = 3) -> Optional[Dict[str, Any]]:
        """
        Capa 4: Procedural Memory (Skill Auto-Promotion).
        Si una tarea registra >= threshold éxitos consecutivos sin fallos intermedios,
        se destila y promueve automáticamente a un Playbook operativo reutilizable.
        """
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT outcome, approach, task_description, key_decisions_json, resolution
                FROM agent_episodes
                WHERE task_type = ?
                ORDER BY created_at DESC
                LIMIT ?
            """,
                (task_type, threshold),
            )
            rows = cur.fetchall()

            if len(rows) < threshold:
                return None

            if any(r[0] != "success" for r in rows):
                return None

            skill_name = f"skill_auto_{task_type}"
            trigger = task_type.replace("_", " ")
            steps = [r[1] for r in rows if r[1]] or [r[2] for r in rows]
            code = rows[0][1] if rows else ""

            playbook_id = self.save_playbook(
                name=skill_name, trigger_pattern=trigger, steps=steps, code_snippet=code, category="auto_promoted"
            )

            logger.info(
                f"🏆 [Procedural Memory] Skill auto-promovida con éxito: {skill_name} ({threshold} éxitos consecutivos)"
            )
            return {
                "name": skill_name,
                "playbook_id": playbook_id,
                "task_type": task_type,
                "consecutive_successes": threshold,
                "trigger_pattern": trigger,
                "steps": steps,
            }
        finally:
            conn.close()

    def match_procedural_skill(self, query: str) -> Optional[Dict[str, Any]]:
        """
        Capa 4: Busca una receta o playbook procedimental antes de iniciar la ejecución de una tarea.
        """
        if playbooks := self.lookup_playbook(query, limit=1):
            return playbooks[0]

        conn = self._get_connection()
        try:
            cur = conn.cursor()
            tokens = [t for t in re.split(r"\W+", query.lower()) if len(t) > 2]
            for t in tokens:
                cur.execute(
                    """
                    SELECT playbook_id, name, category, trigger_pattern, steps_json, code_snippet
                    FROM agent_playbooks
                    WHERE name LIKE ? OR trigger_pattern LIKE ?
                    ORDER BY success_count DESC, created_at DESC
                    LIMIT 1
                """,
                    (f"%{t}%", f"%{t}%"),
                )
                if row := cur.fetchone():
                    try:
                        steps = json.loads(row[4])
                    except Exception:
                        steps = row[4]
                    return {
                        "playbook_id": row[0],
                        "name": row[1],
                        "category": row[2],
                        "trigger_pattern": row[3],
                        "steps": steps,
                        "code_snippet": row[5],
                    }
            return None
        finally:
            conn.close()

    # -------------------------------------------------------------------------
    # CAPA 5: Forgetting Engine (Poda por TTL y Eliminación de Obsoletos)
    # -------------------------------------------------------------------------
    def run_forgetting_cycle(self, ttl_days: int = 30) -> Dict[str, Any]:
        """
        Capa 5: Forgetting Engine (Mantenimiento y Poda Inteligente).
        Elimina episodios rutinarios mayores al TTL (ej. 30 días) respetando
        aquellos fijados (is_pinned=1).
        También purga hechos obsoletos superados (status='superseded') con más de 90 días.
        """
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            # 1. Contar episodios que expirarán
            cur.execute(
                """
                SELECT COUNT(*) FROM agent_episodes
                WHERE is_pinned = 0 AND created_at < datetime('now', ? || ' days')
            """,
                (f"-{ttl_days}",),
            )
            expired_count = cur.fetchone()[0]

            # 2. Eliminar episodios expirados (los triggers sincronizan agent_episodes_fts)
            cur.execute(
                """
                DELETE FROM agent_episodes
                WHERE is_pinned = 0 AND created_at < datetime('now', ? || ' days')
            """,
                (f"-{ttl_days}",),
            )

            # 3. Purgar hechos obsoletos superados o expirados hace más de 90 días
            cur.execute("""
                DELETE FROM agent_facts
                WHERE status IN ('superseded', 'expired') AND created_at < datetime('now', '-90 days')
            """)
            pruned_facts = cur.rowcount

            conn.commit()
            logger.info(
                f"🧹 [Forgetting Engine] Ciclo completado: {expired_count} episodios expirados, {pruned_facts} hechos obsoletos podados."
            )
            return {
                "status": "completed",
                "ttl_days": ttl_days,
                "expired_episodes_count": expired_count,
                "pruned_facts_count": max(0, pruned_facts),
            }
        except Exception as e:
            logger.error(f"Error en run_forgetting_cycle: {e}")
            return {"status": "error", "expired_episodes_count": 0, "error": str(e)}
        finally:
            conn.close()

    def delete_user_memories(self, user_id: str) -> bool:
        """Elimina hechos del usuario en FactStore SQLite y en el adaptador Mem0."""
        clean_uid = str(user_id or "").strip()
        if not clean_uid:
            return False
        deleted_sql = False
        conn = self._get_connection()
        try:
            with conn:
                conn.execute("DELETE FROM agent_facts WHERE subject = ?", (clean_uid,))
            deleted_sql = True
        except Exception as e:
            logger.error(f"Error borrando hechos de {clean_uid} en SQLite: {e}")
        finally:
            conn.close()

        deleted_mem0 = False
        if self.mem0 is not None and hasattr(self.mem0, "delete_user_memories"):
            with contextlib.suppress(Exception):
                deleted_mem0 = bool(self.mem0.delete_user_memories(clean_uid))
        return deleted_sql or deleted_mem0


# Instancia global del motor de memoria y grafo
memory_engine = GraphAwareMemoryEngine()
