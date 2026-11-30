"""
Tests unitarios y de integración para desktop_hud.py y GET /api/desktop/hud.
Verifica:
1. Esquema del payload agregado (mood, hardware, recent_tools, timestamp).
2. Normalización de telemetría de hardware y disparo estricto de power_cap_alert a >= 270.0W.
3. Búsqueda y límite seguro (máx. 30) de herramientas recientes en telemetría SQLite sin inyección SQL.
4. Resiliencia de MoodEngine ante base de datos bloqueada o inexistente.
5. Endpoint GET /api/desktop/hud protegido por _check_auth (401 sin auth, 200 con Bearer token).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from aiohttp.test_utils import make_mocked_request

import config
import desktop_hud
from cogs.api import ApiGateway


@pytest.fixture
def temp_telemetry_db(tmp_path: Path) -> Path:
    db_file = tmp_path / "test_telemetry.db"
    conn = sqlite3.connect(str(db_file), timeout=30.0)
    conn.execute("""
        CREATE TABLE spans (
            span_id TEXT PRIMARY KEY,
            trace_id TEXT NOT NULL,
            parent_id TEXT,
            node TEXT,
            caller TEXT,
            kind TEXT,
            name TEXT,
            status TEXT,
            ts TEXT,
            duration_ms REAL,
            error_type TEXT,
            error_msg TEXT,
            attrs TEXT,
            forwarded INTEGER DEFAULT 0
        )
    """)
    for i in range(40):
        kind = "tool" if i % 2 == 0 else "turn"
        conn.execute(
            """
            INSERT INTO spans (span_id, trace_id, parent_id, node, caller, kind, name, status, ts, duration_ms, error_type, error_msg, attrs)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"span_{i}",
                "trace_1",
                None,
                "AGY-IDE",
                "discord",
                kind,
                f"tool_{i}",
                "ok",
                f"2026-11-13T00:00:{i:02d}.000Z",
                12.5,
                None,
                None,
                json.dumps({"arg": i}),
            ),
        )
    conn.commit()
    conn.close()
    return db_file


def test_build_desktop_hud_payload_schema(temp_telemetry_db: Path):
    sample_telemetry = {
        "gpu": "NVIDIA GeForce RTX 3080 Ti",
        "temperature_c": 64,
        "power_draw_w": 210.5,
        "utilization_pct": 72,
        "vram_used_mb": 6144,
        "vram_total_mb": 12288,
    }
    payload = desktop_hud.build_desktop_hud_payload(
        latest_agy_telemetry=sample_telemetry,
        telemetry_db_path=temp_telemetry_db,
    )

    assert "mood" in payload
    assert "hardware" in payload
    assert "recent_tools" in payload
    assert "timestamp" in payload

    # Mood structure
    mood = payload["mood"]
    for key in ("current_mood", "emoji", "energy", "patience", "sarcasm", "last_interaction_ts", "manual_override"):
        assert key in mood

    # Hardware structure
    hw = payload["hardware"]
    assert hw["temperature_c"] == 64
    assert hw["power_draw_w"] == 210.5
    assert hw["psu_safe_cap_w"] == 270.0
    assert hw["power_cap_alert"] is False
    assert hw["vram_used_mb"] == 6144
    assert hw["vram_total_mb"] == 12288
    assert hw["utilization_pct"] == 72
    assert hw["status"] == "nominal"

    # Recent tools structure (limited to 30, only kind='tool')
    tools = payload["recent_tools"]
    assert isinstance(tools, list)
    assert len(tools) <= 30
    assert len(tools) == 20  # 40 spans total, exactly 20 have kind='tool'
    assert tools[0]["name"] == "tool_38"  # ORDER BY ts DESC
    assert tools[0]["attrs"] == {"arg": 38}


