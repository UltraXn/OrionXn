import asyncio
import json
import logging

import pytest
import websockets

import config
from voice_engine.gemini_live_bridge import GenericLiveSession
from voice_gateway import MAX_AUDIO_BUFFER_BYTES, MAX_PENDING_CONTROL, VoiceGatewayServer, _ClientSender


class MockGenericLiveSession:
    """Mock determinista de GenericLiveSession para pruebas unitarias de red."""

    def __init__(
        self,
        api_key=None,
        model=None,
        voice_name=None,
        system_instruction=None,
        tools=None,
        tool_handlers=None,
        on_audio_out=None,
        on_transcription=None,
        on_interrupted=None,
        on_tool_call=None,
        on_turn_complete=None,
        permission_level=None,
    ):
        self.model = model or "gemini-3.8-live"
        self.voice_name = voice_name or "Fenrir"
        self.permission_level = permission_level
        self.on_audio_out = on_audio_out
        self.on_transcription = on_transcription
        self.on_interrupted = on_interrupted
        self.on_tool_call = on_tool_call
        self.on_turn_complete = on_turn_complete
        self.started = False
        self.stopped = False
        self.received_audio_chunks = []

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def push_raw_audio(self, pcm_16k_mono: bytes, user_id: int = 0):
        self.received_audio_chunks.append(pcm_16k_mono)

    def push_pcm16(self, pcm_16k_mono: bytes, user_id: int = 0):
        self.push_raw_audio(pcm_16k_mono, user_id=user_id)

    def hotreload_voice(self, new_voice: str):
        self.voice_name = new_voice


def _port(server: VoiceGatewayServer) -> int:
    return server._server.sockets[0].getsockname()[1]


async def _start_mock_server(**kwargs):
    sessions = []

    def factory(**kw):
        sess = MockGenericLiveSession(**kw)
        sessions.append(sess)
        return sess

    kwargs.setdefault("auth_required", False)
    server = VoiceGatewayServer(host="127.0.0.1", port=0, session_factory=factory, **kwargs)
    await server.start()
    return server, sessions


async def _recv_until(ws, predicate, timeout=2.0):
    """Lee mensajes hasta que `predicate(msg)` sea verdadero; devuelve (mensajes previos, mensaje)."""
    before = []
    while True:
        msg = await asyncio.wait_for(ws.recv(), timeout)
        if predicate(msg):
            return before, msg
        before.append(msg)


def _is_event(kind):
    return lambda m: isinstance(m, str) and json.loads(m).get("type") == kind


@pytest.mark.asyncio
async def test_generic_live_session_pure_initialization():
    """Valida que GenericLiveSession funciona sin dependencias de Discord."""
    received_audio = []
    transcriptions = []
    interrupted_called = []

    session = GenericLiveSession(
        api_key="test-api-key",
        model="gemini-3.8-live",
        voice_name="Puck",
        on_audio_out=lambda data: received_audio.append(data),
        on_transcription=lambda spk, txt: transcriptions.append((spk, txt)),
        on_interrupted=lambda: interrupted_called.append(True),
    )

    # Verificar que NO tiene atadura a audio_source de Discord
    assert not hasattr(session, "audio_source")
    assert not hasattr(session, "_output_resampler")
    assert session.model == "gemini-3.8-live"
    assert session.voice_name == "Puck"

    # Emisión de audio y eventos
    session._play_model_audio(b"\x01\x02\x03\x04")
    assert received_audio == [b"\x01\x02\x03\x04"]

    # Interrupción forzada
    session._handle_interruption(force=True)
    assert interrupted_called == [True]


