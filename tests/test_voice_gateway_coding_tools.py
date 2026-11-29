import asyncio
import inspect
import json
from unittest.mock import MagicMock

import pytest

from voice_gateway import (
    VOICE_CODING_DECLARATIONS,
    VoiceGatewayServer,
    dispatch_voice_coding_tool,
)


@pytest.mark.asyncio
async def test_voice_coding_tool_rejects_non_level_zero():
    res = await dispatch_voice_coding_tool(
        "start_coding_job",
        {"goal": "Run unit tests"},
        permission_level=1,
    )
    assert res["ok"] is False
    assert "ACCESO DENEGADO" in res["error"]
    assert "Requiere nivel 0 (Nero)" in res["error"]

    res_comm = await dispatch_voice_coding_tool(
        "get_coding_job_status",
        {"job_id": "test-123"},
        permission_level=3,
    )
    assert res_comm["ok"] is False
    assert "ACCESO DENEGADO" in res_comm["error"]


@pytest.mark.asyncio
async def test_voice_coding_tool_happy_path_and_secret_redaction(monkeypatch):
    async def _mock_tool_call(name, args, *, permission_level):
        return {
            "ok": True,
            "job_id": "job-voice-1",
            "summary": "Ran with Bearer sk-voice-secret",
        }

    monkeypatch.setattr("voice_gateway._call_coding_api", _mock_tool_call)

    res = await dispatch_voice_coding_tool(
        "start_coding_job",
        {"goal": "Fix audio bug"},
        permission_level=0,
    )
    assert res["ok"] is True
    assert res["job_id"] == "job-voice-1"
    assert "sk-voice-secret" not in res["summary"]
    assert "[REDACTED:" in res["summary"]


def test_voice_coding_declarations_schema():
    names = [d["name"] for d in VOICE_CODING_DECLARATIONS]
    assert "start_coding_job" in names
    assert "get_coding_job_status" in names
    assert "abort_coding_job" in names

    start_decl = next(d for d in VOICE_CODING_DECLARATIONS if d["name"] == "start_coding_job")
    assert "goal" in start_decl["parameters"]["required"]
    assert "backend" in start_decl["parameters"]["properties"]
    assert "auto_commit" in start_decl["parameters"]["properties"]

    status_decl = next(d for d in VOICE_CODING_DECLARATIONS if d["name"] == "get_coding_job_status")
    assert "job_id" in status_decl["parameters"]["required"]

    abort_decl = next(d for d in VOICE_CODING_DECLARATIONS if d["name"] == "abort_coding_job")
    assert "job_id" in abort_decl["parameters"]["required"]


@pytest.mark.asyncio
async def test_voice_coding_tool_unknown_name():
    res = await dispatch_voice_coding_tool(
        "non_existent_tool",
        {"foo": "bar"},
        permission_level=0,
    )
    assert res["ok"] is False
    assert "desconocida" in res["error"].lower()


@pytest.mark.asyncio
async def test_voice_coding_tool_http_dispatch(monkeypatch):
    """Verifica que _call_coding_api use api_client HTTP cuando esté presente."""
    from voice_gateway import _call_coding_api

    class DummyResponse:
        def __init__(self, data, status=200):
            self._data = data
            self.status = status

        async def json(self):
            return self._data

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    mock_client = MagicMock()
    mock_client.post = MagicMock(
        return_value=DummyResponse({"ok": True, "job_id": "job-http-123", "status": "queued"}, status=202)
    )

    res = await _call_coding_api(
        "start_coding_job",
        {"goal": "Create unit test via HTTP", "backend": "native"},
        permission_level=0,
        api_client=mock_client,
    )
    assert res["ok"] is True
    assert res["job_id"] == "job-http-123"
    mock_client.post.assert_called_once()
    args, kwargs = mock_client.post.call_args
    assert "/api/coding/jobs" in args[0]
    assert kwargs["json"]["goal"] == "Create unit test via HTTP"
    assert "Authorization" in kwargs["headers"]


