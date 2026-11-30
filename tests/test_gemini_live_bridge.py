from voice_engine.gemini_live_bridge import (
    DISCORD_FRAME_BYTES,
    GeminiLiveAudioSource,
    convert_discord_48k_to_gemini_16k,
    convert_gemini_24k_to_discord_48k,
)


def test_audio_conversions():
    # 48kHz, 16-bit, 2ch -> 20ms = 3840 bytes
    dummy_discord_pcm = b"\x00\x01\x00\x01" * 960  # 3840 bytes
    gemini_16k = convert_discord_48k_to_gemini_16k(dummy_discord_pcm)
    assert len(gemini_16k) > 0
    # Relación de muestreo 48k stereo -> 16k mono es 6x menos bytes
    # 3840 / 6 = 640 bytes aprox
    assert abs(len(gemini_16k) - 640) <= 4

    # 24kHz, 16-bit, 1ch -> 48kHz, 16-bit, 2ch es 4x más bytes
    dummy_gemini_pcm = b"\x00\x02" * 480  # 960 bytes
    discord_48k = convert_gemini_24k_to_discord_48k(dummy_gemini_pcm)
    assert abs(len(discord_48k) - (960 * 4)) <= 4


def test_audio_source_buffering_and_silence():
    source = GeminiLiveAudioSource()
    assert not source.is_speaking()

    # Si el buffer está vacío, emite exactamente un frame de silencio (3840 bytes)
    frame = source.read()
    assert len(frame) == DISCORD_FRAME_BYTES
    assert frame == b"\x00" * DISCORD_FRAME_BYTES

    # Alimentar con datos de audio
    dummy_audio = b"\x01\x02" * (DISCORD_FRAME_BYTES // 2)
    source.feed(dummy_audio)
    assert source.is_speaking()

    # Leer frame real
    read_frame = source.read()
    assert len(read_frame) == DISCORD_FRAME_BYTES
    assert read_frame == dummy_audio
    assert not source.is_speaking()


def test_audio_source_barge_in_clear():
    source = GeminiLiveAudioSource()
    dummy_audio = b"\x01\x02" * DISCORD_FRAME_BYTES  # 2 frames
    source.feed(dummy_audio)
    assert source.is_speaking()

    # Simular interrupción del usuario (barge-in)
    source.clear()
    assert not source.is_speaking()
    frame = source.read()
    assert frame == b"\x00" * DISCORD_FRAME_BYTES


# ──────────────────────────────────────────────────────────────────────────────
# Full-duplex: thread-safety, latencia, barge-in y resiliencia del WebSocket
# ──────────────────────────────────────────────────────────────────────────────
import asyncio
import struct
import threading
import time

from google.genai import types

import voice_engine.gemini_live_bridge as bridge
from voice_engine.gemini_live_bridge import GeminiLiveSession

# 20ms de Discord (48kHz estéreo) con amplitud constante 1000 (no silencio)
FRAME_48K = struct.pack("<hh", 1000, 1000) * 960
GEMINI_PCM_24K = b"\x10\x00" * 480  # 20ms de salida Gemini (24kHz mono)


class FakeLiveSession:
    """Imita AsyncSession de google-genai: receive() termina en cada turn_complete."""

    def __init__(self, turns=None):
        self.sent = []  # [(perf_counter, kwargs)]
        self.tool_responses = []
        self._turns = list(turns or [])

    async def send_realtime_input(self, **kwargs):
        self.sent.append((time.perf_counter(), kwargs))

    async def send_tool_response(self, **kwargs):
        self.tool_responses.append(kwargs)

    async def receive(self):
        if not self._turns:
            await asyncio.sleep(3600)  # WebSocket abierto sin mensajes
        for msg in self._turns.pop(0):
            yield msg

    def audio_calls(self):
        return [(t, kw["audio"].data) for t, kw in self.sent if kw.get("audio") is not None]


def _audio_msg(turn_complete=False):
    return types.LiveServerMessage(
        server_content=types.LiveServerContent(
            model_turn=types.Content(
                parts=[types.Part(inline_data=types.Blob(data=GEMINI_PCM_24K, mime_type="audio/pcm;rate=24000"))]
            ),
            turn_complete=turn_complete,
        )
    )


def _push_from_receiver_thread(session, *args):
    """Simula el hilo PacketRouter de discord.ext.voice_recv."""
    th = threading.Thread(target=session.push_discord_audio, args=args)
    th.start()
    th.join()


def _new_session():
    s = GeminiLiveSession(api_key="test-key")
    s._is_running = True
    s._loop = asyncio.get_running_loop()
    return s


async def test_receiver_thread_audio_reaches_gemini_under_100ms():
    s = _new_session()
    fake = FakeLiveSession()
    task = asyncio.create_task(s._send_loop(fake))
    await asyncio.sleep(0.05)

    t0 = time.perf_counter()
    _push_from_receiver_thread(s, FRAME_48K)
    await asyncio.sleep(0.15)
    s._is_running = False
    task.cancel()

    audio = fake.audio_calls()
    assert audio, "Ningún chunk llegó a Gemini en 150ms (cola no thread-safe)"
    first_t, first_data = audio[0]
    assert first_t - t0 < 0.1
    assert 600 <= len(first_data) <= 680  # ~20ms @16kHz mono, sin acumular 100ms
    assert any(first_data), "Se envió silencio en vez de la voz del usuario"


async def test_simultaneous_speakers_are_mixed_not_concatenated():
    s = _new_session()
    _push_from_receiver_thread(s, FRAME_48K, 111)
    _push_from_receiver_thread(s, FRAME_48K, 222)

    fake = FakeLiveSession()
    task = asyncio.create_task(s._send_loop(fake))
    await asyncio.sleep(0.05)
    s._is_running = False
    task.cancel()

    audio = fake.audio_calls()
    assert len(audio) == 1
    mixed = audio[0][1]
    assert 600 <= len(mixed) <= 680  # 20ms mezclados, no 40ms concatenados
    samples = struct.unpack(f"<{len(mixed) // 2}h", mixed)
    assert max(samples) > 1500  # ~1000 + ~1000


async def test_receive_loop_survives_turn_complete():
    s = _new_session()
    fake = FakeLiveSession(turns=[[_audio_msg(turn_complete=True)], [_audio_msg(turn_complete=True)]])
    task = asyncio.create_task(s._receive_loop(fake))
    await asyncio.sleep(0.2)
    task.cancel()

    # 2 turnos x 20ms @48kHz estéreo
    with s.audio_source._lock:
        buffered = len(s.audio_source._buffer)
    assert abs(buffered - 2 * DISCORD_FRAME_BYTES) <= 8


async def test_barge_in_mutes_playback_but_keeps_user_speech():
    interrupted = []
    s = _new_session()
    s.on_interrupted = lambda: interrupted.append(True)
    s.audio_source.feed(b"\x01\x02" * DISCORD_FRAME_BYTES * 10)

    _push_from_receiver_thread(s, FRAME_48K)  # voz que provoca la interrupción
    await asyncio.sleep(0)

    fake = FakeLiveSession(turns=[[types.LiveServerMessage(server_content=types.LiveServerContent(interrupted=True))]])
    recv = asyncio.create_task(s._receive_loop(fake))
    await asyncio.sleep(0.05)
    assert interrupted == [True]
    assert not s.audio_source.is_speaking()
    assert s.audio_source.read() == b"\x00" * DISCORD_FRAME_BYTES

    send = asyncio.create_task(s._send_loop(fake))
    await asyncio.sleep(0.05)
    s._is_running = False
    recv.cancel()
    send.cancel()
    assert fake.audio_calls(), "La voz del usuario que interrumpió fue descartada"


async def test_end_of_speech_sends_silence_tail_then_stream_end(monkeypatch):
    monkeypatch.setattr(bridge, "SILENCE_TAIL_FRAMES", 3)
    s = _new_session()
    fake = FakeLiveSession()
    task = asyncio.create_task(s._send_loop(fake))
    _push_from_receiver_thread(s, FRAME_48K)
    await asyncio.sleep(0.4)
    s._is_running = False
    task.cancel()

    kinds = []
    for _, kw in fake.sent:
        if kw.get("audio_stream_end"):
            kinds.append("end")
        elif kw.get("audio") is not None:
            kinds.append("voice" if any(kw["audio"].data) else "silence")
    assert kinds == ["voice", "silence", "silence", "silence", "end"]


async def test_live_config_is_resilient_and_male_voice(monkeypatch):
    monkeypatch.delattr(bridge.config, "GEMINI_LIVE_VOICE", raising=False)  # aislar del .env local
    s = GeminiLiveSession(api_key="test-key")
    cfg = s._build_live_config()
    assert s.voice_name == "Fenrir"
    assert cfg.speech_config.voice_config.prebuilt_voice_config.voice_name == "Fenrir"
    assert cfg.response_modalities == [types.Modality.AUDIO]
    assert cfg.context_window_compression.sliding_window is not None
    assert cfg.session_resumption is not None
    assert cfg.realtime_input_config.activity_handling == types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS
    assert (
        cfg.realtime_input_config.automatic_activity_detection.start_of_speech_sensitivity
        == types.StartSensitivity.START_SENSITIVITY_LOW
    )
    assert cfg.realtime_input_config.automatic_activity_detection.silence_duration_ms == 800


async def test_session_resumption_handle_is_reused_on_reconnect():
    s = _new_session()
    msg = types.LiveServerMessage(
        session_resumption_update=types.LiveServerSessionResumptionUpdate(new_handle="h-123", resumable=True)
    )
    fake = FakeLiveSession(turns=[[msg]])
    task = asyncio.create_task(s._receive_loop(fake))
    await asyncio.sleep(0.05)
    task.cancel()
    assert s._build_live_config().session_resumption.handle == "h-123"


def test_push_is_safe_when_stopped_or_loop_closed():
    s = GeminiLiveSession(api_key="test-key")
    s.push_discord_audio(FRAME_48K)  # sin start(): no debe lanzar
    loop = asyncio.new_event_loop()
    loop.close()
    s._is_running = True
    s._loop = loop
    s.push_discord_audio(FRAME_48K)  # loop cerrado: no debe lanzar
    s.push_discord_audio(b"")
    s.push_discord_audio(b"\x01\x02\x03")  # longitud no alineada a muestra estéreo


def test_sink_forwards_live_audio_with_user_id_even_while_bot_speaks():
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import discord

    from cogs.voice import UserSpeechAudioSink

    live = MagicMock()
    manager = SimpleNamespace(voice_engine="live", live_session=live, is_actively_speaking=True)
    sink = UserSpeechAudioSink(manager)
    member = MagicMock(spec=discord.Member)
    member.id, member.bot = 4242, False

    sink.write(member, SimpleNamespace(pcm=FRAME_48K))
    sink.write(member, SimpleNamespace(pcm=None))  # paquete sin PCM decodificado: ignorar
    bot_user = MagicMock(spec=discord.Member)
    bot_user.id, bot_user.bot = 1, True
    sink.write(bot_user, SimpleNamespace(pcm=FRAME_48K))  # audio de bots: ignorar

    live.push_discord_audio.assert_called_once_with(FRAME_48K, 4242)


def test_stop_live_session_releases_discord_player():
    from unittest.mock import MagicMock

    from cogs.voice import GuildVoiceManager

    mgr = GuildVoiceManager.__new__(GuildVoiceManager)  # sin __init__: evita LiveKit/colas
    mgr.guild_id = 1
    live = GeminiLiveSession(api_key="test-key")
    vc = MagicMock()
    vc.source = live.audio_source
    mgr.bot = MagicMock()
    mgr.bot.get_guild.return_value.voice_client = vc
    mgr.live_session = live

    mgr.stop_live_session()

    vc.stop_playing.assert_called_once()
    vc.stop.assert_not_called()
    assert mgr.live_session is None


def test_default_tools_declarations_and_non_blocking():
    decls, handlers = bridge.get_default_tools()
    expected_tools = {
        "get_hardware_status",
        "get_current_time",
        "leave_voice_channel",
        "execute_discord_command",
        "search_memory",
        "remember_fact",
        "web_search",
        "change_voice_preset",
        "start_coding_task",
    }
    assert {t.name for t in decls} == expected_tools
    assert set(handlers.keys()) == expected_tools
    assert all(getattr(t, "behavior", None) == "NON_BLOCKING" for t in decls)


async def test_tool_execution_via_live_session(monkeypatch):
    import tools

    monkeypatch.setattr(tools, "tool_search_memory", lambda **kw: "memoria encontrada")

    s = _new_session()
    fake = FakeLiveSession()

    # Probar tool call de search_memory
    call_msg = types.LiveServerMessage(
        tool_call=types.LiveServerToolCall(
            function_calls=[
                types.FunctionCall(
                    id="call-mem-1",
                    name="search_memory",
                    args={"query": "test query"},
                )
            ]
        )
    )

    await s._handle_server_message(fake, call_msg)
    task_mem = s._tool_tasks.get("call-mem-1")
    if task_mem:
        await task_mem

    assert len(fake.tool_responses) == 1
    resp = fake.tool_responses[0]["function_responses"][0]
    assert resp.name == "search_memory"
    assert resp.id == "call-mem-1"
    assert "result" in resp.response

    # Probar leave_voice_channel
    call_leave = types.LiveServerMessage(
        tool_call=types.LiveServerToolCall(
            function_calls=[
                types.FunctionCall(
                    id="call-leave-1",
                    name="leave_voice_channel",
                    args={"reason": "chao"},
                )
            ]
        )
    )
    await s._handle_server_message(fake, call_leave)
    task_leave = s._tool_tasks.get("call-leave-1")
    if task_leave:
        await task_leave

    assert len(fake.tool_responses) == 2
    resp_leave = fake.tool_responses[1]["function_responses"][0]
    assert resp_leave.name == "leave_voice_channel"
    assert resp_leave.response["result"]["status"] == "leaving"

    # Probar execute_discord_command
    call_cmd = types.LiveServerMessage(
        tool_call=types.LiveServerToolCall(
            function_calls=[
                types.FunctionCall(
                    id="call-cmd-1",
                    name="execute_discord_command",
                    args={"command": "/leave"},
                )
            ]
        )
    )
    await s._handle_server_message(fake, call_cmd)
    task_cmd = s._tool_tasks.get("call-cmd-1")
    if task_cmd:
        await task_cmd

    assert len(fake.tool_responses) == 3
    resp_cmd = fake.tool_responses[2]["function_responses"][0]
    assert resp_cmd.name == "execute_discord_command"
    assert resp_cmd.response["result"]["status"] == "executed"


async def test_spurious_noise_does_not_interrupt_playback():
    interrupted = []
    s = _new_session()
    s.on_interrupted = lambda: interrupted.append(True)
    s.audio_source.feed(b"\x01\x02" * DISCORD_FRAME_BYTES * 5)
    assert s.audio_source.is_speaking()

    # Simular ruido de fondo de baja energía (RMS = 80, menor al umbral 300)
    s._last_input_at = s._loop.time()
    s._last_input_rms = 80
    s._recent_user_text = ""

    fake = FakeLiveSession(turns=[[types.LiveServerMessage(server_content=types.LiveServerContent(interrupted=True))]])
    recv = asyncio.create_task(s._receive_loop(fake))
    await asyncio.sleep(0.05)
    recv.cancel()

    # El filtro de barge-in debió ignorar la interrupción acústica espuria
    assert interrupted == []
    assert s.audio_source.is_speaking()


async def test_interruption_trigger_word_interrupts_even_at_low_energy():
    interrupted = []
    s = _new_session()
    s.on_interrupted = lambda: interrupted.append(True)
    s.audio_source.feed(b"\x01\x02" * DISCORD_FRAME_BYTES * 5)
    assert s.audio_source.is_speaking()

    # Aunque el RMS sea bajo, si el usuario dijo una palabra de parada deliberada ("espera", "orion")
    s._last_input_at = s._loop.time()
    s._last_input_rms = 80
    s._recent_user_text = "orion espera un momento"

    fake = FakeLiveSession(turns=[[types.LiveServerMessage(server_content=types.LiveServerContent(interrupted=True))]])
    recv = asyncio.create_task(s._receive_loop(fake))
    await asyncio.sleep(0.05)
    recv.cancel()

    assert interrupted == [True]
    assert not s.audio_source.is_speaking()


async def test_live_session_on_turn_complete_callback():
    turns_completed = []
    s = _new_session()
    s.on_turn_complete = lambda: turns_completed.append(True)

    fake = FakeLiveSession(
        turns=[[types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True))]]
    )
    recv = asyncio.create_task(s._receive_loop(fake))
    await asyncio.sleep(0.05)
    recv.cancel()

    assert turns_completed == [True]