def test_hardware_normalization_and_power_cap_alert():
    # Caso 1: Por debajo de 270W -> Nominal
    sub_cap = {
        "gpu": "NVIDIA GeForce RTX 3080 Ti",
        "temperature_c": 70,
        "power_draw_w": 269.9,
        "utilization_pct": 98,
        "vram_used_mb": 10000,
        "vram_total_mb": 12288,
    }
    res_sub = desktop_hud.normalize_hardware_telemetry(sub_cap)
    assert res_sub["power_cap_alert"] is False
    assert res_sub["status"] == "nominal"
    assert res_sub["psu_safe_cap_w"] == 270.0

    # Caso 2: Exactamente o por encima de 270W -> power_cap_alert estricto
    at_cap = {
        "gpu": "NVIDIA GeForce RTX 3080 Ti",
        "temperature_c": 82,
        "power_draw_w": 270.0,
        "utilization_pct": 100,
        "vram_used_mb": 11500,
        "vram_total_mb": 12288,
    }
    res_cap = desktop_hud.normalize_hardware_telemetry(at_cap)
    assert res_cap["power_cap_alert"] is True
    assert res_cap["status"] == "power_cap_alert"

    # Caso 3: Fallback a default_hardware_telemetry cuando no hay GPU fields
    empty_telemetry = {}
    with patch(
        "desktop_hud.default_hardware_telemetry",
        return_value={
            "gpu": "NVIDIA GeForce RTX 3080 Ti",
            "temperature_c": 55,
            "power_draw_w": 120.0,
            "utilization_pct": 30,
            "vram_used_mb": 2048,
            "vram_total_mb": 12288,
            "status": "nominal",
        },
    ):
        res_default = desktop_hud.normalize_hardware_telemetry(empty_telemetry)
        assert res_default["temperature_c"] == 55
        assert res_default["power_draw_w"] == 120.0
        assert res_default["power_cap_alert"] is False


def test_recent_tools_missing_or_corrupt_db(tmp_path: Path):
    non_existent = tmp_path / "does_not_exist.db"
    tools = desktop_hud.get_recent_tools(db_path=non_existent, limit=30)
    assert tools == []

    # Archivo vacío o corrupto
    empty_file = tmp_path / "corrupt.db"
    empty_file.write_text("corrupted content", encoding="utf-8")
    tools_corrupt = desktop_hud.get_recent_tools(db_path=empty_file, limit=30)
    assert tools_corrupt == []


def test_mood_resilience_on_locked_or_missing_db(tmp_path: Path):
    invalid_db = tmp_path / "invalid_hermes.db"
    # No debe lanzar excepción, debe retornar estado por defecto
    mood_state = desktop_hud.get_safe_mood_state(hermes_db_path=invalid_db)
    assert mood_state["current_mood"] in ("CHILL", "FOCUS", "SARCASTIC", "EXHAUSTED", "SENTINEL", "CREATIVE", "SUPPORT")
    assert 0.0 <= mood_state["energy"] <= 1.0


@pytest.mark.asyncio
async def test_api_desktop_hud_unauthorized(monkeypatch):
    cog = ApiGateway(MagicMock())
    monkeypatch.setattr(config, "DEADMAN_SECRET_KEY", "fake_secret_token_123")
    monkeypatch.setenv("DEADMAN_SECRET_KEY", "fake_secret_token_123")

    req_no_auth = make_mocked_request("GET", "/api/desktop/hud", headers={})
    resp = await cog.handle_desktop_hud(req_no_auth)
    assert resp.status == 401
    body = json.loads(resp.body)
    assert body.get("error") == "Unauthorized"


@pytest.mark.asyncio
async def test_api_desktop_hud_authorized(monkeypatch, temp_telemetry_db: Path):
    cog = ApiGateway(MagicMock())
    test_key = "fake_hud_secret_token_2026"
    monkeypatch.setattr(config, "DEADMAN_SECRET_KEY", test_key)
    monkeypatch.setenv("DEADMAN_SECRET_KEY", test_key)

    cog.latest_agy_telemetry = {
        "gpu": "NVIDIA GeForce RTX 3080 Ti",
        "temperature_c": 62,
        "power_draw_w": 230.0,
        "utilization_pct": 50,
        "vram_used_mb": 4096,
        "vram_total_mb": 12288,
    }

    with patch("telemetry._default_db_path", return_value=temp_telemetry_db):
        req = make_mocked_request("GET", "/api/desktop/hud", headers={"Authorization": f"Bearer {test_key}"})
        resp = await cog.handle_desktop_hud(req)
        assert resp.status == 200
        data = json.loads(resp.body)
        assert data["hardware"]["temperature_c"] == 62
        assert data["hardware"]["power_draw_w"] == 230.0
        assert data["hardware"]["power_cap_alert"] is False
        assert "mood" in data
        assert "recent_tools" in data
        assert isinstance(data["recent_tools"], list)