@pytest.mark.asyncio
async def test_voice_coding_tool_abort_http_dispatch():
    from voice_gateway import _call_coding_api

    class DummyResponse:
        def __init__(self, data, status=200):
            self._data = data
            self.status = status

        async def json(self):
            return self._data

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    mock_client = MagicMock()
    mock_client.post = MagicMock(
        return_value=DummyResponse({"ok": True, "job_id": "job-to-abort", "aborted": True}, status=200)
    )

    res = await _call_coding_api(
        "abort_coding_job",
        {"job_id": "job-to-abort"},
        permission_level=0,
        api_client=mock_client,
    )
    assert res["ok"] is True
    assert res["aborted"] is True
    mock_client.post.assert_called_once()
    args, _ = mock_client.post.call_args
    assert "/api/coding/jobs/job-to-abort/abort" in args[0]


@pytest.mark.asyncio
async def test_voice_gateway_session_wires_coding_declarations():
    """Valida que VoiceGatewayServer registre VOICE_CODING_DECLARATIONS en la sesión."""
    recorded_kwargs = {}

    def factory(**kwargs):
        recorded_kwargs.update(kwargs)
        sess = MagicMock()
        sess.start = MagicMock()
        sess.stop = MagicMock()
        sess.push_raw_audio = MagicMock()
        return sess

    server = VoiceGatewayServer(host="127.0.0.1", port=0, session_factory=factory, auth_required=False)

    class DummyWs:
        def __init__(self):
            self.remote_address = "127.0.0.1"
            self.request = MagicMock()
            self.request.path = "/ws/voice"
            self.request.headers = {}
            self.closed = False

        async def send(self, data):
            pass

        async def close(self, code=1000, reason=""):
            self.closed = True

        def __aiter__(self):
            return self

        async def __anext__(self):
            # Terminar iteración inmediatamente tras conectar
            raise StopAsyncIteration

    ws = DummyWs()
    await server._client_handler(ws)

    assert "tools" in recorded_kwargs
    assert recorded_kwargs["permission_level"] == 0
    tools = recorded_kwargs["tools"]
    tool_names = [t["name"] if isinstance(t, dict) else t.name for t in tools]
    assert "start_coding_job" in tool_names
    assert "get_coding_job_status" in tool_names
    assert "abort_coding_job" in tool_names

    handlers = recorded_kwargs["tool_handlers"]
    assert "start_coding_job" in handlers
    assert "get_coding_job_status" in handlers
    assert "abort_coding_job" in handlers

    # Validar que los handlers sean corrutinas reales (async def), no funciones normales retornando coroutine objects
    assert inspect.iscoroutinefunction(handlers["start_coding_job"]) is True
    assert inspect.iscoroutinefunction(handlers["get_coding_job_status"]) is True
    assert inspect.iscoroutinefunction(handlers["abort_coding_job"]) is True

    # Ejecutar handlers y confirmar que retornen diccionarios resueltos
    res_start = await handlers["start_coding_job"](goal="Test goal")
    assert isinstance(res_start, dict)
    assert not inspect.iscoroutine(res_start)

    res_status = await handlers["get_coding_job_status"](job_id="test-job-1")
    assert isinstance(res_status, dict)
    assert not inspect.iscoroutine(res_status)

    res_abort = await handlers["abort_coding_job"](job_id="test-job-1")
    assert isinstance(res_abort, dict)
    assert not inspect.iscoroutine(res_abort)


def test_redact_data_supports_tuples():
    """Valida sanitización recursiva de secretos en tuplas anidadas."""
    from voice_gateway import _redact_data

    raw = ("hello", "Bearer sk-voice-secret", {"token": "Bearer sk-nested-secret"})
    redacted = _redact_data(raw)
    assert isinstance(redacted, tuple)
    assert "sk-voice-secret" not in redacted[1]
    assert "[REDACTED:" in redacted[1]
    assert "sk-nested-secret" not in redacted[2]["token"]
    assert "[REDACTED:" in redacted[2]["token"]


