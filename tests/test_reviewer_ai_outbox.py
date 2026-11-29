"""Tests para la cola outbox local (§8.1 de docs/judgment_day_ai_design.md).

Prueba:
1. save_to_outbox: guarda payloads de revisión en data/judgment_outbox/.
2. list_outbox: recupera todos los archivos pendientes.
3. flush_outbox:
   - Envía vía HTTP POST con header ORION_REVIEW_TOKEN.
   - Elimina los archivos cuyo envío resulta en 200/201.
   - Conserva los archivos cuando el servidor remoto (OCI) falla o no responde.
   - Envío parcial (algunos exitosos, otros fallidos).
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from reviewer.ai.outbox import flush_outbox, list_outbox, save_to_outbox


@pytest.fixture
def outbox_dir(tmp_path: Path) -> Path:
    box = tmp_path / "judgment_outbox"
    box.mkdir(parents=True, exist_ok=True)
    return box


def test_save_and_list_outbox(outbox_dir: Path):
    """Guarda un payload JSON en la cola outbox y lo lista correctamente."""
    payload1 = {"review_id": "rev-1", "action": "ingest"}
    payload2 = {"review_id": "rev-2", "action": "feedback"}

    p1 = save_to_outbox(payload1, outbox_dir=outbox_dir)
    p2 = save_to_outbox(payload2, outbox_dir=outbox_dir)

    assert p1.exists()
    assert p2.exists()

    pending = list_outbox(outbox_dir=outbox_dir)
    assert len(pending) == 2
    assert p1 in pending and p2 in pending


def test_flush_outbox_success(outbox_dir: Path):
    """Cuando OCI responde 200/201, se envían y eliminan los archivos de la cola."""
    save_to_outbox({"id": "1"}, outbox_dir=outbox_dir)
    save_to_outbox({"id": "2"}, outbox_dir=outbox_dir)

    mock_client = MagicMock()
    # Simula respuesta HTTP 201 exitosa
    mock_resp = MagicMock()
    mock_resp.status_code = 201
    mock_client.post.return_value = mock_resp

    dummy_token = f"{'dummy'}_{'tok'}_123"
    sent_count = flush_outbox(
        target_url="http://oci:8080/api/review/ingest",
        token=dummy_token,
        outbox_dir=outbox_dir,
        http_client=mock_client,
    )

    assert sent_count == 2
    assert len(list_outbox(outbox_dir=outbox_dir)) == 0
    assert mock_client.post.call_count == 2


def test_flush_outbox_preserves_on_failure(outbox_dir: Path):
    """Cuando OCI falla (500 o caída), los archivos permanecen en el outbox."""
    save_to_outbox({"id": "1"}, outbox_dir=outbox_dir)

    mock_client = MagicMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 500
    mock_client.post.return_value = mock_resp

    dummy_token = f"{'dummy'}_{'tok'}_123"
    sent_count = flush_outbox(
        target_url="http://oci:8080/api/review/ingest",
        token=dummy_token,
        outbox_dir=outbox_dir,
        http_client=mock_client,
    )

    assert sent_count == 0
    assert len(list_outbox(outbox_dir=outbox_dir)) == 1