def test_coding_harness_telemetry_in_desktop_hud(temp_telemetry_db: Path):
    """Verifica que los eventos de jobs y verificaciones concéntricas de Coding Harness aparezcan en recent_tools del HUD."""
    conn = sqlite3.connect(str(temp_telemetry_db))
    conn.execute(
        """
        INSERT INTO spans (span_id, trace_id, parent_id, node, caller, kind, name, status, ts, duration_ms, error_type, error_msg, attrs)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "span_harness_job_1",
            "trace_harness_1",
            None,
            "AGY-IDE",
            "coding_harness",
            "tool",
            "coding_harness",
            "ok",
            "2026-11-18T22:00:00.000Z",
            1540.2,
            None,
            None,
            json.dumps(
                {
                    "job_id": "job_abc123",
                    "goal": "Add VT mode banner",
                    "backend": "native",
                    "status": "completed",
                    "commit_sha": "2e7cede",
                }
            ),
        ),
    )
    conn.execute(
        """
        INSERT INTO spans (span_id, trace_id, parent_id, node, caller, kind, name, status, ts, duration_ms, error_type, error_msg, attrs)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "span_harness_verifier_1",
            "trace_harness_1",
            "span_harness_job_1",
            "AGY-IDE",
            "coding_harness",
            "tool",
            "coding_verifier",
            "ok",
            "2026-11-18T22:00:01.000Z",
            320.5,
            None,
            None,
            json.dumps({"task_id": "job_abc123", "passed": True, "judgment_day": "PASS", "checks_count": 4}),
        ),
    )
    conn.commit()
    conn.close()

    tools = desktop_hud.get_recent_tools(db_path=temp_telemetry_db, limit=30)
    names = [t["name"] for t in tools]
    assert "coding_harness" in names
    assert "coding_verifier" in names

    verifier_entry = next(t for t in tools if t["name"] == "coding_verifier")
    assert verifier_entry["status"] == "ok"
    assert verifier_entry["attrs"]["passed"] is True
    assert verifier_entry["attrs"]["judgment_day"] == "PASS"

    harness_entry = next(t for t in tools if t["name"] == "coding_harness")
    assert harness_entry["status"] == "ok"
    assert harness_entry["attrs"]["job_id"] == "job_abc123"
    assert harness_entry["attrs"]["commit_sha"] == "2e7cede"


@pytest.mark.asyncio
async def test_coding_harness_worker_records_telemetry_spans(tmp_path: Path):
    """Verifica que CodingHarnessWorker.run_job() emita spans de telemetría a telemetry.db."""
    from coding_harness.contracts import (
        BackendKind,
        CodingBackend,
        HarnessConfig,
        HarnessRunResult,
        HarnessTask,
        JobStatus,
    )
    from coding_harness.loop import CodingHarnessRunner, CodingHarnessWorker
    from coding_harness.store import CodingJobStore

    import telemetry

    test_db = tmp_path / "telemetry_test.db"
    store_db = tmp_path / "jobs_test.db"

    class DummyBackend(CodingBackend):
        kind = BackendKind.NATIVE

        async def is_available(self):
            return True, None

        async def execute(self, task, worktree_path, on_event=None, cancel_event=None):
            return HarnessRunResult(
                task_id=task.task_id,
                status=JobStatus.COMPLETED,
                backend=self.kind,
                iterations_used=1,
            )

    store = CodingJobStore(store_db)
    runner = CodingHarnessRunner(backend_overrides={BackendKind.NATIVE: DummyBackend()})
    worker = CodingHarnessWorker(store=store, runner=runner)
    await worker.initialize()

    task = HarnessTask(
        task_id="job_telemetry_test_99",
        goal="Test telemetry emission to GPUI",
        repo_path=str(tmp_path),
        config=HarnessConfig(backend=BackendKind.NATIVE, use_worktree=False, run_verifier=False, auto_commit=False),
        permission_level=0,
    )

    old_db = telemetry.db_path() if hasattr(telemetry, "db_path") else None
    telemetry.configure(db_path=test_db, enabled=True)
    try:
        res = await worker.run_job(task)
        assert res.status == JobStatus.COMPLETED
        telemetry.flush(timeout=5.0)

        tools = desktop_hud.get_recent_tools(db_path=test_db, limit=10)
        harness_tools = [t for t in tools if t["name"] == "coding_harness"]
        assert len(harness_tools) >= 1
        harness_entry = harness_tools[0]
        assert harness_entry["attrs"]["job_id"] == "job_telemetry_test_99"
        assert harness_entry["attrs"]["backend"] == "native"
    finally:
        telemetry.configure(db_path=old_db)


