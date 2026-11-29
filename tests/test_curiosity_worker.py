"""Tests para el worker de investigación silenciosa en segundo plano (CuriosityWorker)."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from initiative.curiosity import enqueue_curiosity, get_pending_curiosity
from initiative.curiosity_worker import CuriosityWorker


@pytest.fixture
def temp_environment(tmp_path: Path):
    db_file = tmp_path / "hermes_test.db"
    vault_dir = tmp_path / "Vault"
    vault_dir.mkdir(parents=True, exist_ok=True)
    return db_file, vault_dir


@pytest.mark.asyncio
async def test_curiosity_worker_investigates_silently_and_saves_note(temp_environment):
    db_file, vault_dir = temp_environment

    # 1. Encolar una duda técnica
    enqueue_curiosity(
        topic="Architecture of Memory-Mapped IO in Rust",
        context="Optimización de lecturas de telemetría sin syscalls excesivas",
        extracted_from_msg_id="999888777",
        priority=3,
        db_path=db_file,
    )

    # Mock de investigación
    async def fake_research(question: str, context: str) -> str:
        return (
            "## Síntesis Técnica\n"
            "El uso de memmap2 en Rust permite mapear páginas de memoria virtual directamente a buffers...\n\n"
            "### Trade-offs\n"
            "- Ventaja: Cero copias en userspace.\n"
            "- Riesgo: SIGBUS en caso de truncado concurrente del archivo."
        )

    worker = CuriosityWorker(
        research_fn=fake_research,
        vault_dir=vault_dir,
        db_path=db_file,
    )

    # 2. Ejecutar pasada del worker
    processed_count = await worker.process_next()
    assert processed_count == 1

    # 3. Verificar que ya no está pending
    pending = get_pending_curiosity(limit=10, db_path=db_file)
    assert len(pending) == 0

    # 4. Verificar nota en Vault/20-Conocimiento/Investigaciones
    notes = list((vault_dir / "20-Conocimiento" / "Investigaciones").glob("*.md"))
    assert len(notes) == 1
    note_content = notes[0].read_text(encoding="utf-8")
    assert "tipo: investigacion_curiosidad" in note_content
    assert "Architecture of Memory-Mapped IO in Rust" in note_content
    assert "memmap2 en Rust" in note_content
    assert "tags: [curiosidad, investigacion, orion]" in note_content


@pytest.mark.asyncio
async def test_curiosity_worker_idle_when_empty(temp_environment):
    db_file, vault_dir = temp_environment
    worker = CuriosityWorker(
        research_fn=AsyncMock(),
        vault_dir=vault_dir,
        db_path=db_file,
    )

    processed_count = await worker.process_next()
    assert processed_count == 0