# ── A3: las tools de memoria usan el nivel del hablante, no el del Creador ──────
import sys as _sys
import types as _pytypes

import pytest

from voice_engine.gemini_live_bridge import GenericLiveSession


def _fake_tools_module(monkeypatch):
    calls = {"search": [], "save": []}
    fake = _pytypes.ModuleType("tools")

    def tool_search_memory(query, permission_level, compact=True):
        calls["search"].append(permission_level)
        return "ok"

    def tool_save_memory(key, category, content, permission_level, topic_key=None, scope="project"):
        calls["save"].append(permission_level)
        return "ok"

    fake.tool_search_memory = tool_search_memory
    fake.tool_save_memory = tool_save_memory
    monkeypatch.setitem(_sys.modules, "tools", fake)
    return calls


async def _call_tool(session, name, **args):
    handler = session.tool_handlers[name]
    result = handler(**args)
    return await result if asyncio.iscoroutine(result) else result


@pytest.mark.asyncio
async def test_memory_tools_default_to_community_level(monkeypatch):
    calls = _fake_tools_module(monkeypatch)
    s = GenericLiveSession(api_key="k")
    await _call_tool(s, "search_memory", query="Nana")
    await _call_tool(s, "remember_fact", fact="dato")
    assert calls == {"search": [3], "save": [3]}