@pytest.mark.asyncio
async def test_handle_desktop_mood_auth_validation_and_hud_reflection(tmp_path: Path, monkeypatch):
    from unittest.mock import AsyncMock

    import mood_engine as mood_mod

    test_key = "test_mood_secret_2026"
    monkeypatch.setattr(config, "DEADMAN_SECRET_KEY", test_key)
    monkeypatch.setenv("DEADMAN_SECRET_KEY", test_key)

    temp_hermes_db = tmp_path / "hermes_mood.db"
    orig_mood_engine_cls = mood_mod.MoodEngine

    class IsolatedMoodEngine(orig_mood_engine_cls):
        def __init__(self, db_path: Path = temp_hermes_db):
            super().__init__(db_path=temp_hermes_db)

    monkeypatch.setattr(mood_mod, "MoodEngine", IsolatedMoodEngine)
    monkeypatch.setattr(desktop_hud, "MoodEngine", IsolatedMoodEngine)

    api_cog = ApiGateway(MagicMock())

    # 1. Unauthorized -> 401
    unauth_req = make_mocked_request("POST", "/api/desktop/mood", headers={})
    unauth_resp = await api_cog.handle_desktop_mood(unauth_req)
    assert unauth_resp.status == 401

    auth_headers = {"Authorization": f"Bearer {test_key}"}

    # 2. Invalid mood -> 400
    bad_mood_req = make_mocked_request("POST", "/api/desktop/mood", headers=auth_headers)
    bad_mood_req.json = AsyncMock(return_value={"mood": "INVALID_MOOD", "energy": 0.8, "patience": 0.9})
    bad_mood_resp = await api_cog.handle_desktop_mood(bad_mood_req)
    assert bad_mood_resp.status == 400

    # 3. Out-of-range energy -> 400
    bad_energy_req = make_mocked_request("POST", "/api/desktop/mood", headers=auth_headers)
    bad_energy_req.json = AsyncMock(return_value={"mood": "FOCUS", "energy": 1.5, "patience": 0.9})
    bad_energy_resp = await api_cog.handle_desktop_mood(bad_energy_req)
    assert bad_energy_resp.status == 400

    # 4. Valid override -> 200 and reflected in GET /api/desktop/hud
    ok_req = make_mocked_request("POST", "/api/desktop/mood", headers=auth_headers)
    ok_req.json = AsyncMock(return_value={"mood": "FOCUS", "energy": 0.75, "patience": 0.65, "manual_override": True})
    ok_resp = await api_cog.handle_desktop_mood(ok_req)
    assert ok_resp.status == 200
    ok_data = json.loads(ok_resp.body)
    assert ok_data["ok"] is True
    assert ok_data["mood"] == "FOCUS"

    hud_req = make_mocked_request("GET", "/api/desktop/hud", headers=auth_headers)
    hud_resp = await api_cog.handle_desktop_hud(hud_req)
    assert hud_resp.status == 200
    hud_data = json.loads(hud_resp.body)
    assert hud_data["mood"]["current_mood"] == "FOCUS"
    assert hud_data["mood"]["energy"] == 0.75
    assert hud_data["mood"]["patience"] == 0.65
    assert hud_data["mood"]["manual_override"] is True


@pytest.mark.asyncio
async def test_mutation_boundaries_api_voice_prompt_and_ws_transcript():
    from unittest.mock import AsyncMock, MagicMock, patch

    from cogs.api import VoiceWSSession, build_voice_system_prompt
    from voice_engine.text_filters import build_compact_voice_system_prompt

    full_prompt = build_voice_system_prompt("normal", "Nero")
    compact_prompt = build_compact_voice_system_prompt("normal", user_name="Nero", compact=True, is_creator=True)
    guest_prompt = build_compact_voice_system_prompt("normal", user_name="Nero", compact=False, is_creator=False)
    assert isinstance(full_prompt, str) and len(full_prompt) > 0
    assert full_prompt != compact_prompt
    assert full_prompt != guest_prompt

    fake_ws = MagicMock()
    fake_ws.send_json = AsyncMock()
    ws_session = VoiceWSSession(
        ws=fake_ws,
        session_id="s-mut",
        user_name="Nero",
        preset_key="normal",
        binary_audio_output=False,
    )
    with (
        patch("cogs.api.normalize_audio_to_wav", return_value=b"R" * 1200),
        patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="Hola Orion")),
    ):
        ok_text = await ws_session._transcribe_audio(b"\x00" * 2000)
    assert ok_text == "Hola Orion"
