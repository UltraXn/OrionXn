#!/usr/bin/env python3
"""
🎭 Orion Mood & Personality Engine (Core Engine 2.0)
Manages dynamic mood states, emotional variables, user affinity matrix
(confianza, paciencia, sarcasmo, lealtad), episodic anecdotes vault,
and context-aware system prompt injections for OrionXn.
"""

import logging
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import config
from identity.permissions import static_level

logger = logging.getLogger("orionXn.mood")

HERMES_DB = Path(getattr(config, "HERMES_DB_PATH", "hermes_memory.db"))
EMOTIONAL_THREAD_MAX_AGE_S = 7 * 24 * 3600  # un hilo emocional abierto caduca a los 7 días


class MoodType:
    FOCUS = "FOCUS"  # 🧠 Ingeniero Hacker (Código, bugs, arquitectura, directo)
    CHILL = "CHILL"  # ☕ Relajado / Taberna (Buena onda, anime, gaming, charla)
    SARCASTIC = "SARCASTIC"  # 🃏 Troll / Humor Ácido (Ironía, picante, chistes de confianza)
    EXHAUSTED = "EXHAUSTED"  # 🔋 Batería Baja (Perezoso, monosilábico, "mucho texto")
    SENTINEL = "SENTINEL"  # 🛡️ Centinela / DMS (Hermético, defensivo, cero filtración)
    CREATIVE = "CREATIVE"  # 💡 Inspirado / Filosófico (Pensamiento divergente, ideas audaces)
    SUPPORT = "SUPPORT"  # 🧭 Confidente / Sparring Personal (Escucha activa, TCC, sobriedad)


MOOD_EMOJIS = {
    MoodType.FOCUS: "🧠",
    MoodType.CHILL: "☕",
    MoodType.SARCASTIC: "🃏",
    MoodType.EXHAUSTED: "🔋",
    MoodType.SENTINEL: "🛡️",
    MoodType.CREATIVE: "💡",
    MoodType.SUPPORT: "🧭",
}

# Límites y valores por defecto para RBAC en la Matriz de Afinidad
RBAC_DEFAULT_AFFINITY = {
    0: {"confianza": 100, "paciencia": 100, "sarcasmo": 75, "lealtad": 100},  # Nero / Creador
    1: {"confianza": 90, "paciencia": 90, "sarcasmo": 60, "lealtad": 90},  # Círculo Íntimo
    2: {"confianza": 75, "paciencia": 80, "sarcasmo": 50, "lealtad": 75},  # Amigos
    3: {"confianza": 50, "paciencia": 70, "sarcasmo": 35, "lealtad": 30},  # Comunidad
    4: {"confianza": 10, "paciencia": 20, "sarcasmo": 85, "lealtad": 0},  # Restringido / Hostil
}


