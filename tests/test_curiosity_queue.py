"""Tests para la cola de curiosidad cognitiva (curiosity_queue en SQLite)."""

import sqlite3
from pathlib import Path

import pytest

from initiative.curiosity import (
    enqueue_curiosity,
    get_pending_curiosity,
    init_curiosity_table,
    list_curiosities,
    mark_curiosity_status,
)


@pytest.fixture
def temp_db(tmp_path: Path) -> Path:
    db_file = tmp_path / "hermes_test.db"
    init_curiosity_table(db_file)
    return db_file


def test_init_curiosity_table(temp_db: Path):
    with sqlite3.connect(str(temp_db), timeout=30.0) as conn:
        cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='curiosity_queue'")
        assert cursor.fetchone() is not None


def test_enqueue_and_get_pending_curiosity(temp_db: Path):
    item_id_1 = enqueue_curiosity(
        topic="Mamba State Space Models vs Transformers",
        context="Nero preguntó si vale la pena reemplazar LLaMA con arquitecturas SSM para inferencia local",
        extracted_from_msg_id="123456789",
        priority=2,
        db_path=temp_db,
    )
    item_id_2 = enqueue_curiosity(
        topic="Rust GPUI Framework Architecture",
        context="Diseño de cliente de escritorio sin Electron",
        extracted_from_msg_id="123456790",
        priority=5,
        db_path=temp_db,
    )
    assert item_id_1 > 0
    assert item_id_2 > 0

    # Prioridad 5 debe salir antes que prioridad 2
    pending = get_pending_curiosity(limit=1, db_path=temp_db)
    assert len(pending) == 1
    assert pending[0]["id"] == item_id_2
    assert pending[0]["topic"] == "Rust GPUI Framework Architecture"
    assert pending[0]["priority"] == 5
    assert pending[0]["status"] == "pending"


def test_mark_curiosity_status(temp_db: Path):
    item_id = enqueue_curiosity(
        topic="DirectX 12 vs Vulkan on Windows with GPUI",
        context="Rendimiento en RTX 3080 Ti",
        priority=1,
        db_path=temp_db,
    )

    mark_curiosity_status(
        item_id,
        status="investigated",
        obsidian_note_path="Vault/20-Conocimiento/Investigaciones/2026-11-06 - GPUI DirectX12.md",
        db_path=temp_db,
    )

    pending = get_pending_curiosity(limit=10, db_path=temp_db)
    assert len(pending) == 0

    all_items = list_curiosities(status="investigated", db_path=temp_db)
    assert len(all_items) == 1
    assert all_items[0]["status"] == "investigated"
    assert "GPUI DirectX12" in all_items[0]["obsidian_note_path"]
    assert all_items[0]["investigated_at"] is not None


def test_enqueue_empty_topic_rejected(temp_db: Path):
    with pytest.raises(ValueError):
        enqueue_curiosity("", context="Sin tema", db_path=temp_db)
