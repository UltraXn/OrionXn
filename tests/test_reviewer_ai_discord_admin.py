"""Tests para autorización administrativa en Discord feedback view (§8.2 y §10.1 de docs/judgment_day_ai_design.md).

Verifica:
1. ReviewFeedbackView importa y usa config.ADMIN_USER_IDS como predeterminado (no ID hardcodeado).
2. Manejo transparente de IDs administrativos como int o str.
3. Rechazo estricto de usuarios no autorizados (no administradores) en accept y reject.
4. Verificación de permisos en el modal RejectModal.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

import config
from reviewer.ai.discord_view import RejectModal, ReviewFeedbackView
from reviewer.ai.feedback import FeedbackDB


@pytest.fixture
def mock_db(tmp_path: Path) -> FeedbackDB:
    db = FeedbackDB(db_path=tmp_path / "test_discord_admin_fb.db")
    db.record_review(
        {"id": "rev-admin-1"},
        [
            {
                "id": "jd-admin-1",
                "file": "cogs/admin.py",
                "line_start": 20,
                "line_end": 25,
                "severity": "critical",
                "category": "security",
                "title": "Fallo crítico para prueba de admin",
                "body": "Detalle",
                "evidence": "run()",
            }
        ],
    )
    return db


@pytest.mark.asyncio
async def test_discord_view_uses_config_admin_ids_default(mock_db: FeedbackDB, monkeypatch):
    """ReviewFeedbackView debe usar config.ADMIN_USER_IDS por defecto cuando no se pasa admin_user_ids."""
    test_admin_id = 987654321012345678
    monkeypatch.setattr(config, "ADMIN_USER_IDS", [test_admin_id])

    view = ReviewFeedbackView(comment_id="jd-admin-1", feedback_db=mock_db)

    # Verificar que no usa el ID hardcodeado 713837905180885063
    assert 713837905180885063 not in view.admin_user_ids
    assert test_admin_id in view.admin_user_ids

    # Un usuario con test_admin_id puede interactuar
    inter = MagicMock()
    inter.user.id = test_admin_id
    inter.user.name = "AdminUser"
    inter.response.is_done.return_value = False
    inter.response.edit_message = AsyncMock()

    await view.accept_callback(inter)
    assert mock_db.get_comment("jd-admin-1")["state"] == "accepted"


@pytest.mark.asyncio
async def test_discord_view_supports_admin_id_as_int_and_str(mock_db: FeedbackDB):
    """Debe permitir interacción cuando ADMIN_USER_IDS contiene strings y interaction.user.id es int (o viceversa)."""
    target_id = 256492108041551873

    # Caso A: admin_user_ids configurado con string
    view_str = ReviewFeedbackView(
        comment_id="jd-admin-1",
        feedback_db=mock_db,
        admin_user_ids=[str(target_id)],
    )
    inter_int = MagicMock()
    inter_int.user.id = target_id  # int
    inter_int.user.name = "NeroInt"
    inter_int.response.is_done.return_value = False
    inter_int.response.edit_message = AsyncMock()

    await view_str.accept_callback(inter_int)
    assert inter_int.response.edit_message.called
    assert mock_db.get_comment("jd-admin-1")["state"] == "accepted"

    # Reset comentario
    mock_db.record_feedback("jd-admin-1", "open", "reset", "test")

    # Caso B: admin_user_ids configurado con int y interaction.user.id como str
    view_int = ReviewFeedbackView(
        comment_id="jd-admin-1",
        feedback_db=mock_db,
        admin_user_ids=[target_id],
    )
    inter_str = MagicMock()
    inter_str.user.id = str(target_id)  # str
    inter_str.user.name = "NeroStr"
    inter_str.response.is_done.return_value = False
    inter_str.response.edit_message = AsyncMock()

    await view_int.accept_callback(inter_str)
    assert inter_str.response.edit_message.called
    assert mock_db.get_comment("jd-admin-1")["state"] == "accepted"


@pytest.mark.asyncio
async def test_discord_view_rejects_unauthorized_user_in_both_callbacks(mock_db: FeedbackDB):
    """Usuarios que no están en admin_user_ids deben ser rechazados en accept_callback y reject_callback."""
    admin_id = 256492108041551873
    view = ReviewFeedbackView(
        comment_id="jd-admin-1",
        feedback_db=mock_db,
        admin_user_ids=[admin_id],
    )

    inter_non_admin = MagicMock()
    inter_non_admin.user.id = 111222333444  # No admin
    inter_non_admin.response.send_message = AsyncMock()
    inter_non_admin.response.send_modal = AsyncMock()

    # 1. Intento de accept
    await view.accept_callback(inter_non_admin)
    assert inter_non_admin.response.send_message.called
    assert "Solo Nero" in inter_non_admin.response.send_message.call_args[0][0]
    assert inter_non_admin.response.send_message.call_args[1].get("ephemeral") is True

    # 2. Intento de reject
    await view.reject_callback(inter_non_admin)
    assert inter_non_admin.response.send_message.call_count == 2
    assert not inter_non_admin.response.send_modal.called
    assert mock_db.get_comment("jd-admin-1")["state"] == "open"


@pytest.mark.asyncio
async def test_reject_modal_on_submit_enforces_admin(mock_db: FeedbackDB):
    """RejectModal.on_submit debe verificar pertenencia a admin_user_ids antes de aplicar cambios."""
    admin_id = 256492108041551873
    view = ReviewFeedbackView(
        comment_id="jd-admin-1",
        feedback_db=mock_db,
        admin_user_ids=[admin_id],
    )
    modal = RejectModal(comment_id="jd-admin-1", feedback_db=mock_db, parent_view=view)
    modal.reason_input = MagicMock()
    modal.reason_input.value = "Falso positivo confirmado"

    # Usuario no admin
    inter_attacker = MagicMock()
    inter_attacker.user.id = 999000111
    inter_attacker.user.name = "Attacker"
    inter_attacker.response.send_message = AsyncMock()
    inter_attacker.response.edit_message = AsyncMock()

    await modal.on_submit(inter_attacker)
    # Debe rechazar y no cambiar el estado
    assert inter_attacker.response.send_message.called
    assert mock_db.get_comment("jd-admin-1")["state"] == "open"

    # Usuario admin
    inter_admin = MagicMock()
    inter_admin.user.id = admin_id
    inter_admin.user.name = "Nero"
    inter_admin.response.edit_message = AsyncMock()

    await modal.on_submit(inter_admin)
    assert inter_admin.response.edit_message.called
    assert mock_db.get_comment("jd-admin-1")["state"] == "rejected"
