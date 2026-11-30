import asyncio
import gc
import io
import shutil
import threading
import time
import warnings
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest


def test_buffered_audio_pipe_stream_blocking_read_and_close():
    from voice_engine.tts_stream import BufferedAudioPipeStream

    pipe = BufferedAudioPipeStream()
    assert pipe.readable() is True

    # read(4) desbloquea en chunk parcial sin esperar finish()
    chunk_result = []

    def reader_partial():
        chunk_result.append(pipe.read(4))

    t1 = threading.Thread(target=reader_partial, daemon=True)
    t1.start()
    time.sleep(0.02)
    pipe.write_chunk(b"abcdef")
    t1.join(timeout=1.0)
    assert chunk_result == [b"abcd"]

    # read(-1) bloquea hasta finish() devolviendo el remanente
    full_result = []

    def reader_all():
        full_result.append(pipe.read(-1))

    t2 = threading.Thread(target=reader_all, daemon=True)
    t2.start()
    time.sleep(0.02)
    pipe.write_chunk(b"xyz")
    pipe.finish()
    t2.join(timeout=1.0)
    assert full_result == [b"efxyz"]
    assert pipe.read(8) == b""

    # close() cierra inmediatamente lecturas bloqueadas
    pipe2 = BufferedAudioPipeStream()
    pipe2.close()
    assert pipe2.read(8) == b""


@pytest.mark.asyncio
async def test_synthesize_tts_stream_source_forwards_voice_and_handles_empty_and_errors(recwarn):
    from voice_engine.tts_stream import synthesize_tts_stream_source

    seen_calls = []

    class FakeEmptyComm:
        def __init__(self, text, voice, rate="+0%", pitch="+0Hz"):
            seen_calls.append((text, voice, rate, pitch))

        async def stream(self):
            yield {"type": "WordBoundary", "text": "hola"}

    spec_empty = await synthesize_tts_stream_source(
        "hola mundo",
        voice="es-CL-CatalinaNeural",
        rate="-8%",
        pitch="-2Hz",
        communicate_factory=FakeEmptyComm,
    )
    assert spec_empty is None
    assert seen_calls == [("hola mundo", "es-CL-CatalinaNeural", "-8%", "-2Hz")]

    # Error en chunk posterior es consumido por done_callback sin "Task exception was never retrieved"
    unretrieved = []
    loop = asyncio.get_running_loop()
    orig_handler = loop.get_exception_handler()

    def trap_handler(_loop, context):
        unretrieved.append(context)

    loop.set_exception_handler(trap_handler)
    try:

        class FakeFailingMidStreamComm:
            def __init__(self, *a, **kw):
                pass

            async def stream(self):
                yield {"type": "audio", "data": b"ID3chunk1"}
                await asyncio.sleep(0.01)
                raise RuntimeError("mid-stream boom")

        spec = await synthesize_tts_stream_source(
            "hola stream",
            voice="es-CL-LorenzoNeural",
            communicate_factory=FakeFailingMidStreamComm,
        )
        assert spec is not None
        await asyncio.sleep(0.05)
        gc.collect()
        assert (
            spec.read_all_available()
            if hasattr(spec, "read_all_available")
            else spec.pipe_stream.read(64) == b"ID3chunk1"
        )
        spec.close()
    finally:
        loop.set_exception_handler(orig_handler)

    assert unretrieved == []