@pytest.mark.asyncio
async def test_memory_tools_resolve_level_on_every_call(monkeypatch):
    calls = _fake_tools_module(monkeypatch)
    current = {"level": 0}
    s = GenericLiveSession(api_key="k", permission_level=lambda: current["level"])
    await _call_tool(s, "search_memory", query="x")
    current["level"] = 3  # entró alguien de la comunidad a la llamada
    await _call_tool(s, "search_memory", query="x")
    await _call_tool(s, "remember_fact", fact="y")
    assert calls == {"search": [0, 3], "save": [3]}


@pytest.mark.asyncio
async def test_memory_tools_fail_closed_when_resolver_breaks(monkeypatch):
    calls = _fake_tools_module(monkeypatch)

    def broken():
        raise RuntimeError("canal desconectado")

    s = GenericLiveSession(api_key="k", permission_level=broken)
    await _call_tool(s, "search_memory", query="x")
    assert calls["search"] == [4]


@pytest.mark.asyncio
async def test_custom_memory_handler_is_not_wrapped(monkeypatch):
    _fake_tools_module(monkeypatch)

    def mine(query):
        return {"mine": query}

    s = GenericLiveSession(api_key="k", tool_handlers={"search_memory": mine})
    assert s.tool_handlers["search_memory"] is mine


