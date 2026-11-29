"""Tests de ciclo de vida, ejecución no bloqueante, ventana horaria y recuperación de semillas de curiosidad."""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from initiative.curiosity import (
    enqueue_curiosity,
    get_pending_curiosity,
    init_curiosity_table,
    list_curiosities,
    mark_curiosity_status,
    reset_stuck_curiosities,
)
from initiative.engine import Initiative, Settings
from initiative.heartbeat import HeartbeatResult
from initiative.store import InitiativeStore
from reminders.timeparse import local_tz

TZ = local_tz()


@pytest.fixture(autouse=True)
def _isolate_vault_and_collectors(monkeypatch, tmp_path: Path):
    """Evita escaneos lentos sobre el Vault real o colectores externos durante tests de ciclo de vida."""
    import config
    from initiative import signals
    from reminders import sla

    fake_vault = tmp_path / "Vault"
    fake_vault.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(config, "VAULT_DIR", fake_vault)
    monkeypatch.setattr(sla, "vault_dir", lambda: fake_vault)
    monkeypatch.setattr(signals, "vault_signals", lambda _now: [])
    monkeypatch.setattr(signals, "COLLECTORS", [signals.sla_signals, signals.vault_signals])


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=TZ)


class MockBot:
    def __init__(self):
        self.sent = []

    async def send(self, text: str) -> bool:
        self.sent.append(text)
        return True


@pytest.fixture
def temp_db(tmp_path: Path) -> Path:
    db_file = tmp_path / "hermes_curiosity_test.db"
    init_curiosity_table(db_file)
    return db_file


@pytest.fixture
def store(tmp_path: Path) -> InitiativeStore:
    return InitiativeStore(tmp_path / "initiative_test.db")


@pytest.mark.asyncio
async def test_curiosity_launches_as_background_task_non_blocking(store: InitiativeStore):
    """La investigación de curiosidad se lanza como tarea asyncio no bloqueante y guarda referencia."""
    bot = MockBot()
    hb_mock = MagicMock()
    hb_mock.evaluate.return_value = HeartbeatResult(
        status="HEARTBEAT_OK",
        salience=10,
        should_notify_discord=False,
        should_investigate_curiosity=True,
        pending_curiosities=1,
    )

    started_event = asyncio.Event()
    finish_event = asyncio.Event()

    async def slow_process_next():
        started_event.set()
        await finish_event.wait()
        return 1

    worker_mock = MagicMock()
    worker_mock.process_next = slow_process_next

    s = Settings(quiet=(23, 8), morning_hour=9, evening_hour=21, min_gap_min=45)
    ini = Initiative(
        bot.send,
        store=store,
        creator_id=1,
        settings=s,
        heartbeat_engine=hb_mock,
        curiosity_worker=worker_mock,
    )

    # Ejecutar tick a las 14:00 (dentro de la ventana 11-19)
    tick_task = asyncio.create_task(ini.tick(at(6, 14, 0)))

    # tick() debe retornar casi de inmediato sin esperar que finish_event se active
    result = await asyncio.wait_for(tick_task, timeout=1.0)
    assert result != "heartbeat_alert"

    # Verificar que la tarea fue iniciada y la referencia está almacenada en _curiosity_task
    assert ini._curiosity_task is not None
    assert isinstance(ini._curiosity_task, asyncio.Task)
    assert not ini._curiosity_task.done()

    # Si se dispara otro tick mientras la tarea está corriendo, no debe lanzar otra concurrente
    current_task = ini._curiosity_task
    await ini.tick(at(6, 14, 5))
    assert ini._curiosity_task is current_task

    # Permitir que la tarea termine limpiamente
    finish_event.set()
    await ini._curiosity_task
    assert ini._curiosity_task.done()


@pytest.mark.asyncio
async def test_curiosity_time_window_restrictions(store: InitiativeStore):
    """La curiosidad solo debe dispararse si la hora actual está dentro de [11:00, 19:00)."""
    bot = MockBot()
    hb_mock = MagicMock()
    hb_mock.evaluate.return_value = HeartbeatResult(
        status="HEARTBEAT_OK",
        salience=10,
        should_notify_discord=False,
        should_investigate_curiosity=True,
        pending_curiosities=1,
    )

    worker_mock = AsyncMock()
    worker_mock.process_next.return_value = 1

    s = Settings(quiet=(23, 8), morning_hour=9, evening_hour=21, min_gap_min=45)
    ini = Initiative(
        bot.send,
        store=store,
        creator_id=1,
        settings=s,
        heartbeat_engine=hb_mock,
        curiosity_worker=worker_mock,
    )

    # 1. A las 10:00 (fuera de ventana 11:00-19:00) -> NO dispara
    await ini.tick(at(6, 10, 0))
    assert ini._curiosity_task is None
    assert not worker_mock.process_next.called

    # 2. A las 19:00 (límite superior exclusivo) -> NO dispara
    await ini.tick(at(6, 19, 0))
    assert ini._curiosity_task is None
    assert not worker_mock.process_next.called

    # 3. A las 20:30 (fuera de ventana) -> NO dispara
    await ini.tick(at(6, 20, 30))
    assert ini._curiosity_task is None
    assert not worker_mock.process_next.called

    # 4. A las 11:00 (límite inferior inclusivo) -> SÍ dispara
    await ini.tick(at(6, 11, 0))
    assert ini._curiosity_task is not None
    await ini._curiosity_task
    assert worker_mock.process_next.call_count == 1

    # 5. A las 18:59 (dentro de ventana) -> SÍ dispara
    await ini.tick(at(6, 18, 59))
    assert ini._curiosity_task is not None
    await ini._curiosity_task
    assert worker_mock.process_next.call_count == 2