def test_managed_ffmpeg_pcm_audio_cleanup_zero_resource_warnings():
    from voice_engine.tts_stream import BufferedAudioPipeStream, ManagedFFmpegPCMAudio

    fake_pipe = BufferedAudioPipeStream()
    fake_pipe.finish()

    # Subclase o parcheo evitando spawnear ffmpeg real en test unitario de handles
    stdout_r, stdout_w = io.BytesIO(b"1234"), io.BytesIO()
    stdin_buf = io.BytesIO()
    stderr_buf = io.BytesIO()

    proc = MagicMock()
    proc.stdout = stdout_r
    proc.stdin = stdin_buf
    proc.stderr = stderr_buf
    proc.poll.return_value = 0

    with (
        warnings.catch_warnings(record=True) as caught,
        patch.object(discord.FFmpegPCMAudio, "_spawn_process", return_value=proc),
        patch("discord.player.threading.Thread") as mock_thread_cls,
    ):
        warnings.simplefilter("always", ResourceWarning)
        joined = []
        writer_thread = MagicMock()
        writer_thread.join.side_effect = lambda timeout=None: joined.append(timeout)
        mock_thread_cls.return_value = writer_thread

        src = ManagedFFmpegPCMAudio(fake_pipe, pipe=True, before_options="-f mp3")
        src._stdout = stdout_r
        src._stdin = stdin_buf
        src._stderr = stderr_buf
        src._pipe_writer_thread = writer_thread

        # Añadir también caso MISSING explícito
        src._stderr = discord.utils.MISSING
        src.cleanup()

        assert stdout_r.closed is True
        assert stdin_buf.closed is True
        assert fake_pipe.closed is True
        assert len(joined) == 1
        assert stdout_w.closed is False
        stdout_w.close()
        stderr_buf.close()

    res_warns = [w for w in caught if issubclass(w.category, ResourceWarning)]
    assert res_warns == []

    # Smoke test ligero si ffmpeg está disponible en el sistema
    if shutil.which("ffmpeg"):
        pipe = BufferedAudioPipeStream()
        pipe.close()
        try:
            real_src = ManagedFFmpegPCMAudio(pipe, pipe=True, before_options="-f mp3")
            real_src.cleanup()
        except discord.ClientException:
            pass