def test_strictest_permission_level_in_voice_channel():
    from types import SimpleNamespace

    from cogs.voice import _strictest_permission_level

    levels = {1: 0, 2: 3, 3: 1}
    level_of = levels.__getitem__
    nero = SimpleNamespace(id=1, bot=False)
    stranger = SimpleNamespace(id=2, bot=False)
    nana = SimpleNamespace(id=3, bot=False)
    orion = SimpleNamespace(id=99, bot=True)

    assert _strictest_permission_level([nero, orion], level_of, fallback=4) == 0
    assert _strictest_permission_level([nero, nana, orion], level_of, fallback=4) == 1
    assert _strictest_permission_level([nero, stranger, nana], level_of, fallback=4) == 3
    assert _strictest_permission_level([orion], level_of, fallback=4) == 4
    assert _strictest_permission_level([], level_of, fallback=4) == 4


def test_hotreload_voice_updates_name_and_signals_event():
    s = GenericLiveSession(api_key="k", voice_name="Fenrir")
    s._resumption_handle = "old-handle-123"
    assert s.voice_name == "Fenrir"
    assert not s._hotreload_event.is_set()

    s.hotreload_voice("Puck")
    assert s.voice_name == "Puck"
    assert s._resumption_handle is None
    assert s._hotreload_event.is_set()