def test_stuck_investigating_seeds_reset_to_pending(temp_db: Path):
    """Semillas en 'investigating' por más de 2 horas vuelven automáticamente a 'pending'."""
    now_utc = datetime.now(timezone.utc)

    # Semilla 1: investigating hace 3 horas (debe volver a pending)
    item_id_1 = enqueue_curiosity("SSM Mamba vs Transformer", priority=5, db_path=temp_db)
    mark_curiosity_status(item_id_1, "investigating", db_path=temp_db)

    # Forzar investigated_at hace 3 horas
    three_hours_ago = (now_utc - timedelta(hours=3)).isoformat()
    with sqlite3.connect(str(temp_db)) as conn:
        conn.execute(
            "UPDATE curiosity_queue SET investigated_at = ? WHERE id = ?",
            (three_hours_ago, item_id_1),
        )

    # Semilla 2: investigating hace 30 minutos (sigue en investigating)
    item_id_2 = enqueue_curiosity("GPUI on Windows", priority=3, db_path=temp_db)
    mark_curiosity_status(item_id_2, "investigating", db_path=temp_db)
    thirty_min_ago = (now_utc - timedelta(minutes=30)).isoformat()
    with sqlite3.connect(str(temp_db)) as conn:
        conn.execute(
            "UPDATE curiosity_queue SET investigated_at = ? WHERE id = ?",
            (thirty_min_ago, item_id_2),
        )

    # Semilla 3: investigating hace 2 horas y 5 minutos (debe volver a pending)
    item_id_3 = enqueue_curiosity("AudioWorklet Latency", priority=4, db_path=temp_db)
    mark_curiosity_status(item_id_3, "investigating", db_path=temp_db)
    two_hours_five_min_ago = (now_utc - timedelta(hours=2, minutes=5)).isoformat()
    with sqlite3.connect(str(temp_db)) as conn:
        conn.execute(
            "UPDATE curiosity_queue SET investigated_at = ? WHERE id = ?",
            (two_hours_five_min_ago, item_id_3),
        )

    # Ejecutar reset_stuck_curiosities
    recovered = reset_stuck_curiosities(timeout_seconds=7200, db_path=temp_db)
    assert recovered == 2

    # Verificar estados
    items = {it["id"]: it for it in list_curiosities(db_path=temp_db)}
    assert items[item_id_1]["status"] == "pending"
    assert items[item_id_2]["status"] == "investigating"
    assert items[item_id_3]["status"] == "pending"

    # get_pending_curiosity debe recuperar las semillas devueltas a pending
    pending = get_pending_curiosity(limit=10, db_path=temp_db)
    pending_ids = [p["id"] for p in pending]
    assert item_id_1 in pending_ids
    assert item_id_3 in pending_ids
    assert item_id_2 not in pending_ids


def test_stuck_seed_with_created_at_fallback_resets(temp_db: Path):
    """Si investigated_at es NULL pero created_at tiene más de 2 horas en investigating, vuelve a pending."""
    now_utc = datetime.now(timezone.utc)
    item_id = enqueue_curiosity("Fallback Timestamp Topic", priority=1, db_path=temp_db)

    # Simular estado investigating sin investigated_at pero created_at viejo (ej. crash justo antes de actualizar investigated_at)
    old_created = (now_utc - timedelta(hours=2, minutes=30)).isoformat()
    with sqlite3.connect(str(temp_db)) as conn:
        conn.execute(
            "UPDATE curiosity_queue SET status = 'investigating', investigated_at = NULL, created_at = ? WHERE id = ?",
            (old_created, item_id),
        )

    # Al llamar get_pending_curiosity, debe auto-reclamar la semilla atascada
    pending = get_pending_curiosity(limit=10, db_path=temp_db)
    assert any(p["id"] == item_id and p["status"] == "pending" for p in pending)


@pytest.mark.asyncio
async def test_curiosity_background_task_handles_exceptions_gracefully(store: InitiativeStore):
    """Una excepción dentro de la tarea background no genera unhandled task exceptions ni detiene el engine."""
    bot = MockBot()
    hb_mock = MagicMock()
    hb_mock.evaluate.return_value = HeartbeatResult(
        status="HEARTBEAT_OK",
        salience=10,
        should_notify_discord=False,
        should_investigate_curiosity=True,
        pending_curiosities=1,
    )

    worker_mock = MagicMock()
    worker_mock.process_next = AsyncMock(side_effect=RuntimeError("Research API simulated network down"))

    s = Settings(quiet=(23, 8), morning_hour=9, evening_hour=21, min_gap_min=45)
    ini = Initiative(
        bot.send,
        store=store,
        creator_id=1,
        settings=s,
        heartbeat_engine=hb_mock,
        curiosity_worker=worker_mock,
    )

    # Tick dentro de la ventana horaria
    await ini.tick(at(6, 12, 0))
    assert ini._curiosity_task is not None

    # Esperar que la tarea termine: no debe propagar la excepción al llamador
    await ini._curiosity_task
    assert ini._curiosity_task.done()
    # ini debe poder continuar operando en el siguiente tick sin romperse
    res = await ini.tick(at(6, 12, 10))
    assert res in ("nothing", "gap")