@pytest.mark.asyncio
async def test_voice_gateway_handshake_and_bidirectional_streaming():
    """Valida el protocolo WebSocket de VoiceGateway (handshake, audio IN/OUT, ping/pong, interrupt)."""
    server, sessions = await _start_mock_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{_port(server)}/ws/voice") as ws:
            # 1. Handshake inicial
            status_data = json.loads(await ws.recv())
            assert status_data["type"] == "status"
            assert status_data["state"] == "connected"
            assert status_data["sample_rate_in"] == 16000
            assert status_data["sample_rate_out"] == 24000

            assert len(sessions) == 1
            session = sessions[0]
            assert session.started is True
            # El gateway autentica con el secreto del Creador: sesión con nivel 0
            assert session.permission_level == 0

            # 2. Cliente envía audio PCM 16k al servidor
            test_mic_chunk = b"\x01\x02" * 320
            await ws.send(test_mic_chunk)
            await ws.send(json.dumps({"type": "ping"}))
            await _recv_until(ws, _is_event("pong"))
            assert test_mic_chunk in session.received_audio_chunks

            # 3. Servidor emite audio PCM 24k al cliente
            session.on_audio_out(b"\xaa\xbb\xcc\xdd")
            assert await ws.recv() == b"\xaa\xbb\xcc\xdd"

            # 4. Transcripción y eventos JSON
            session.on_transcription("Orion", "Hola Nero, probando el gateway.")
            transcription = json.loads(await ws.recv())
            assert transcription == {
                "type": "transcription",
                "speaker": "Orion",
                "text": "Hola Nero, probando el gateway.",
            }

            # 5. Ping/Pong
            await ws.send(json.dumps({"type": "ping"}))
            pong = json.loads(await ws.recv())
            assert pong["type"] == "pong"
            assert "timestamp" in pong

            # 6. Interrupción desde el cliente: el servidor confirma con `interrupted`
            await ws.send(json.dumps({"type": "interrupt"}))
            await _recv_until(ws, _is_event("interrupted"))
    finally:
        await server.stop()
    assert sessions[0].stopped is True


@pytest.mark.asyncio
async def test_voice_gateway_auth_enforcement():
    """Rechazo 4001 sin token o con token erróneo; aceptación por query string y por header Bearer."""
    secret_token = "ORION_SECURE_TOKEN_2026"
    server, _ = await _start_mock_server(auth_token=secret_token, auth_required=True)
    base = f"ws://127.0.0.1:{_port(server)}/ws/voice"
    try:
        for uri in (base, f"{base}?token=otro-token"):
            with pytest.raises(websockets.exceptions.ConnectionClosed) as exc_info:
                async with websockets.connect(uri) as ws:
                    await ws.recv()
            assert exc_info.value.rcvd.code == 4001

        async with websockets.connect(f"{base}?token={secret_token}") as ws:
            assert json.loads(await ws.recv())["state"] == "connected"

        headers = {"Authorization": f"Bearer {secret_token}"}
        async with websockets.connect(base, additional_headers=headers) as ws:
            assert json.loads(await ws.recv())["state"] == "connected"
    finally:
        await server.stop()


# ── C1: autenticación fail-closed ─────────────────────────────────────────────
@pytest.mark.asyncio
async def test_auth_required_without_token_refuses_to_start(monkeypatch):
    monkeypatch.setattr(config, "DEADMAN_SECRET_KEY", None, raising=False)
    server = VoiceGatewayServer(host="127.0.0.1", port=0, auth_token=None, auth_required=True)
    with pytest.raises(RuntimeError):
        await server.start()
    assert server._server is None


@pytest.mark.asyncio
async def test_auth_disabled_refuses_non_loopback_bind():
    server = VoiceGatewayServer(host="0.0.0.0", port=0, auth_required=False)
    with pytest.raises(RuntimeError):
        await server.start()
    assert server._server is None


def test_auth_enabled_by_default():
    assert VoiceGatewayServer(auth_token="x").auth_required is True


# ── C2: el token no debe quedar en los logs ───────────────────────────────────
@pytest.mark.asyncio
async def test_token_never_logged(caplog):
    secret_token = "TOKEN-QUE-NO-DEBE-SALIR"
    server, _ = await _start_mock_server(auth_token=secret_token, auth_required=True)
    try:
        with caplog.at_level(logging.DEBUG, logger="OrionVoice.Gateway"):
            async with websockets.connect(f"ws://127.0.0.1:{_port(server)}/ws/voice?token={secret_token}") as ws:
                await ws.recv()
            async with websockets.connect(f"ws://127.0.0.1:{_port(server)}/ws/voice?token=malo{secret_token}") as ws:
                with pytest.raises(websockets.exceptions.ConnectionClosed):
                    await ws.recv()
    finally:
        await server.stop()
    assert "/ws/voice" in caplog.text
    assert secret_token not in caplog.text