@pytest.mark.asyncio
async def test_run_session_sets_v1beta_api_version(monkeypatch):
    from types import SimpleNamespace

    captured = []

    class _FakeConnectCtx:
        async def __aenter__(self):
            s._is_running = False
            raise RuntimeError("stop-loop")

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class _FakeClient:
        def __init__(self, *, api_key=None, http_options=None):
            captured.append({"api_key": api_key, "http_options": http_options})
            self.aio = SimpleNamespace(live=SimpleNamespace(connect=lambda **kwargs: _FakeConnectCtx()))

    monkeypatch.setattr(bridge, "genai", SimpleNamespace(Client=_FakeClient))
    s = _new_session()
    await s._run_session()

    assert len(captured) == 1
    http_options = captured[0]["http_options"]
    assert http_options is not None
    assert http_options.base_url == "https://generativelanguage.googleapis.com"
    assert http_options.api_version == "v1beta"


def test_mutation_boundaries_gemini_live_fatal_error():
    from unittest.mock import MagicMock

    class CodeOnlyError(Exception):
        code = 403

    assert bridge.is_fatal_live_error(CodeOnlyError("denied")) is True

    # _notify_fatal_error with None callback is safe; with callback invokes it
    s_none = bridge.GeminiLiveSession(api_key="k", on_fatal_error=None)
    s_none._notify_fatal_error(RuntimeError("boom"))

    cb = MagicMock()
    s_cb = bridge.GeminiLiveSession(api_key="k", on_fatal_error=cb)
    err = RuntimeError("fatal")
    s_cb._notify_fatal_error(err)
    cb.assert_called_once_with(err)