@pytest.mark.asyncio
async def test_voice_gateway_on_tool_call_redacts_emitted_control_frame():
    """Valida que on_tool_call remueva secretos antes de emitir frames de control hacia el cliente GPUI."""
    import websockets

    recorded_kwargs = {}

    def factory(**kwargs):
        recorded_kwargs.update(kwargs)
        sess = MagicMock()
        sess.model = "gemini-3.8-live"
        sess.voice_name = "Fenrir"
        sess.start = MagicMock()
        sess.stop = MagicMock()
        sess.push_raw_audio = MagicMock()
        return sess

    server = VoiceGatewayServer(host="127.0.0.1", port=0, session_factory=factory, auth_required=False)
    await server.start()
    port = server._server.sockets[0].getsockname()[1]

    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws/voice") as ws:
            status_msg = json.loads(await ws.recv())
            assert status_msg["type"] == "status"

            on_tool_call = recorded_kwargs["on_tool_call"]
            on_tool_call(
                "start_coding_job",
                {"goal": "Commit secret key Bearer sk-voice-live-key"},
                {"ok": True, "token": "Bearer sk-secret-token", "summary": "done"},
            )

            msg = await asyncio.wait_for(ws.recv(), timeout=2.0)
            call_payload = json.loads(msg)
            assert call_payload["type"] == "tool_call"
            assert "sk-voice-live-key" not in str(call_payload["args"])
            assert "sk-secret-token" not in str(call_payload["result"])
            assert "[REDACTED:" in str(call_payload["args"])
            assert "[REDACTED:" in str(call_payload["result"])
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_voice_coding_tool_permission_level_edge_cases():
    """Prueba casos de borde de permission_level (negativos, booleanos, tipos inválidos)."""
    for bad_perm in [True, False, 1, 3, -1, "0", None, 3.14]:
        res = await dispatch_voice_coding_tool(
            "start_coding_job",
            {"goal": "Any task"},
            permission_level=bad_perm,  # type: ignore
        )
        assert res["ok"] is False
        assert "ACCESO DENEGADO" in res["error"]
        assert "Requiere nivel 0 (Nero)" in res["error"]


@pytest.mark.asyncio
async def test_call_coding_api_local_fallbacks(monkeypatch):
    """Prueba que _call_coding_api use fallback local a tools_adapter cuando HTTP no responde."""
    from voice_gateway import _call_coding_api

    async def _mock_tool_start(goal, backend, auto_commit, permission_level):
        return json.dumps({"ok": True, "job_id": "job-local-99", "status": "queued"})

    async def _mock_tool_status(job_id, permission_level):
        return json.dumps({"ok": True, "job_id": job_id, "status": "running", "iterations_used": 3})

    async def _mock_tool_abort(job_id, permission_level):
        return json.dumps({"ok": True, "job_id": job_id, "aborted": True})

    monkeypatch.setattr("coding_harness.tools_adapter.tool_start_coding_job", _mock_tool_start)
    monkeypatch.setattr("coding_harness.tools_adapter.tool_get_coding_job_status", _mock_tool_status)
    monkeypatch.setattr("coding_harness.tools_adapter.tool_abort_coding_job", _mock_tool_abort)

    # start_coding_job fallback
    res_start = await _call_coding_api(
        "start_coding_job",
        {"goal": "Local task", "backend": "native"},
        permission_level=0,
    )
    assert res_start["ok"] is True
    assert res_start["job_id"] == "job-local-99"

    # get_coding_job_status fallback
    res_status = await _call_coding_api(
        "get_coding_job_status",
        {"job_id": "job-local-99"},
        permission_level=0,
    )
    assert res_status["ok"] is True
    assert res_status["iterations_used"] == 3

    # abort_coding_job fallback
    res_abort = await _call_coding_api(
        "abort_coding_job",
        {"job_id": "job-local-99"},
        permission_level=0,
    )
    assert res_abort["ok"] is True
    assert res_abort["aborted"] is True