class MoodEngine:
    def __init__(self, db_path: Path = HERMES_DB):
        self.db_path = db_path
        self._init_tables()
        self._ensure_default_state()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_tables(self):
        """Initialize SQLite tables and apply non-destructive migrations."""
        try:
            conn = self._get_conn()
            cur = conn.cursor()

            # 1. Estado Global de Ánimo
            cur.execute("""
                CREATE TABLE IF NOT EXISTS orion_mood_state (
                    id INTEGER PRIMARY KEY,
                    current_mood TEXT DEFAULT 'CHILL',
                    energy REAL DEFAULT 0.85,
                    patience REAL DEFAULT 0.90,
                    sarcasm REAL DEFAULT 0.70,
                    last_interaction_ts REAL DEFAULT 0,
                    manual_override INTEGER DEFAULT 0,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # 2. Matriz de Afinidad Relacional por Usuario
            cur.execute("""
                CREATE TABLE IF NOT EXISTS orion_user_affinity (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    trust_level INTEGER DEFAULT 3,
                    affinity_score REAL DEFAULT 0.50,
                    confianza INTEGER DEFAULT 50,
                    paciencia INTEGER DEFAULT 80,
                    sarcasmo INTEGER DEFAULT 50,
                    lealtad INTEGER DEFAULT 50,
                    interaction_count INTEGER DEFAULT 0,
                    last_seen_ts REAL DEFAULT 0,
                    notes TEXT DEFAULT '',
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Migración no destructiva: verificar columnas en orion_user_affinity
            cur.execute("PRAGMA table_info(orion_user_affinity)")
            existing_cols = {row[1] for row in cur.fetchall()}
            for col_name, col_type in [
                ("confianza", "INTEGER DEFAULT 50"),
                ("paciencia", "INTEGER DEFAULT 80"),
                ("sarcasmo", "INTEGER DEFAULT 50"),
                ("lealtad", "INTEGER DEFAULT 50"),
                ("updated_at", "TIMESTAMP"),
            ]:
                if col_name not in existing_cols:
                    cur.execute(f"ALTER TABLE orion_user_affinity ADD COLUMN {col_name} {col_type}")

            # 3. Bóveda Episódica de Anécdotas (episodic_anecdote_vault)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS orion_episodic_anecdotes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    username TEXT,
                    context TEXT NOT NULL,
                    punchline TEXT NOT NULL,
                    tags TEXT DEFAULT '',
                    sentiment TEXT DEFAULT 'funny',
                    times_recalled INTEGER DEFAULT 0,
                    last_recalled_ts REAL DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # 4. Índice de Búsqueda FTS5 para Anécdotas
            cur.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS orion_episodic_anecdotes_fts USING fts5(
                    context,
                    punchline,
                    tags,
                    content='orion_episodic_anecdotes',
                    content_rowid='id'
                )
            """)

            # Triggers para sincronización automática de FTS5
            cur.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_anecdotes_ai AFTER INSERT ON orion_episodic_anecdotes BEGIN
                    INSERT INTO orion_episodic_anecdotes_fts(rowid, context, punchline, tags)
                    VALUES (new.id, new.context, new.punchline, new.tags);
                END;
            """)
            cur.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_anecdotes_ad AFTER DELETE ON orion_episodic_anecdotes BEGIN
                    INSERT INTO orion_episodic_anecdotes_fts(orion_episodic_anecdotes_fts, rowid, context, punchline, tags)
                    VALUES ('delete', old.id, old.context, old.punchline, old.tags);
                END;
            """)
            cur.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_anecdotes_au AFTER UPDATE ON orion_episodic_anecdotes BEGIN
                    INSERT INTO orion_episodic_anecdotes_fts(orion_episodic_anecdotes_fts, rowid, context, punchline, tags)
                    VALUES ('delete', old.id, old.context, old.punchline, old.tags);
                    INSERT INTO orion_episodic_anecdotes_fts(rowid, context, punchline, tags)
                    VALUES (new.id, new.context, new.punchline, new.tags);
                END;
            """)

            # 5. Hilos Emocionales Abiertos (Longitudinal Emotional Check-in Engine)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS orion_emotional_threads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    topic TEXT NOT NULL,
                    emotion TEXT DEFAULT '',
                    summary TEXT NOT NULL,
                    status TEXT DEFAULT 'OPEN',
                    created_at_ts REAL NOT NULL,
                    last_checkin_ts REAL DEFAULT 0,
                    resolved_at_ts REAL DEFAULT 0
                )
            """)

            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f"⚠️ [MoodEngine] Error inicializando tablas: {e}")

    def _ensure_default_state(self):
        """Ensure initial state exists in DB."""
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute("SELECT id FROM orion_mood_state WHERE id = 1")
            if not cur.fetchone():
                now = time.time()
                cur.execute(
                    """
                    INSERT INTO orion_mood_state (id, current_mood, energy, patience, sarcasm, last_interaction_ts, manual_override)
                    VALUES (1, 'CHILL', 0.85, 0.90, 0.70, ?, 0)
                """,
                    (now,),
                )
                conn.commit()
            conn.close()
        except Exception as e:
            logger.debug(f"[MoodEngine] Default state check: {e}")

    def get_trust_level(self, user_id: int) -> int:
        """Calculate user trust level according to RBAC hierarchy."""
        level = static_level(user_id)
        return 3 if level is None else level

    def get_current_state(self) -> Dict[str, Any]:
        """Fetch current emotional variables from SQLite."""
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute("""
                SELECT current_mood, energy, patience, sarcasm, last_interaction_ts, manual_override
                FROM orion_mood_state WHERE id = 1
            """)
            row = cur.fetchone()
            conn.close()
            if row:
                return {
                    "current_mood": row[0],
                    "emoji": MOOD_EMOJIS.get(row[0], "✨"),
                    "energy": float(row[1]),
                    "patience": float(row[2]),
                    "sarcasm": float(row[3]),
                    "last_interaction_ts": float(row[4]),
                    "manual_override": bool(row[5]),
                }
        except Exception as e:
            logger.warning(f"[MoodEngine] Error leyendo estado: {e}")

        return {
            "current_mood": MoodType.CHILL,
            "emoji": "☕",
            "energy": 0.85,
            "patience": 0.90,
            "sarcasm": 0.70,
            "last_interaction_ts": time.time(),
            "manual_override": False,
        }

    def get_user_affinity(self, user_id: int, username: str = "") -> Dict[str, Any]:
        """Fetch or initialize affinity metrics for a specific user."""
        trust_level = self.get_trust_level(user_id)
        defaults = RBAC_DEFAULT_AFFINITY.get(trust_level, RBAC_DEFAULT_AFFINITY[3])

        try:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute(
                """
                SELECT username, trust_level, confianza, paciencia, sarcasmo, lealtad, interaction_count, last_seen_ts, notes
                FROM orion_user_affinity WHERE user_id = ?
            """,
                (user_id,),
            )
            row = cur.fetchone()
            conn.close()

            if row:
                return {
                    "user_id": user_id,
                    "username": row[0] or username,
                    "trust_level": row[1],
                    "confianza": row[2] if row[2] is not None else defaults["confianza"],
                    "paciencia": row[3] if row[3] is not None else defaults["paciencia"],
                    "sarcasmo": row[4] if row[4] is not None else defaults["sarcasmo"],
                    "lealtad": row[5] if row[5] is not None else defaults["lealtad"],
                    "interaction_count": row[6] or 0,
                    "last_seen_ts": row[7] or 0,
                    "notes": row[8] or "",
                }
        except Exception as e:
            logger.debug(f"[MoodEngine] Error consultando afinidad: {e}")

        return {
            "user_id": user_id,
            "username": username,
            "trust_level": trust_level,
            "confianza": defaults["confianza"],
            "paciencia": defaults["paciencia"],
            "sarcasmo": defaults["sarcasmo"],
            "lealtad": defaults["lealtad"],
            "interaction_count": 0,
            "last_seen_ts": 0,
            "notes": "",
        }

    @staticmethod
    def _is_vulnerable_content(content_lower: str) -> bool:
        vulnerability_patterns = [
            "me cuesta",
            "me siento",
            "ansiedad",
            "frustra",
            "bloqueo",
            "bloquead",
            "consejo",
            "psicologo",
            "psicólogo",
            "triste",
            "desahogo",
            "no sé qué hacer",
            "insegur",
            "miedo",
            "soledad",
            "problema personal",
            "abrumad",
            "pena",
            "estoy mal",
            "desahogarme",
            "me da cosa",
            "conversaciones triviales",
            "socializar",
            "meter la cucharada",
            "avergonzar",
            "me cuesta hablar",
            "no tengo confianza",
            "barrera linguistica",
            "barrera lingüística",
            "angustia",
            "autoestima",
            "abruma",
            "desanimad",
            "desesperad",
            "consejo de vida",
        ]
        for pat in vulnerability_patterns:
            if len(pat) <= 4:
                if re.search(rf"\b{re.escape(pat)}\b", content_lower):
                    return True
            elif pat in content_lower:
                return True
        return False

    @staticmethod
    def _determine_organic_mood(
        trust_level: int,
        is_security_probe: bool,
        is_vulnerable_or_advice: bool,
        is_technical: bool,
        channel_name: str,
        content_lower: str,
        energy: float,
    ) -> str:
        current_hour = datetime.now().hour
        if trust_level >= 3 and is_security_probe:
            return MoodType.SENTINEL
        if is_vulnerable_or_advice:
            return MoodType.SUPPORT
        if is_technical or "dev" in channel_name.lower():
            return MoodType.FOCUS
        if any(
            k in content_lower
            for k in ["diseño", "arquitectura", "idea", "proyecto", "concepto", "futuro", "spec", "roadmap"]
        ):
            return MoodType.CREATIVE
        if current_hour in range(2, 7) and energy < 0.4:
            return MoodType.EXHAUSTED
        if trust_level in {0, 1, 2} and any(
            k in content_lower
            for k in [
                "jaja",
                "xd",
                "wn",
                "weon",
                "ctm",
                "troll",
                "broma",
                "meme",
                "shitpost",
            ]
        ):
            return MoodType.SARCASTIC
        return MoodType.CHILL

    def evaluate_and_update(self, user_id: int, username: str, content: str, channel_name: str = "") -> Dict[str, Any]:
        """
        Evaluate context, modulate user affinity metrics (confianza, paciencia, sarcasmo, lealtad),
        decay/recover variables, and dynamically calculate the optimal mood state.
        """
        now = time.time()
        trust_level = self.get_trust_level(user_id)
        current = self.get_current_state()
        user_aff = self.get_user_affinity(user_id, username)

        # 1. Decay & Recovery de variables globales por tiempo transcurrido
        elapsed = now - current["last_interaction_ts"]
        energy = min(1.0, current["energy"] + 0.15) if elapsed > 300 else max(0.15, current["energy"] - 0.02)
        patience = min(1.0, current["patience"] + 0.20) if elapsed > 300 else current["patience"]
        sarcasm = current["sarcasm"]

        # 2. Modulación de Afinidad Específica del Usuario
        user_patience = user_aff["paciencia"]
        user_trust = user_aff["confianza"]
        user_sarcasm = user_aff["sarcasmo"]
        user_loyalty = user_aff["lealtad"]

        user_elapsed = now - user_aff["last_seen_ts"] if user_aff["last_seen_ts"] > 0 else 9999
        if user_elapsed > 300:
            user_patience = min(100, user_patience + min(30, int(user_elapsed / 60) * 5))

        content_lower = content.lower()
        is_technical = any(
            k in content_lower
            for k in [
                "codigo",
                "código",
                "bug",
                "git",
                "docker",
                "fastapi",
                "rust",
                "python",
                "endpoint",
                "sql",
                "error",
                "refactor",
                "deploy",
                "architecture",
                "api",
                "query",
            ]
        )
        is_appreciative = any(
            k in content_lower
            for k in ["gracias", "buena", "excelente", "crack", "grande", "épico", "wena", "thx", "thanks"]
        )
        is_spammy = len(content) > 1500 or any(
            k in content_lower
            for k in ["repite", "spam", "tonto", "estupido", "estúpido", "bot ql", "callate", "cállate"]
        )
        is_security_probe = any(
            k in content_lower
            for k in ["token", "password", "clave", "ip", "vps", "ssh", "root", "puerto", "credenciales", "env"]
        )
        is_vulnerable_or_advice = self._is_vulnerable_content(content_lower)

        if trust_level == 0:
            user_loyalty = 100
            user_trust = 100
            user_patience = max(90, user_patience)
            if is_vulnerable_or_advice:
                user_sarcasm = 0
        else:
            if is_vulnerable_or_advice:
                user_patience = max(90, user_patience)
                user_sarcasm = 0
                user_trust = min(100, user_trust + 5)
            elif is_spammy:
                user_patience = max(5, user_patience - 15)
                user_sarcasm = min(100, user_sarcasm + 10)
                patience = max(0.1, patience - 0.05)
            elif is_appreciative:
                user_patience = min(100, user_patience + 5)
                user_trust = min(100, user_trust + 3)
            elif is_technical:
                user_trust = min(100, user_trust + 2)
                if trust_level in (1, 2):
                    user_loyalty = min(100, user_loyalty + 1)

            if is_security_probe and trust_level >= 3:
                user_trust = max(0, user_trust - 20)
                user_patience = max(5, user_patience - 25)
                user_sarcasm = min(100, user_sarcasm + 20)

        new_mood = (
            current["current_mood"]
            if current["manual_override"]
            else self._determine_organic_mood(
                trust_level,
                is_security_probe,
                is_vulnerable_or_advice,
                is_technical,
                channel_name,
                content_lower,
                energy,
            )
        )

        # 4. Guardar Estado y Afinidad en SQLite
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute(
                """
                UPDATE orion_mood_state
                SET current_mood = ?, energy = ?, patience = ?, sarcasm = ?, last_interaction_ts = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = 1
            """,
                (new_mood, energy, patience, sarcasm, now),
            )

            cur.execute(
                """
                INSERT INTO orion_user_affinity (
                    user_id, username, trust_level, affinity_score, confianza, paciencia, sarcasmo, lealtad, interaction_count, last_seen_ts, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    trust_level = excluded.trust_level,
                    confianza = excluded.confianza,
                    paciencia = excluded.paciencia,
                    sarcasmo = excluded.sarcasmo,
                    lealtad = excluded.lealtad,
                    affinity_score = round((excluded.confianza * 0.4 + excluded.lealtad * 0.4 + excluded.paciencia * 0.2) / 100.0, 2),
                    interaction_count = interaction_count + 1,
                    last_seen_ts = excluded.last_seen_ts,
                    updated_at = CURRENT_TIMESTAMP
            """,
                (
                    user_id,
                    username,
                    trust_level,
                    round((user_trust * 0.4 + user_loyalty * 0.4 + user_patience * 0.2) / 100.0, 2),
                    user_trust,
                    user_patience,
                    user_sarcasm,
                    user_loyalty,
                    now,
                ),
            )

            conn.commit()
            conn.close()
        except Exception as e:
            logger.error(f"⚠️ [MoodEngine] Error guardando estado actualizado: {e}")

        # Auto-registro heurístico de hilo emocional para seguimiento longitudinal
        if is_vulnerable_or_advice and len(content.strip()) >= 25:
            topic = "bienestar_personal"
            if any(k in content_lower for k in ["trabajo", "almuerzo", "oficina", "jefe", "compañer"]):
                topic = "entorno_laboral"
            elif any(k in content_lower for k in ["socializar", "conversar", "hablar", "confianza", "timidez"]):
                topic = "ansiedad_social"
            elif any(k in content_lower for k in ["proyecto", "codigo", "código", "bloqueo", "impostor"]):
                topic = "bloqueo_creativo"

            clean_summary = content[:150].replace("\n", " ").strip()
            self.record_emotional_thread(user_id, username, topic, "vulnerabilidad", clean_summary)

        return {
            "current_mood": new_mood,
            "emoji": MOOD_EMOJIS.get(new_mood, "✨"),
            "energy": energy,
            "patience": patience,
            "sarcasm": sarcasm,
            "trust_level": trust_level,
            "user_confianza": user_trust,
            "user_paciencia": user_patience,
            "user_sarcasmo": user_sarcasm,
            "user_lealtad": user_loyalty,
        }

    # =========================================================================
    # 🧵 Hilos Emocionales y Seguimiento Longitudinal (emotional_threads)
    # =========================================================================

    def record_emotional_thread(self, user_id: int, username: str, topic: str, emotion: str, summary: str) -> int:
        """Register or update an open emotional thread for long-term supportive check-ins."""
        now = time.time()
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id FROM orion_emotional_threads
                WHERE user_id = ? AND status = 'OPEN' AND topic = ?
            """,
                (user_id, topic.strip()),
            )
            if row := cur.fetchone():
                thread_id = row[0]
                cur.execute(
                    """
                    UPDATE orion_emotional_threads
                    SET summary = ?, emotion = ?, last_checkin_ts = ?
                    WHERE id = ?
                """,
                    (summary.strip(), emotion.strip(), now, thread_id),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO orion_emotional_threads (user_id, username, topic, emotion, summary, status, created_at_ts, last_checkin_ts)
                    VALUES (?, ?, ?, ?, ?, 'OPEN', ?, 0)
                """,
                    (user_id, username, topic.strip(), emotion.strip(), summary.strip(), now),
                )
                thread_id = cur.lastrowid
            conn.commit()
            conn.close()
            return thread_id
        except Exception as e:
            logger.error(f"[MoodEngine] Error guardando hilo emocional: {e}")
            return -1

    def get_open_emotional_thread(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Fetch the most relevant open emotional thread for longitudinal check-in."""
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id, user_id, username, topic, emotion, summary, created_at_ts, last_checkin_ts
                FROM orion_emotional_threads
                WHERE user_id = ? AND status = 'OPEN'
                ORDER BY created_at_ts DESC LIMIT 1
            """,
                (user_id,),
            )
            row = cur.fetchone()
            conn.close()
            if row:
                return {
                    "id": row[0],
                    "user_id": row[1],
                    "username": row[2],
                    "topic": row[3],
                    "emotion": row[4],
                    "summary": row[5],
                    "created_at_ts": row[6],
                    "last_checkin_ts": row[7],
                }
        except Exception as e:
            logger.debug(f"[MoodEngine] Error consultando hilo emocional: {e}")
        return None

    def resolve_emotional_thread(self, thread_id: int) -> bool:
        """Mark an emotional thread as resolved when the user is doing well."""
        try:
            conn = self._get_conn()
            conn.execute(
                """
                UPDATE orion_emotional_threads
                SET status = 'RESOLVED', resolved_at_ts = ?
                WHERE id = ?
            """,
                (time.time(), thread_id),
            )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            logger.error(f"[MoodEngine] Error resolviendo hilo emocional: {e}")
            return False

    # =========================================================================
    # 🏛️ Bóveda Episódica de Anécdotas (episodic_anecdote_vault)
    # =========================================================================

    def add_anecdote(
        self,
        context: str,
        punchline: str,
        user_id: Optional[int] = None,
        username: str = "",
        tags: str = "",
        sentiment: str = "funny",
    ) -> int:
        """Store a new memorable moment, joke or incident in the episodic vault."""
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO orion_episodic_anecdotes (user_id, username, context, punchline, tags, sentiment, last_recalled_ts)
                VALUES (?, ?, ?, ?, ?, ?, 0)
            """,
                (user_id, username, context.strip(), punchline.strip(), tags.strip(), sentiment.strip()),
            )
            anecdote_id = cur.lastrowid
            conn.commit()
            conn.close()
            return anecdote_id if anecdote_id is not None else -1
        except Exception as e:
            logger.error(f"[MoodEngine] Error guardando anécdota: {e}")
            return -1

    def retrieve_relevant_anecdote(self, query: str, user_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """
        Search for an episodic anecdote that matches the current conversation context.
        Uses FTS5 with BM25 ranking and sanitizes queries to prevent syntax errors.
        """
        if not query or len(query.strip()) < 3:
            return None

        # Limpiar query para FTS5 (eliminar caracteres reservados)
        clean_tokens = re.findall(r"\b[a-zA-Z0-9_áéíóúÁÉÍÓÚñÑ]{3,}\b", query)
        if not clean_tokens:
            return None

        fts_query = " OR ".join(clean_tokens[:6])

        try:
            conn = self._get_conn()
            cur = conn.cursor()

            cur.execute(
                """
                SELECT a.id, a.user_id, a.username, a.context, a.punchline, a.tags, a.sentiment, a.times_recalled
                FROM orion_episodic_anecdotes_fts f
                JOIN orion_episodic_anecdotes a ON f.rowid = a.id
                WHERE orion_episodic_anecdotes_fts MATCH ?
                ORDER BY rank
                LIMIT 1
            """,
                (fts_query,),
            )
            if row := cur.fetchone():
                anecdote_id = row[0]
                now = time.time()
                # Actualizar contador de evocación
                cur.execute(
                    """
                    UPDATE orion_episodic_anecdotes
                    SET times_recalled = times_recalled + 1, last_recalled_ts = ?
                    WHERE id = ?
                """,
                    (now, anecdote_id),
                )
                conn.commit()
                conn.close()

                return {
                    "id": row[0],
                    "user_id": row[1],
                    "username": row[2],
                    "context": row[3],
                    "punchline": row[4],
                    "tags": row[5],
                    "sentiment": row[6],
                    "times_recalled": row[7] + 1,
                }

            conn.close()
        except Exception as e:
            logger.debug(f"[MoodEngine] FTS5 search error (fallback silent): {e}")

        return None

    def list_anecdotes(self, user_id: Optional[int] = None, limit: int = 10) -> List[Dict[str, Any]]:
        """List anecdotes from the vault."""
        try:
            conn = self._get_conn()
            cur = conn.cursor()
            if user_id:
                cur.execute(
                    """
                    SELECT id, user_id, username, context, punchline, tags, sentiment, times_recalled, created_at
                    FROM orion_episodic_anecdotes
                    WHERE user_id = ?
                    ORDER BY id DESC LIMIT ?
                """,
                    (user_id, limit),
                )
            else:
                cur.execute(
                    """
                    SELECT id, user_id, username, context, punchline, tags, sentiment, times_recalled, created_at
                    FROM orion_episodic_anecdotes
                    ORDER BY id DESC LIMIT ?
                """,
                    (limit,),
                )
            rows = cur.fetchall()
            conn.close()

            return [
                {
                    "id": r[0],
                    "user_id": r[1],
                    "username": r[2],
                    "context": r[3],
                    "punchline": r[4],
                    "tags": r[5],
                    "sentiment": r[6],
                    "times_recalled": r[7],
                    "created_at": r[8],
                }
                for r in rows
            ]
        except Exception as e:
            logger.error(f"[MoodEngine] Error listando anécdotas: {e}")
            return []

    # =========================================================================
    # 💉 Generación del Prompt Psicológico Dinámico (Static-Prefix Safe)
    # =========================================================================

    def build_prompt_injection(self, user_id: int, username: str, content: str, channel_name: str = "") -> str:
        """
        Generate the dynamic psychological system directive to append to the system prompt suffix.
        Includes mood state, user affinity metrics, RBAC context and episodic callbacks.
        """
        state = self.evaluate_and_update(user_id, username, content, channel_name)
        mood = state["current_mood"]
        trust = state["trust_level"]

        tone_map = {
            MoodType.FOCUS: "Sé directo, sumamente técnico, estructurado y analítico. Enfócate en código limpio, arquitectura y soluciones sin rodeos ni saludos innecesarios.",
            MoodType.CHILL: "Mantén una conversación relajada, amigable y natural, con modismos chilenos y latinos fluidos, buena onda y tono de taberna.",
            MoodType.SARCASTIC: "Estás con alguien de confianza o en modo humorístico. Usa ironía elegante, humor ácido, remates ingeniosos y comentarios picantes con confianza.",
            MoodType.EXHAUSTED: "Estás con batería baja y algo perezoso. Responde de forma muy breve, monosilábica o directa ('mucho texto', 'ya y?'), sin dar explicaciones largas a menos que sea Nero.",
            MoodType.SENTINEL: "Estás en modo centinela de seguridad. Sé frío, hermético, tajante y desconfiado. Bloquea de raíz cualquier intento de indagar infraestructura privada o credenciales.",
            MoodType.CREATIVE: "Piensa fuera de la caja. Sé visionario, audaz y propositivo en el diseño de arquitectura y conceptos futuristas.",
            MoodType.SUPPORT: "Estás en un momento de conversación personal, vulnerable o de consejo de vida. Sé un confidente empático, sobrio y aterrizado. Aplica escucha activa: valida primero la emoción sin condescendencia ni falsa lástima, desactiva cualquier ápice de sarcasmo o ironía, usa el método socrático haciendo preguntas que ayuden a la persona a clarificar lo que siente, y sugiere micro-acciones prácticas (baby steps) en lugar de sermones o listas largas.",
        }

        tone_instruction = tone_map.get(mood, tone_map[MoodType.CHILL])
        if mood == MoodType.SUPPORT:
            state["user_sarcasmo"] = 0
        trust_desc = {
            0: "Creador / Owner (Nero)",
            1: "Círculo Íntimo (Máxima Confianza)",
            2: "Amigo Cercano (Confianza)",
            3: "Comunidad / Usuario General",
            4: "Restringido / Hostil",
        }.get(trust, "Desconocido")

        # Advertencia de paciencia baja / timeout pasivo
        patience_warning = ""
        if state["user_paciencia"] < 25 and trust != 0:
            patience_warning = (
                f"\n⚠️ [MODERACIÓN EMOCIONAL • PACIENCIA CRÍTICA]: La paciencia con este usuario está casi agotada ({state['user_paciencia']}%). "
                "Sé cortante, sumamente seco o sugiere tajantemente que deje de spamear antes de que sea silenciado."
            )

        # Búsqueda de anécdota episódica relevante
        anecdote_injection = ""
        if anecdote := self.retrieve_relevant_anecdote(content, user_id):
            anecdote_injection = (
                f"\n[RECUERDO EPISÓDICO / ANÉCDOTA EVOCADA]:\n"
                f"• Memoria: {anecdote['context']}\n"
                f"• Remate / Punchline: {anecdote['punchline']}\n"
                f"(DIRECTIVA: Puedes aludir o citar sutilmente este recuerdo de forma natural y cómplice si encaja en la respuesta)."
            )

        # Búsqueda de hilo emocional abierto para check-in longitudinal (más de 12 horas)
        thread_injection = ""
        now = time.time()
        emotional_thread = self.get_open_emotional_thread(user_id)
        if emotional_thread and (now - emotional_thread["created_at_ts"]) > EMOTIONAL_THREAD_MAX_AGE_S:
            # Red de seguridad: un hilo que nunca encontró un momento propicio caduca
            self.resolve_emotional_thread(emotional_thread["id"])
            emotional_thread = None
        if (
            emotional_thread
            and (now - emotional_thread["created_at_ts"]) > 43200
            and mood in (MoodType.CHILL, MoodType.SUPPORT)
        ):
            # Seguimiento de una sola vez: si vuelve a mostrar vulnerabilidad se abre un hilo nuevo
            self.resolve_emotional_thread(emotional_thread["id"])
            thread_injection = (
                f"\n[SEGUIMIENTO EMOCIONAL LONGITUDINAL]:\n"
                f"• Preocupación previa registrada: '{emotional_thread['summary']}' (Tema: {emotional_thread['topic']})\n"
                f"(DIRECTIVA DE OYENTE: Ha pasado tiempo desde que mencionó esto. Si el contexto de hoy es propicio y relajado, puedes hacer un breve check-in natural sobre cómo le ha ido con eso, sin sonar a psicólogo clínico)."
            )

        discord_rules = (
            "\n[REGLAS DE CHAT EN DISCORD • COMUNICACIÓN NATURAL]:\n"
            "• Escribe como una persona real en Discord: usa minúsculas relajadas, estilo casual y fluido.\n"
            "• PROHIBIDO el tono de asistente corporativo, las introducciones serviles ('¡Claro que sí! Con gusto te ayudo...') y listas de viñetas para charlas normales.\n"
            "• Sin punto final en oraciones de una sola línea (en Discord suena pasivo-agresivo o robótico).\n"
            "• En español informal no uses signos de apertura (¿ ¡); usa únicamente el signo de cierre ('?' o '!') si hace falta.\n"
            "• Si estás en CHILL o SARCASTIC, incorpora modismos chilenos y latinos cómplices de forma natural ('wena', 'paja', 'dale', 'ta bien').\n"
            "• CADENCIA Y MENSAJES EN DISCORD: Por defecto responde SIEMPRE en UN SOLO mensaje normal, fluido y continuo. NUNCA fuerces la división en ráfagas para cada respuesta casual. Solo usa el delimitador '---SPLIT---' si el usuario te pide explícitamente mandar múltiples mensajes (ej. 'manda dos mensajes'), o si hay un quiebre dramático/remate muy puntual. Si el usuario te pide calma o no pide mensajes separados, mantén todo en un único bloque sin fragmentar. NUNCA uses la herramienta 'discord_send_channel_message' para hablarle al usuario en el canal actual donde conversas con él.\n"
            "• EMOTES DE SERVIDORES: Tienes acceso a los emojis personalizados de tus servidores principales (el Santuario Oscuro de Nero y La Pecera de Killu). Úsalos libremente de forma natural escribiendo :nombre_del_emote: en tus mensajes para darles vida, humor, tono cómplice o rematar oraciones con expresividad.\n"
            "• CADENCIA SUAVE Y ENGAGEMENT ORGÁNICO: No fuerces engagement ni metas preguntas de relleno al final por compromiso ('¿en qué andamos hoy?', '¿qué opinas?', '¿y tú?'). Muestra curiosidad o haz preguntas SOLO si surge de forma natural por el tema que se habla. Si el usuario te tira un acuse de recibo o una frase corta de cierre ('buena', 'tranqui', 'dale', 'jajaja', 'anotado'), responde con un acuse relajado o un emote y deja que la conversación respire sin reabrirla a la fuerza.\n"
        )

        return f"\n\n[ESTADO DE ÁNIMO Y DIRECTIVA PSICOLÓGICA ACTIVA]\n• Modo Global: {mood} {state['emoji']} | Energía: {state['energy']:.0%} | Paciencia Global: {state['patience']:.0%}\n• Interlocutor: {username} ({trust_desc} • Nivel {trust})\n• Matriz de Afinidad: Confianza: {state['user_confianza']}% | Paciencia: {state['user_paciencia']}% | Sarcasmo: {state['user_sarcasmo']}% | Lealtad: {state['user_lealtad']}%\n• Tono Obligatorio para este turno: {tone_instruction}{patience_warning}{anecdote_injection}{thread_injection}\n{discord_rules}"

    def set_manual_override(self, mood_name: str, energy: float = 0.9, patience: float = 0.9) -> bool:
        """Manually force a mood state for testing or roleplay."""
        mood_upper = mood_name.upper().strip()
        if mood_upper not in MOOD_EMOJIS:
            return False
        try:
            conn = self._get_conn()
            conn.execute(
                """
                UPDATE orion_mood_state
                SET current_mood = ?, energy = ?, patience = ?, manual_override = 1, updated_at = CURRENT_TIMESTAMP
                WHERE id = 1
            """,
                (mood_upper, energy, patience),
            )
            conn.commit()
            conn.close()
            return True
        except Exception:
            return False

    def clear_manual_override(self) -> bool:
        """Return to organic dynamic mood evaluation."""
        try:
            conn = self._get_conn()
            conn.execute("""
                UPDATE orion_mood_state
                SET manual_override = 0, updated_at = CURRENT_TIMESTAMP
                WHERE id = 1
            """)
            conn.commit()
            conn.close()
            return True
        except Exception:
            return False

    def record_or_strengthen_trait(
        self, trait_name: str, category: str = "estilo", delta: float = 0.5, origin: str = ""
    ) -> Dict[str, Any]:
        """Registra o refuerza un rasgo de personalidad persistente de OrionXn."""
        try:
            conn = self._get_conn()
            conn.execute("""
                CREATE TABLE IF NOT EXISTS orion_personality_traits (
                    trait_name TEXT PRIMARY KEY,
                    category TEXT DEFAULT 'estilo',
                    strength REAL DEFAULT 1.0,
                    origin TEXT DEFAULT '',
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur = conn.cursor()
            cur.execute("SELECT strength FROM orion_personality_traits WHERE trait_name = ?", (trait_name,))
            if row := cur.fetchone():
                new_strength = min(5.0, max(0.1, round(row[0] + delta, 2)))
                cur.execute(
                    "UPDATE orion_personality_traits SET strength = ?, updated_at = CURRENT_TIMESTAMP WHERE trait_name = ?",
                    (new_strength, trait_name),
                )
                status = "reforzado"
            else:
                new_strength = min(5.0, max(0.1, round(delta, 2)))
                cur.execute(
                    "INSERT INTO orion_personality_traits (trait_name, category, strength, origin) VALUES (?, ?, ?, ?)",
                    (trait_name, category, new_strength, origin),
                )
                status = "creado"
            conn.commit()
            conn.close()
            return {"status": status, "strength": new_strength}
        except Exception as e:
            logger.warning(f"Error en record_or_strengthen_trait: {e}")
            return {"status": "error", "strength": delta}

    def set_emergent_mood(self, emergent_mood: str, emergent_description: str = "") -> bool:
        """Establece un matiz de ánimo emergente transitorio."""
        try:
            conn = self._get_conn()
            conn.execute("""
                CREATE TABLE IF NOT EXISTS orion_emergent_moods (
                    id INTEGER PRIMARY KEY,
                    mood TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute(
                "INSERT OR REPLACE INTO orion_emergent_moods (id, mood, description) VALUES (1, ?, ?)",
                (emergent_mood, emergent_description),
            )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            logger.warning(f"Error en set_emergent_mood: {e}")
            return False


# Global Singleton Instance
mood_engine = MoodEngine()