# ── A1: los eventos de control sobreviven a una ráfaga de audio ───────────────
@pytest.mark.asyncio
async def test_control_events_survive_audio_burst():
    server, sessions = await _start_mock_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{_port(server)}/ws/voice") as ws:
            await ws.recv()  # status
            session = sessions[0]
            chunk = b"\x00" * 1920  # 40ms a 24kHz
            n_chunks = MAX_AUDIO_BUFFER_BYTES // len(chunk) + 50
            for _ in range(n_chunks):  # ráfaga síncrona: el drain no corre en medio
                session.on_audio_out(chunk)
            session.on_transcription("Orion", "fin")
            session.on_turn_complete()

            before, _ = await _recv_until(ws, _is_event("turn_complete"))
            audio_bytes = sum(len(m) for m in before if isinstance(m, bytes))
            assert any(_is_event("transcription")(m) for m in before)
            assert 0 < audio_bytes <= MAX_AUDIO_BUFFER_BYTES
    finally:
        await server.stop()


def test_sender_control_overflow_marks_client_too_slow():
    class _FakeWS:
        async def send(self, item):
            pass

    sender = _ClientSender(_FakeWS(), client_label="test")
    for i in range(MAX_PENDING_CONTROL):
        sender.send_control(f"{i}")
    assert sender.overflowed is False
    sender.send_control("uno-más")
    assert sender.overflowed is True


# ── A2: barge-in real (vaciado + compuerta) ───────────────────────────────────
@pytest.mark.asyncio
async def test_client_interrupt_flushes_and_gates_until_turn_complete():
    server, sessions = await _start_mock_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{_port(server)}/ws/voice") as ws:
            await ws.recv()  # status
            session = sessions[0]
            for _ in range(50):
                session.on_audio_out(b"S" * 1920)  # audio viejo del turno que se va a cortar

            await ws.send(json.dumps({"type": "interrupt"}))
            await _recv_until(ws, _is_event("interrupted"))

            session.on_audio_out(b"L" * 1920)  # Gemini sigue generando el turno cortado: se descarta
            session.on_turn_complete()
            session.on_audio_out(b"F" * 1920)  # turno nuevo: vuelve a pasar

            after, _ = await _recv_until(ws, _is_event("turn_complete"))
            assert after == []  # ni audio viejo ni tardío tras el `interrupted`
            assert await asyncio.wait_for(ws.recv(), 2.0) == b"F" * 1920
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_server_interrupt_flushes_pending_audio():
    server, sessions = await _start_mock_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{_port(server)}/ws/voice") as ws:
            await ws.recv()  # status
            session = sessions[0]
            for _ in range(50):
                session.on_audio_out(b"S" * 1920)
            session.on_interrupted()  # Gemini truncó el turno: lo pendiente ya no vale
            session.on_audio_out(b"F" * 1920)  # la respuesta nueva sí pasa

            before, _ = await _recv_until(ws, _is_event("interrupted"))
            assert before == []
            assert await asyncio.wait_for(ws.recv(), 2.0) == b"F" * 1920
    finally:
        await server.stop()


# ── M1: JSON válido pero no-objeto no mata la sesión ──────────────────────────
@pytest.mark.asyncio
async def test_non_object_json_does_not_kill_session():
    server, sessions = await _start_mock_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{_port(server)}/ws/voice") as ws:
            await ws.recv()  # status
            for bad in ("[1]", "5", '"texto"', "null", "{no-json", '{"type": 7}'):
                await ws.send(bad)
            await ws.send(json.dumps({"type": "ping"}))
            _, pong = await _recv_until(ws, _is_event("pong"))
            assert json.loads(pong)["type"] == "pong"
            assert sessions[0].stopped is False
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_voice_gateway_config_hotreload_voice():
    server, sessions = await _start_mock_server()
    try:
        async with websockets.connect(f"ws://127.0.0.1:{_port(server)}/ws/voice") as ws:
            status = json.loads(await ws.recv())
            assert status["type"] == "status"
            assert sessions[0].voice_name == "Fenrir"

            # Enviar configuración de cambio de voz en caliente
            await ws.send(json.dumps({"type": "config", "voice": "Puck"}))
            _, resp = await _recv_until(ws, _is_event("status"))
            status_update = json.loads(resp)
            assert status_update["state"] == "voice_updated"
            assert status_update["voice"] == "Puck"
            assert sessions[0].voice_name == "Puck"
    finally:
        await server.stop()