@pytest.mark.asyncio
async def test_guild_voice_manager_sequence_ordering_barge_in_legacy_and_coexistence(tmp_path):
    from cogs.voice import GuildVoiceManager, UserSpeechAudioSink
    from voice_engine.tts_stream import QueueAudioItem

    bot = MagicMock()
    mgr = GuildVoiceManager(guild_id=4321, bot=bot)
    mgr.voice_engine = "classic"
    mgr.sink = UserSpeechAudioSink(mgr)

    vc = MagicMock()
    vc.is_connected.return_value = True
    vc.is_playing.return_value = False
    vc.disconnect = AsyncMock()
    guild = MagicMock(id=4321, voice_client=vc)
    bot.get_guild.return_value = guild

    def fake_play(src, after=None):
        if after:
            after(None)

    vc.play.side_effect = fake_play

    # 1. Ordenamiento estricto con asyncio.Condition pese a velocidades opuestas y seq 1 fallando (None)
    class FakeSpec:
        def __init__(self, label):
            self.label = label
            self.closed = False

        def build_source(self):
            s = MagicMock()
            s.cleanup = MagicMock()
            return s

        def close(self):
            self.closed = True

    synth_specs = {}

    async def fake_synth(text, voice, rate="+0%", pitch="+0Hz"):
        if text == "Uno":
            await asyncio.sleep(0.06)
            sp = FakeSpec("Uno")
            synth_specs["Uno"] = sp
            return sp
        if text == "Dos":
            return None  # Fallo/vacío en medio NO debe trabar seq 2
        await asyncio.sleep(0.005)
        sp = FakeSpec("Tres")
        synth_specs["Tres"] = sp
        return sp

    enqueued_labels = []
    orig_queue_put = mgr.queue.put

    async def spy_put(item):
        if isinstance(item, QueueAudioItem) and hasattr(item.payload, "label"):
            enqueued_labels.append(item.payload.label)
        await orig_queue_put(item)

    played_legacy = []

    with (
        patch.object(mgr.queue, "put", side_effect=spy_put),
        patch("cogs.voice.synthesize_tts_stream_source", side_effect=fake_synth),
        patch.object(mgr, "start_worker", new=AsyncMock()),
    ):
        captured_turn = mgr._active_turn_id
        t0 = asyncio.create_task(mgr._enqueue_streaming_sentence(captured_turn, "Uno"))
        t1 = asyncio.create_task(mgr._enqueue_streaming_sentence(captured_turn, "Dos"))
        t2 = asyncio.create_task(mgr._enqueue_streaming_sentence(captured_turn, "Tres"))
        await asyncio.gather(t0, t1, t2)

    assert enqueued_labels == ["Uno", "Tres"]
    assert mgr._synth_inflight_count == 0

    # Vaciar cola manualmente verificando task_done limpia
    while not mgr.queue.empty():
        mgr.queue.get_nowait()
        mgr.queue.task_done()

    # 2. Cancelación en vuelo + spec huérfano tras cambio de turn_id no decrementan _synth_inflight_count del turno nuevo
    mgr._active_turn_id = 10
    mgr._synth_inflight_count = 1
    cancelled_task_finished = False

    async def slow_cancelled(*a, **kw):
        await asyncio.sleep(0.04)
        return FakeSpec("NeverReached")

    with (
        patch("cogs.voice.synthesize_tts_stream_source", side_effect=slow_cancelled),
        patch.object(mgr, "start_worker", new=AsyncMock()),
    ):
        stale_task = asyncio.create_task(mgr._enqueue_streaming_sentence(10, "Viejo"))
        await asyncio.sleep(0.01)
        mgr.interrupt_playback_for_barge_in(uid=99, pre_roll_pcm=b"\x01\x02" * 100)
        mgr._synth_inflight_count = 1  # Simular síntesis activa en turno 11
        try:
            await stale_task
        except asyncio.CancelledError:
            cancelled_task_finished = True

    assert cancelled_task_finished is True
    assert mgr._synth_inflight_count == 1  # No fue decrementado por el finally del turno 10

    # 2b. Si el spec alcanza a retornar tras cambiar _active_turn_id (escudo por race), finally lo cierra
    orphaned_spec = FakeSpec("Orphan")

    async def orphan_returns_after_bump(*a, **kw):
        # Simula barge-in que resetea _synth_inflight_count del turno viejo
        # seguido de un nuevo turno que inicia su propia sintesis (= 1).
        mgr._active_turn_id += 1
        mgr._synth_inflight_count = 1
        return orphaned_spec

    mgr._synth_inflight_count = 0
    cur_t = mgr._active_turn_id
    with (
        patch("cogs.voice.synthesize_tts_stream_source", side_effect=orphan_returns_after_bump),
        patch.object(mgr, "start_worker", new=AsyncMock()),
    ):
        ok_orphan = await mgr._enqueue_streaming_sentence(cur_t, "Carrera")
    assert ok_orphan is False
    assert orphaned_spec.closed is True
    assert mgr._synth_inflight_count == 1
    mgr._synth_inflight_count = 0

    # 3. Coexistencia /speak + legacy (str, False) y on_abort en item stale
    wav_file = tmp_path / "legacy.wav"
    wav_file.write_bytes(b"RIFF")
    abort_reasons = []

    async def fake_synth_for_speak(text, *a, **kw):
        return FakeSpec(text)

    with (
        patch("cogs.voice.synthesize_tts_stream_source", side_effect=fake_synth_for_speak),
        patch("cogs.voice.discord.FFmpegPCMAudio", side_effect=lambda p: played_legacy.append(str(p)) or MagicMock()),
    ):
        await mgr.start_worker()
        await mgr.add_tts_speech("Hola desde speak")
        await mgr.queue.put((str(wav_file), False))
        stale_item = QueueAudioItem(
            payload=FakeSpec("Stale"),
            turn_id=mgr._active_turn_id - 1,
            on_abort=lambda reason="aborted": abort_reasons.append(reason),
        )
        await mgr.queue.put(stale_item)
        await asyncio.wait_for(mgr.queue.join(), timeout=2.0)

    assert len(played_legacy) == 1
    assert abort_reasons == ["stale"]

    # 4. Barge-in mantiene sink activo y _worker_loop vivo, mientras disconnect detiene sink sin vc.disconnect
    mgr.sink.is_running = True
    mgr.last_playback_stop_time = time.time()
    mgr.interrupt_playback_for_barge_in(uid=555, pre_roll_pcm=b"\x10\x20" * 60)
    assert mgr.sink.is_running is True
    assert mgr.last_playback_stop_time == 0.0
    assert mgr.current_task is not None and not mgr.current_task.done()
    assert mgr.sink.buffers[555] == b"\x10\x20" * 60

    stop_count = 0
    orig_stop = mgr.sink.stop

    def spy_stop():
        nonlocal stop_count
        stop_count += 1
        orig_stop()

    mgr.sink.stop = spy_stop
    await mgr._teardown_voice_session(disconnect=False, stop_sink=True, cancel_worker=True)
    assert stop_count == 1
    vc.disconnect.assert_not_called()


def test_mutation_boundary_tts_stream_write_after_finish_ignored():
    from voice_engine.tts_stream import BufferedAudioPipeStream

    pipe = BufferedAudioPipeStream()
    pipe.finish()
    pipe.write_chunk(b"late-bytes")
    assert pipe.read(64) == b""
