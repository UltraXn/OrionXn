"""Tests para los endpoints REST de revisión en cogs/api.py (§8.1 y §11 de docs/judgment_day_ai_design.md).

Prueba:
1. Autenticación estricta con ORION_REVIEW_TOKEN:
   - Token ausente o incorrecto devuelve 401 Unauthorized (hmac.compare_digest).
   - Token válido permite el acceso.
2. POST /api/review/ingest:
   - Guarda la revisión y sus comentarios en data/judgment_review.db.
   - Devuelve 201 Created con el review_id.
3. GET /api/review/learnings:
   - Devuelve la lista de aprendizajes acumulados según el repo/categoría.
4. POST /api/review/feedback:
   - Actualiza el estado de un comentario y registra el aprendizaje correspondiente.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import web

from reviewer.ai.feedback import FeedbackDB


@pytest.fixture
def mock_feedback_db(tmp_path: Path) -> FeedbackDB:
    return FeedbackDB(db_path=tmp_path / "test_api_review.db")


def test_review_auth_verification():
    """Verifica la lógica de autenticación en tiempo constante con ORION_REVIEW_TOKEN."""
    from reviewer.ai.feedback import verify_review_token

    expected = "super-secret-token-42"
    with patch.dict(os.environ, {"ORION_REVIEW_TOKEN": expected}):
        # Correcto
        assert verify_review_token(expected) is True
        # Incorrecto
        assert verify_review_token("wrong-token") is False
        # Vacío
        assert verify_review_token("") is False


@pytest.mark.asyncio
async def test_api_review_ingest_and_learnings_flow(mock_feedback_db: FeedbackDB):
    """Prueba el ciclo de ingesta de revisión y consulta de aprendizajes vía endpoints aiohttp."""
    from aiohttp.test_utils import make_mocked_request

    from reviewer.ai.api_routes import create_review_routes

    expected_token = "test-token-xyz"
    app = web.Application()
    routes = create_review_routes(db=mock_feedback_db, expected_token=expected_token)
    app.add_routes(routes)

    # 1. POST sin token -> 401
    req_no_auth = make_mocked_request("POST", "/api/review/ingest", headers={})
    resp_no_auth = await routes[0].handler(req_no_auth)
    assert resp_no_auth.status == 401

    # 2. POST con token válido -> 201
    payload = {
        "review": {
            "id": "rev-api-1",
            "repo": "orionXn",
            "model": "omniroute",
        },
        "comments": [
            {
                "id": "jd-api-1",
                "file": "cogs/deals.py",
                "line_start": 5,
                "line_end": 6,
                "severity": "major",
                "category": "bug",
                "title": "Bug de prueba",
                "body": "Detalle",
                "evidence": "cmd()",
                "confidence": 0.9,
            }
        ],
    }
    req_valid = make_mocked_request(
        "POST",
        "/api/review/ingest",
        headers={"X-Orion-Review-Token": expected_token},
    )
    req_valid.json = AsyncMock(return_value=payload)
    resp_valid = await routes[0].handler(req_valid)
    assert resp_valid.status == 201
    data = json.loads(resp_valid.body)
    assert data["review_id"] == "rev-api-1"

    # 3. POST /api/review/feedback rechazando comentario -> 200 y crea aprendizaje
    fb_payload = {
        "comment_id": "jd-api-1",
        "state": "rejected",
        "reason": "Comportamiento esperado en deals",
        "responder": "Nero",
    }
    req_fb = make_mocked_request(
        "POST",
        "/api/review/feedback",
        headers={"X-Orion-Review-Token": expected_token},
    )
    req_fb.json = AsyncMock(return_value=fb_payload)
    resp_fb = await routes[2].handler(req_fb)
    assert resp_fb.status == 200

    # 4. GET /api/review/learnings -> 200 con el aprendizaje registrado
    req_learn = make_mocked_request(
        "GET",
        "/api/review/learnings?repo=orionXn",
        headers={"X-Orion-Review-Token": expected_token},
    )
    resp_learn = await routes[1].handler(req_learn)
    assert resp_learn.status == 200
    learnings_data = json.loads(resp_learn.body)
    assert len(learnings_data["learnings"]) == 1
    assert "esperado en deals" in learnings_data["learnings"][0]["learning_text"]
