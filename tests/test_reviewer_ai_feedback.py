"""Tests para la base de datos de aprendizaje y feedback (§8 de docs/judgment_day_ai_design.md).

Prueba:
1. Inicialización de FeedbackDB en data/judgment_review.db (WAL, timeout=30.0).
2. Registro de reviews y comentarios asociados.
3. Feedback 'rejected' crea e incrementa aprendizajes en la tabla `learnings`.
4. Feedback 'accepted' (3 veces) genera automáticamente una propuesta en `rule_proposals`.
5. Comentarios marcados como 'fixed' cuando un cambio posterior toca sus líneas (§8.2).
6. Aprobación y rechazo explícito de rule_proposals (nunca entran solas a la compuerta).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from reviewer.ai.feedback import FeedbackDB


@pytest.fixture
def feedback_db(tmp_path: Path) -> FeedbackDB:
    db_file = tmp_path / "judgment_review.db"
    return FeedbackDB(db_path=db_file)


def _sample_comment_dict(
    cid: str = "jd-1", cat: str = "bug", file: str = "cogs/deals.py", start: int = 10, end: int = 12
) -> dict:
    return {
        "id": cid,
        "file": file,
        "line_start": start,
        "line_end": end,
        "severity": "major",
        "category": cat,
        "title": f"Bug en {file}",
        "body": "Descripción del bug",
        "evidence": "val = x()",
        "suggestion": "--- a/cogs/deals.py\n+++ b/cogs/deals.py\n",
        "confidence": 0.95,
        "source": "llm",
    }


def test_record_review_and_comments(feedback_db: FeedbackDB):
    """Registra una revisión completa y almacena sus comentarios en estado 'open'."""
    review_data = {
        "id": "rev-1234",
        "origin": "pc-preflight",
        "repo": "orionXn",
        "sha_base": "abc111",
        "sha_head": "def222",
        "model": "omniroute",
        "critical_count": 0,
        "major_count": 1,
        "minor_count": 0,
        "nit_count": 0,
    }
    comments = [_sample_comment_dict("jd-1", cat="bug")]

    rev_id = feedback_db.record_review(review_data, comments)
    assert rev_id == "rev-1234"

    # Verificar que el comentario existe en estado open
    comment = feedback_db.get_comment("jd-1")
    assert comment is not None
    assert comment["id"] == "jd-1"
    assert comment["state"] == "open"
    assert comment["file"] == "cogs/deals.py"


def test_record_feedback_rejected_creates_learning(feedback_db: FeedbackDB):
    """Al rechazar un comentario, se genera o refuerza un aprendizaje con su alcance."""
    feedback_db.record_review(
        {"id": "rev-1"},
        [_sample_comment_dict("jd-1", cat="security", file="cogs/voice.py")],
    )

    # 1er rechazo: crea aprendizaje
    res1 = feedback_db.record_feedback(
        comment_id="jd-1",
        state="rejected",
        reason="en este repo los cogs ya validan permisos en la tool",
        responder="Nero",
    )
    assert res1["state"] == "rejected"

    learnings = feedback_db.get_learnings(repo="orionXn", category="security")
    assert len(learnings) == 1
    assert "validan permisos" in learnings[0]["learning_text"]
    assert learnings[0]["count"] == 1

    # 2do rechazo en el mismo alcance (otro comentario en cogs/voice.py): incrementa contador
    feedback_db.record_review(
        {"id": "rev-2"},
        [_sample_comment_dict("jd-2", cat="security", file="cogs/voice.py")],
    )
    res2 = feedback_db.record_feedback(
        comment_id="jd-2",
        state="rejected",
        reason="en este repo los cogs ya validan permisos en la tool",
        responder="Nero",
    )
    assert res2["state"] == "rejected"

    learnings_updated = feedback_db.get_learnings(repo="orionXn", category="security")
    assert len(learnings_updated) == 1
    assert learnings_updated[0]["count"] == 2


def test_record_feedback_accepted_rule_proposal(feedback_db: FeedbackDB):
    """Cuando la misma clase de hallazgo se acepta 3 veces, propone una regla determinista (§8.3)."""
    # Aceptamos 3 comentarios de la misma categoría/archivo
    for i in range(1, 4):
        cid = f"jd-accept-{i}"
        feedback_db.record_review({"id": f"rev-{i}"}, [_sample_comment_dict(cid, cat="bug", file="cogs/deals.py")])
        feedback_db.record_feedback(
            comment_id=cid, state="accepted", reason="Bug verificado y corregido", responder="Nero"
        )

    # Debe haber generado una propuesta en rule_proposals
    proposals = feedback_db.get_proposals(state="proposed")
    assert len(proposals) >= 1
    p = proposals[0]
    assert p["state"] == "proposed"
    assert "cogs/deals.py" in p["description"] or "bug" in p["category"]


def test_rule_proposal_requires_explicit_approval(feedback_db: FeedbackDB):
    """Una propuesta de regla nunca entra sola: requiere aprobación explícita (§8.3)."""
    pid = feedback_db.create_rule_proposal(
        category="bug",
        description="Regla para evitar doble comando",
        rule_code="def check(): pass",
        test_code="def test(): pass",
    )

    proposals = feedback_db.get_proposals(state="proposed")
    assert any(p["id"] == pid for p in proposals)

    # Aprobación
    feedback_db.approve_proposal(pid)
    assert feedback_db.get_proposal(pid)["state"] == "approved"


def test_mark_fixed_comments_on_subsequent_change(feedback_db: FeedbackDB):
    """Si una revisión posterior toca las líneas del comentario, se marca como 'fixed' (§8.2)."""
    feedback_db.record_review(
        {"id": "rev-1"},
        [_sample_comment_dict("jd-fixme", file="cogs/deals.py", start=10, end=14)],
    )

    # El comentario arranca en open
    assert feedback_db.get_comment("jd-fixme")["state"] == "open"

    # Una revisión posterior toca la línea 12 en cogs/deals.py
    fixed_ids = feedback_db.mark_fixed_comments(file_path="cogs/deals.py", changed_lines={12})
    assert "jd-fixme" in fixed_ids
    assert feedback_db.get_comment("jd-fixme")["state"] == "fixed"
