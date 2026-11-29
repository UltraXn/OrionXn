"""Tests para los componentes de Discord UI y CLI feedback (§8.2 y §10.1 de docs/judgment_day_ai_design.md).

Prueba:
1. ReviewFeedbackView:
   - Usuario no administrador es rechazado con mensaje de permiso denegado.
   - Nero (ADMIN_USER_IDS) puede aceptar el hallazgo y actualizar el comentario.
   - Rechazo abre modal o registra el motivo en la base de datos de feedback.
2. Subcomando CLI `judgment_day.py feedback`:
   - Permite enviar feedback por terminal.
   - Si OCI está caído, encola el feedback en el outbox local.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from reviewer.ai.discord_view import ReviewFeedbackView
from reviewer.ai.feedback import FeedbackDB


@pytest.fixture
def mock_db(tmp_path: Path) -> FeedbackDB:
    db = FeedbackDB(db_path=tmp_path / "test_discord_fb.db")
    db.record_review(
        {"id": "rev-disc-1"},
        [
            {
                "id": "jd-disc-1",
                "file": "cogs/deals.py",
                "line_start": 10,
                "line_end": 12,
                "severity": "major",
                "category": "bug",
                "title": "Bug de prueba para Discord",
                "body": "Detalle",
                "evidence": "cmd()",
            }
        ],
    )
    return db


@pytest.mark.asyncio
async def test_discord_view_admin_permission_check(mock_db: FeedbackDB):
    """Solo Nero (ADMIN_USER_IDS) puede interactuar con los botones de feedback."""
    admin_id = 713837905180885063
    view = ReviewFeedbackView(comment_id="jd-disc-1", feedback_db=mock_db, admin_user_ids=[admin_id])

    # 1. Usuario ajeno
    inter_stranger = MagicMock()
    inter_stranger.user.id = 999999999
    inter_stranger.response.send_message = AsyncMock()

    await view.accept_callback(inter_stranger)
    assert inter_stranger.response.send_message.called
    assert "Solo Nero" in inter_stranger.response.send_message.call_args[0][0]
    # El comentario sigue en open
    assert mock_db.get_comment("jd-disc-1")["state"] == "open"

    # 2. Nero interactúa
    inter_admin = MagicMock()
    inter_admin.user.id = admin_id
    inter_admin.user.name = "Nero"
    inter_admin.response.is_done.return_value = False
    inter_admin.response.edit_message = AsyncMock()
    inter_admin.followup.send = AsyncMock()

    await view.accept_callback(inter_admin)
    assert mock_db.get_comment("jd-disc-1")["state"] == "accepted"
    assert inter_admin.response.edit_message.called


def test_cli_feedback_command_submits_or_enqueues(tmp_path: Path, monkeypatch, capsys):
    """El CLI `judgment_day.py feedback <id> accept|reject` encola en outbox si OCI está desconectado."""
    import scripts.judgment_day as jd

    outbox_dir = tmp_path / "outbox"
    outbox_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr("sys.argv", ["judgment_day.py", "feedback", "jd-offline", "reject", "motivo de prueba"])

    with patch("reviewer.ai.outbox._get_outbox_dir", return_value=outbox_dir):
        # Simula error de conexión a OCI
        with patch("urllib.request.urlopen", side_effect=Exception("Connection refused")):
            with pytest.raises(SystemExit) as exc_info:
                jd.main()
            assert exc_info.value.code == 0

        # Debe haberse guardado en el outbox
        files = list(outbox_dir.glob("outbox_*.json"))
        assert len(files) == 1
        data = json.loads(files[0].read_text(encoding="utf-8"))
        assert data["comment_id"] == "jd-offline"
        assert data["state"] == "rejected"
        assert data["reason"] == "motivo de prueba"
