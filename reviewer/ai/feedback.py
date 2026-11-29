"""Base de datos de feedback, aprendizajes y propuestas de reglas (§8 de docs/judgment_day_ai_design.md).

Administra `data/judgment_review.db`:
- Tablas: `reviews`, `comments`, `learnings`, `rule_proposals`.
- Transiciones de estado de comentarios: open -> accepted / rejected / fixed.
- Acumulación de aprendizajes en lenguaje natural a partir de rechazos.
- Detección de patrones repetidos (3 aceptaciones) para proponer reglas deterministas.
- Autenticación en tiempo constante con ORION_REVIEW_TOKEN.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any


def verify_review_token(token: str, expected_token: str | None = None) -> bool:
    """Valida el token de revisión en tiempo constante sin literales en código (§8.1)."""
    expected = expected_token if expected_token is not None else os.getenv("ORION_REVIEW_TOKEN", "")
    if not token or not expected:
        return False
    return hmac.compare_digest(token.strip(), expected.strip())


class FeedbackDB:
    """Manejador SQLite para data/judgment_review.db con WAL y timeout=30.0."""

    def __init__(self, db_path: Path | str | None = None):
        if db_path is None:
            self.db_path = Path("data/judgment_review.db")
        elif isinstance(db_path, str) and db_path == ":memory:":
            self.db_path = db_path
        else:
            self.db_path = Path(db_path)

        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        if self.db_path == ":memory:":
            if not hasattr(self, "_mem_conn") or self._mem_conn is None:
                self._mem_conn = sqlite3.connect(":memory:", timeout=30.0)
                self._mem_conn.row_factory = sqlite3.Row
            return self._mem_conn

        assert isinstance(self.db_path, Path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        with contextlib.suppress(Exception):
            conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_db(self) -> None:
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS reviews (
                    id TEXT PRIMARY KEY,
                    origin TEXT DEFAULT 'pc-preflight',
                    repo TEXT DEFAULT 'orionXn',
                    sha_base TEXT,
                    sha_head TEXT,
                    model TEXT DEFAULT 'omniroute',
                    prompt_version TEXT DEFAULT 'v1',
                    tokens_input INTEGER DEFAULT 0,
                    tokens_output INTEGER DEFAULT 0,
                    latency_ms INTEGER DEFAULT 0,
                    critical_count INTEGER DEFAULT 0,
                    major_count INTEGER DEFAULT 0,
                    minor_count INTEGER DEFAULT 0,
                    nit_count INTEGER DEFAULT 0,
                    discord_message_id TEXT,
                    discord_thread_id TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS comments (
                    id TEXT PRIMARY KEY,
                    review_id TEXT,
                    file TEXT,
                    line_start INTEGER,
                    line_end INTEGER,
                    severity TEXT,
                    category TEXT,
                    title TEXT,
                    body TEXT,
                    evidence TEXT,
                    suggestion TEXT,
                    confidence REAL DEFAULT 0.0,
                    state TEXT DEFAULT 'open',
                    reason TEXT,
                    responded_by TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(review_id) REFERENCES reviews(id)
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS learnings (
                    id TEXT PRIMARY KEY,
                    repo TEXT DEFAULT 'orionXn',
                    path_glob TEXT,
                    category TEXT,
                    learning_text TEXT,
                    origin_comment_ids TEXT,
                    count INTEGER DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS rule_proposals (
                    id TEXT PRIMARY KEY,
                    category TEXT,
                    description TEXT,
                    rule_code TEXT,
                    test_code TEXT,
                    state TEXT DEFAULT 'proposed',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.commit()
        finally:
            if self.db_path != ":memory:":
                conn.close()

    def record_review(self, review_data: dict[str, Any], comments: list[dict[str, Any]]) -> str:
        """Registra una revisión y guarda sus comentarios en estado 'open'."""
        review_id = str(review_data.get("id") or f"rev-{uuid.uuid4().hex[:8]}")
        conn = self._get_connection()
        try:
            cur = conn.cursor()

            cur.execute(
                """
                INSERT OR REPLACE INTO reviews (
                    id, origin, repo, sha_base, sha_head, model, prompt_version,
                    tokens_input, tokens_output, latency_ms,
                    critical_count, major_count, minor_count, nit_count,
                    discord_message_id, discord_thread_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    review_id,
                    review_data.get("origin", "pc-preflight"),
                    review_data.get("repo", "orionXn"),
                    review_data.get("sha_base", ""),
                    review_data.get("sha_head", ""),
                    review_data.get("model", "omniroute"),
                    review_data.get("prompt_version", "v1"),
                    int(review_data.get("tokens_input", 0)),
                    int(review_data.get("tokens_output", 0)),
                    int(review_data.get("latency_ms", 0)),
                    int(review_data.get("critical_count", 0)),
                    int(review_data.get("major_count", 0)),
                    int(review_data.get("minor_count", 0)),
                    int(review_data.get("nit_count", 0)),
                    review_data.get("discord_message_id"),
                    review_data.get("discord_thread_id"),
                ),
            )

            for c in comments:
                cid = str(c.get("id") or f"jd-{uuid.uuid4().hex[:8]}")
                # Un comentario ya conocido (mismo id estable) conserva su estado de feedback al re-ingestarse.
                cur.execute(
                    """
                    INSERT INTO comments (
                        id, review_id, file, line_start, line_end,
                        severity, category, title, body, evidence, suggestion,
                        confidence, state, reason, responded_by
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        review_id = excluded.review_id, file = excluded.file,
                        line_start = excluded.line_start, line_end = excluded.line_end,
                        severity = excluded.severity, category = excluded.category, title = excluded.title,
                        body = excluded.body, evidence = excluded.evidence, suggestion = excluded.suggestion,
                        confidence = excluded.confidence
                    """,
                    (
                        cid,
                        review_id,
                        c.get("file", ""),
                        int(c.get("line_start", 1)),
                        int(c.get("line_end", 1)),
                        c.get("severity", "major"),
                        c.get("category", "bug"),
                        c.get("title", ""),
                        c.get("body", ""),
                        c.get("evidence", ""),
                        c.get("suggestion", ""),
                        float(c.get("confidence", 0.0)),
                        c.get("state", "open"),
                        c.get("reason"),
                        c.get("responded_by"),
                    ),
                )

            conn.commit()
            return review_id
        finally:
            if self.db_path != ":memory:":
                conn.close()

    def get_comment(self, comment_id: str) -> dict[str, Any] | None:
        """Obtiene un comentario por su id."""
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM comments WHERE id = ?", (comment_id,))
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            if self.db_path != ":memory:":
                conn.close()

    def record_feedback(
        self,
        comment_id: str,
        state: str,
        reason: str = "",
        responder: str = "Nero",
    ) -> dict[str, Any]:
        """Registra feedback ('accepted' | 'rejected') para un comentario y actualiza aprendizajes."""
        state_norm = state.lower().strip()
        if state_norm not in ("accepted", "rejected", "fixed", "open"):
            raise ValueError(f"Estado de feedback inválido: {state}")

        conn = self._get_connection()
        try:
            cur = conn.cursor()

            cur.execute("SELECT * FROM comments WHERE id = ?", (comment_id,))
            row = cur.fetchone()
            if not row:
                raise KeyError(f"Comentario {comment_id} no encontrado")

            comment = dict(row)

            cur.execute(
                """
                UPDATE comments
                SET state = ?, reason = ?, responded_by = ?
                WHERE id = ?
                """,
                (state_norm, reason, responder, comment_id),
            )

            # 1. Feedback 'rejected' genera o refuerza aprendizaje en learnings (§8.2)
            if state_norm == "rejected":
                file_path = comment["file"]
                category = comment["category"]
                repo = "orionXn"

                # Determinar path_glob adecuado (ej. carpeta padre o patrón)
                p = Path(file_path)
                path_glob = f"{p.parent.as_posix()}/*" if str(p.parent) != "." else "*"

                learning_text = reason.strip() or f"Falso positivo en {file_path}: {comment['title']}"

                # Verificar si ya existe aprendizaje similar para ese repo y alcance
                cur.execute(
                    """
                    SELECT id, count, origin_comment_ids FROM learnings
                    WHERE repo = ? AND category = ? AND path_glob = ?
                    """,
                    (repo, category, path_glob),
                )
                learn_row = cur.fetchone()

                if learn_row:
                    lid = learn_row["id"]
                    current_count = int(learn_row["count"]) + 1
                    try:
                        cids = json.loads(learn_row["origin_comment_ids"])
                    except Exception:
                        cids = []
                    if comment_id not in cids:
                        cids.append(comment_id)

                    cur.execute(
                        """
                        UPDATE learnings
                        SET count = ?, origin_comment_ids = ?, updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (current_count, json.dumps(cids), lid),
                    )
                else:
                    lid = f"learn-{uuid.uuid4().hex[:8]}"
                    cur.execute(
                        """
                        INSERT INTO learnings (id, repo, path_glob, category, learning_text, origin_comment_ids, count)
                        VALUES (?, ?, ?, ?, ?, ?, 1)
                        """,
                        (lid, repo, path_glob, category, learning_text, json.dumps([comment_id])),
                    )

            # 2. Feedback 'accepted' (3 veces) propone regla determinista (§8.3)
            elif state_norm == "accepted":
                category = comment["category"]
                file_path = comment["file"]
                # Contar comentarios aceptados de la misma categoría en archivos similares
                cur.execute(
                    """
                    SELECT COUNT(*) FROM comments
                    WHERE category = ? AND state = 'accepted'
                    """,
                    (category,),
                )
                accept_count = cur.fetchone()[0]

                if accept_count >= 3:
                    # Verificar si ya hay propuesta activa para esta categoría
                    cur.execute(
                        """
                        SELECT id FROM rule_proposals
                        WHERE category = ? AND state = 'proposed'
                        """,
                        (category,),
                    )
                    if not cur.fetchone():
                        prop_id = f"rule-{uuid.uuid4().hex[:8]}"
                        desc = f"Regla propuesta para categoría {category} (detectada 3 veces en {file_path})"
                        rule_code = f"# Regla determinista para {category}\ndef check_{category}(tree, path): pass\n"
                        test_code = f"def test_{category}_rule(): pass\n"
                        cur.execute(
                            """
                            INSERT INTO rule_proposals (id, category, description, rule_code, test_code, state)
                            VALUES (?, ?, ?, ?, ?, 'proposed')
                            """,
                            (prop_id, category, desc, rule_code, test_code),
                        )

            conn.commit()
            comment["state"] = state_norm
            comment["reason"] = reason
            comment["responded_by"] = responder
            return comment
        finally:
            if self.db_path != ":memory:":
                conn.close()

    def get_learnings(self, repo: str | None = None, category: str | None = None) -> list[dict[str, Any]]:
        """Recupera los aprendizajes acumulados según repo y categoría."""
        conn = self._get_connection()
        try:
            cur = conn.cursor()

            query = "SELECT * FROM learnings WHERE 1=1"
            params: list[Any] = []
            if repo:
                query += " AND repo = ?"
                params.append(repo)
            if category:
                query += " AND category = ?"
                params.append(category)

            query += " ORDER BY count DESC, updated_at DESC"
            cur.execute(query, tuple(params))
            rows = cur.fetchall()
            return [dict(r) for r in rows]
        finally:
            if self.db_path != ":memory:":
                conn.close()

    def create_rule_proposal(
        self,
        category: str,
        description: str,
        rule_code: str,
        test_code: str,
    ) -> str:
        """Crea una propuesta de regla determinista en estado 'proposed'."""
        pid = f"rule-{uuid.uuid4().hex[:8]}"
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO rule_proposals (id, category, description, rule_code, test_code, state)
                VALUES (?, ?, ?, ?, ?, 'proposed')
                """,
                (pid, category, description, rule_code, test_code),
            )
            conn.commit()
            return pid
        finally:
            if self.db_path != ":memory:":
                conn.close()

    def get_proposals(self, state: str = "proposed") -> list[dict[str, Any]]:
        """Recupera las propuestas de reglas filtradas por estado."""
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM rule_proposals WHERE state = ? ORDER BY created_at DESC", (state,))
            rows = cur.fetchall()
            return [dict(r) for r in rows]
        finally:
            if self.db_path != ":memory:":
                conn.close()

    def get_proposal(self, proposal_id: str) -> dict[str, Any] | None:
        """Recupera una propuesta de regla específica."""
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM rule_proposals WHERE id = ?", (proposal_id,))
            row = cur.fetchone()
            return dict(row) if row else None
        finally:
            if self.db_path != ":memory:":
                conn.close()

    def approve_proposal(self, proposal_id: str) -> bool:
        """Aprueba una propuesta de regla (§8.3)."""
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            cur.execute("UPDATE rule_proposals SET state = 'approved' WHERE id = ?", (proposal_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            if self.db_path != ":memory:":
                conn.close()

    def reject_proposal(self, proposal_id: str) -> bool:
        """Rechaza una propuesta de regla."""
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            cur.execute("UPDATE rule_proposals SET state = 'rejected' WHERE id = ?", (proposal_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            if self.db_path != ":memory:":
                conn.close()

    def mark_fixed_comments(self, file_path: str, changed_lines: set[int]) -> list[str]:
        """Marca comentarios open como 'fixed' si un cambio posterior toca sus líneas (§8.2)."""
        conn = self._get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id, line_start, line_end FROM comments
                WHERE file = ? AND state = 'open'
                """,
                (file_path,),
            )
            candidates = cur.fetchall()
            fixed_ids: list[str] = []

            for row in candidates:
                cid = row["id"]
                start = row["line_start"]
                end = row["line_end"]
                comment_range = set(range(start, end + 1))
                if comment_range.intersection(changed_lines):
                    cur.execute("UPDATE comments SET state = 'fixed' WHERE id = ?", (cid,))
                    fixed_ids.append(cid)

            conn.commit()
            return fixed_ids
        finally:
            if self.db_path != ":memory:":
                conn.close()
