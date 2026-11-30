import asyncio
import contextlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest


def test_is_fatal_live_error_detects_depleted_credits_and_auth():
    from voice_engine.gemini_live_bridge import is_fatal_live_error

    assert is_fatal_live_error(
        RuntimeError("APIError('1011 None. Your prepayment credits are depleted. Please go to AI Studio...')")
    )
    assert is_fatal_live_error(RuntimeError("403 PERMISSION_DENIED: API_KEY_INVALID"))
    assert is_fatal_live_error(RuntimeError("401 UNAUTHENTICATED"))
    assert not is_fatal_live_error(ConnectionResetError("1006 unexpected EOF"))
    assert not is_fatal_live_error(TimeoutError("WebSocket ping timeout"))


@pytest.mark.asyncio
async def test_live_session_stops_and_calls_on_fatal_error_without_looping(monkeypatch):
    import voice_engine.gemini_live_bridge as bridge
    from voice_engine.gemini_live_bridge import GeminiLiveSession

    fatal_errors = []
    connect_calls = 0

    class BrokenConnectCtx:
        async def __aenter__(self):
            nonlocal connect_calls
            connect_calls += 1
            raise RuntimeError("APIError('1011 None. Your prepayment credits are depleted.')")

        async def __aexit__(self, exc_type, exc, tb):
            return False

    fake_client = MagicMock()
    fake_client.aio.live.connect = MagicMock(return_value=BrokenConnectCtx())
    monkeypatch.setattr(bridge.genai, "Client", lambda **kwargs: fake_client)

    session = GeminiLiveSession(
        api_key="test-key",
        on_fatal_error=lambda exc: fatal_errors.append(str(exc)),
    )
    session._is_running = True
    await session._run_session()

    assert connect_calls == 1, "No debe reintentar indefinidamente ante créditos agotados"
    assert not session._is_running
    assert len(fatal_errors) == 1
    assert "prepayment credits are depleted" in fatal_errors[0]


@pytest.mark.asyncio
async def test_manager_falls_back_to_classic_when_live_session_fails_fatally():
    from cogs.voice import GuildVoiceManager

    bot = MagicMock()
    bot.loop = asyncio.get_running_loop()
    vc = MagicMock()
    vc.is_connected.return_value = True
    vc.is_playing.return_value = False
    guild = MagicMock()
    guild.voice_client = vc
    bot.get_guild.return_value = guild

    mgr = GuildVoiceManager(guild_id=12345, bot=bot)
    mgr.voice_engine = "live"
    mgr.active_text_channel = MagicMock()
    mgr.active_text_channel.send = AsyncMock()

    with patch("cogs.voice.GeminiLiveSession") as mock_live_cls:
        captured = {}

        def make_live(**kwargs):
            captured.update(kwargs)
            inst = MagicMock()
            inst.audio_source = MagicMock()
            inst.start = MagicMock()
            inst.stop = MagicMock()
            return inst

        mock_live_cls.side_effect = make_live
        with patch("cogs.voice.config.GEMINI_LIVE_API_KEY", "test-key"):
            await mgr.start_live_session(vc)

        assert mgr.live_session is not None
        vc.source = mgr.live_session.audio_source

        # Simular error fatal de créditos agotados desde GeminiLiveSession
        captured["on_fatal_error"](RuntimeError("1011 Your prepayment credits are depleted"))
        await asyncio.sleep(0.05)

    assert mgr.voice_engine == "classic"
    assert mgr.live_session is None
    vc.stop_playing.assert_called_once()
    vc.stop.assert_not_called()
    assert mgr.current_task is not None
    mgr.active_text_channel.send.assert_awaited_once()


def test_sink_falls_back_to_classic_buffer_when_live_session_is_missing_and_accepts_user():
    from cogs.voice import UserSpeechAudioSink

    manager = SimpleNamespace(voice_engine="live", live_session=None, is_actively_speaking=False)
    sink = UserSpeechAudioSink(manager)

    user = MagicMock(spec=discord.User)
    user.id = 777
    user.bot = False
    user.display_name = "Nero"

    loud_pcm = b"\x00\x10" * 1920  # 3840 bytes con energía > FRAME_RMS_SPEECH_GATE
    sink.write(user, SimpleNamespace(pcm=loud_pcm))

    assert 777 in sink.buffers
    assert len(sink.buffers[777]) == len(loud_pcm)
    assert sink.user_members[777] is user


@pytest.mark.asyncio
async def test_join_upgrades_plain_voice_client_to_voice_recv_and_listens():
    from cogs.voice import VoiceCog

    bot = MagicMock()
    bot.loop = asyncio.get_running_loop()
    cog = VoiceCog(bot)
    mgr = cog.get_manager(999)
    mgr.voice_engine = "classic"

    plain_vc = MagicMock(spec=discord.VoiceClient)
    plain_vc.channel = MagicMock()
    plain_vc.channel.id = 555
    plain_vc.channel.name = "General"
    plain_vc.is_connected.return_value = True
    plain_vc.disconnect = AsyncMock()

    recv_vc = MagicMock()
    recv_vc.channel = plain_vc.channel
    recv_vc.is_connected.return_value = True
    recv_vc.is_listening.return_value = False
    recv_vc.listen = MagicMock()

    target_channel = MagicMock(spec=discord.VoiceChannel)
    target_channel.id = 555
    target_channel.name = "General"
    target_channel.connect = AsyncMock(return_value=recv_vc)

    ctx = MagicMock()
    ctx.guild = MagicMock()
    ctx.guild.id = 999
    ctx.guild.voice_client = plain_vc
    ctx.voice_client = plain_vc
    ctx.channel = MagicMock()
    ctx.reply = AsyncMock()

    with patch("cogs.voice.voice_recv") as mock_vr:
        mock_vr.VoiceRecvClient = type("FakeVoiceRecvClient", (), {})
        mock_vr.AudioSink = object
        await cog._connect_to_voice(ctx, target_channel, mgr)

    plain_vc.disconnect.assert_awaited_once_with(force=True)
    target_channel.connect.assert_awaited_once()
    recv_vc.listen.assert_called_once()
    assert mgr.sink is not None
    mgr.sink.stop()
    if mgr.current_task:
        mgr.current_task.cancel()


@pytest.mark.asyncio
async def test_tools_connect_or_move_voice_uses_voice_recv_and_starts_listening():
    import tools
    from cogs.voice import VoiceCog

    bot = MagicMock()
    bot.loop = asyncio.get_running_loop()
    cog = VoiceCog(bot)
    mgr = cog.get_manager(888)
    mgr.voice_engine = "classic"
    bot.get_cog.return_value = cog

    recv_vc = MagicMock()
    recv_vc.is_connected.return_value = True
    recv_vc.is_listening.return_value = False
    recv_vc.listen = MagicMock()

    target_channel = MagicMock(spec=discord.VoiceChannel)
    target_channel.id = 123
    target_channel.name = "Sala"
    target_channel.connect = AsyncMock(return_value=recv_vc)

    guild = MagicMock()
    guild.id = 888
    guild.voice_client = None

    with patch.object(tools, "_DISCORD_BOT_INSTANCE", bot), patch("cogs.voice.voice_recv") as mock_vr:
        mock_vr.VoiceRecvClient = type("FakeVoiceRecvClient", (), {})
        mock_vr.AudioSink = object
        result = await tools._connect_or_move_voice(guild, target_channel)

    assert "Escucha" in result or "Conectado" in result or "conectó" in result
    assert target_channel.connect.call_args.kwargs.get("cls") is not None
    recv_vc.listen.assert_called_once()
    assert mgr.sink is not None
    mgr.sink.stop()
    if mgr.current_task:
        mgr.current_task.cancel()


def test_build_dynamic_context_block_injects_live_voice_call_state():
    import orion_bot

    voice_ch = MagicMock(spec=discord.VoiceChannel)
    voice_ch.id = 1016583014056218734
    voice_ch.name = "La Pecerita"

    human = MagicMock()
    human.bot = False
    human.display_name = "Nero"
    bot_member = MagicMock()
    bot_member.bot = True
    bot_member.display_name = "OrionXn"
    voice_ch.members = [human, bot_member]

    vc = MagicMock()
    vc.is_connected.return_value = True
    vc.channel = voice_ch
    vc.is_listening = MagicMock(return_value=True)

    guild = MagicMock()
    guild.name = "Pecerita Server"
    guild.id = 922461634121846815
    guild.voice_client = vc

    text_ch = MagicMock(spec=discord.TextChannel)
    text_ch.name = "general"
    text_ch.guild = guild

    fake_mgr = SimpleNamespace(is_listening=True, voice_engine="classic")
    fake_voice_cog = MagicMock()
    fake_voice_cog.managers = {guild.id: fake_mgr}

    with patch.object(orion_bot.bot, "get_cog", return_value=fake_voice_cog):
        ctx = orion_bot.build_dynamic_context_block(
            permission_level=0,
            user_name="Nero",
            user_id=256492108041551873,
            channel=text_ch,
        )

    assert "CONECTADO" in ctx
    assert "La Pecerita" in ctx
    assert "Nero" in ctx
    assert "classic" in ctx

    # También cuando está desconectado debe indicarlo explícitamente
    guild.voice_client = None
    with patch.object(orion_bot.bot, "get_cog", return_value=fake_voice_cog):
        ctx_off = orion_bot.build_dynamic_context_block(
            permission_level=0,
            user_name="Nero",
            user_id=256492108041551873,
            channel=text_ch,
        )
    assert "Desconectado" in ctx_off


@pytest.mark.asyncio
async def test_worker_loop_releases_stale_live_audio_source_before_tts(tmp_path):
    from cogs.voice import GuildVoiceManager

    bot = MagicMock()
    bot.loop = asyncio.get_running_loop()
    mgr = GuildVoiceManager(guild_id=321, bot=bot)
    mgr.voice_engine = "live"

    fake_live = MagicMock()
    fake_live.audio_source = MagicMock()
    mgr.live_session = fake_live

    vc = MagicMock()
    vc.is_connected.return_value = True
    vc.is_playing.return_value = True
    vc.source = fake_live.audio_source

    def fake_play(src, after=None):
        if after:
            after(None)

    vc.play.side_effect = fake_play
    guild = MagicMock()
    guild.voice_client = vc
    bot.get_guild.return_value = guild

    wav_file = tmp_path / "tts.wav"
    wav_file.write_bytes(b"RIFF")

    with patch("cogs.voice.discord.FFmpegPCMAudio", return_value=MagicMock()):
        await mgr.start_worker()
        await mgr.queue.put((str(wav_file), False))
        await asyncio.wait_for(mgr.queue.join(), timeout=2.0)

    vc.stop_playing.assert_called()
    vc.stop.assert_not_called()
    vc.play.assert_called_once()
    assert mgr.voice_engine == "classic"
    assert mgr.live_session is None
    if mgr.current_task:
        mgr.current_task.cancel()


@pytest.mark.asyncio
async def test_voice_cog_cleans_up_sink_and_live_on_external_disconnect():
    from cogs.voice import VoiceCog

    bot = MagicMock()
    bot.user = MagicMock()
    bot.user.id = 466739420553281565
    cog = VoiceCog(bot)

    mgr = cog.get_manager(922461634121846815)
    mgr.live_session = MagicMock()
    mgr.sink = MagicMock()

    member = MagicMock(spec=discord.Member)
    member.id = 466739420553281565
    member.guild = MagicMock()
    member.guild.id = 922461634121846815
    member.guild.voice_client = None

    before = SimpleNamespace(channel=MagicMock())
    after = SimpleNamespace(channel=None)

    await cog._cleanup_on_bot_disconnect(member, before, after)

    assert mgr.live_session is None
    mgr.sink.stop.assert_called_once()


def test_record_voice_turn_metrics_math_and_defaults():
    from cogs.voice import record_voice_turn_metrics

    metrics = record_voice_turn_metrics(
        t_start=10.0,
        t_stt_done=10.24,
        t_batch_done=10.24,
        t_llm_first_sentence=10.72,
        t_tts_first_chunk=10.85,
        t_playback_start=10.90,
        smart_turn_ms=28,
    )
    assert metrics["stt_ms"] == 240
    assert metrics["batch_ms"] == 0
    assert metrics["smart_turn_ms"] == 28
    assert metrics["llm_ttfb_ms"] == 480
    assert metrics["tts_init_ms"] == 130
    assert metrics["total_to_audio_ms"] == 900
    assert "[Voice Latency]" in metrics["summary"]
    assert "total_to_audio=900ms" in metrics["summary"]

    zeroed = record_voice_turn_metrics(
        t_start=10.0,
        t_stt_done=9.5,
        t_batch_done=None,
        t_llm_first_sentence=None,
        t_tts_first_chunk=10.1,
        t_playback_start=None,
        smart_turn_ms=-7,
    )
    assert zeroed["stt_ms"] == 0
    assert zeroed["batch_ms"] == 0
    assert zeroed["smart_turn_ms"] == 0
    assert zeroed["llm_ttfb_ms"] == 0
    assert zeroed["tts_init_ms"] == 0
    assert zeroed["total_to_audio_ms"] == 0


@pytest.mark.asyncio
async def test_voice_turn_span_streaming_parentage_and_worker_closure():
    import telemetry
    from cogs.voice import GuildVoiceManager

    bot = MagicMock()
    mgr = GuildVoiceManager(guild_id=777, bot=bot)
    mgr.voice_engine = "classic"
    mgr.listen_mode = "continuous"
    mgr.active_text_channel = MagicMock()
    mgr.active_text_channel.send = AsyncMock()

    member = MagicMock(spec=discord.Member)
    member.id = 256492108041551873
    member.display_name = "Nero"
    member.display_avatar.url = "https://example.com/a.png"
    member.voice = MagicMock()

    vc = MagicMock()
    vc.is_connected.return_value = True
    vc.is_playing.return_value = False
    vc.play.side_effect = lambda src, after=None: after(None) if after else None
    vc.channel = MagicMock(members=[member])
    guild = MagicMock(id=777, voice_client=vc)
    bot.get_guild.return_value = guild

    created_spans = []
    emitted_spans = []
    orig_start_span = telemetry.start_span

    def spy_start_span(*args, **kwargs):
        sp = orig_start_span(*args, **kwargs)
        sp._test_end_calls = 0
        orig_end = sp.end

        def counted_end(*e_args, **e_kwargs):
            sp._test_end_calls += 1
            return orig_end(*e_args, **e_kwargs)

        sp.end = counted_end
        created_spans.append(sp)
        return sp

    child_links = {}

    async def fake_run_agent_loop(**kwargs):
        on_sentence = kwargs.get("on_sentence")
        child = telemetry.start_span("turn", "agent_loop")
        child_links["trace_id"] = child.trace_id
        child_links["parent_id"] = child.parent_id
        child.end()
        if on_sentence:
            await on_sentence("Hola mundo.")
        return "Hola mundo."

    class FakeSpec:
        def build_source(self):
            return MagicMock(cleanup=MagicMock())

        def close(self):
            pass

    mgr._last_smart_turn_ms[member.id] = 35
    fake_pcm = b"\x01\x02" * 24000
    secret_prompt = "SECRETO_DLP_RAW_PROMPT dime la hora"

    try:
        with (
            patch("telemetry.start_span", side_effect=spy_start_span),
            patch("telemetry._emit", side_effect=emitted_spans.append),
            patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF_WAV", 600)),
            patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value=secret_prompt)),
            patch("orion_bot.run_agent_loop", side_effect=fake_run_agent_loop),
            patch("cogs.voice.synthesize_tts_stream_source", new=AsyncMock(return_value=FakeSpec())),
            patch.object(mgr, "start_worker", new=AsyncMock()),
        ):
            await mgr.handle_user_speech(member, fake_pcm)

        voice_spans = [s for s in created_spans if s.kind == "voice" and s.name == "voice_turn"]
        assert len(voice_spans) == 1
        voice_span = voice_spans[0]
        assert voice_span._ended is False
        assert voice_span not in emitted_spans
        assert telemetry.current_span() is None
        assert child_links["trace_id"] == voice_span.trace_id
        assert child_links["parent_id"] == voice_span.span_id

        with patch("telemetry._emit", side_effect=emitted_spans.append):
            await mgr.start_worker()
            await asyncio.wait_for(mgr.queue.join(), timeout=2.0)

        vc.play.assert_called_once()
        assert voice_span._ended is True
        assert voice_span._test_end_calls == 1
        assert voice_span in emitted_spans
        assert voice_span.status == "ok"
        assert voice_span.attrs["smart_turn_ms"] == 35
        assert voice_span.attrs["vad_backend"] == mgr.vad_detector.vad.backend_name
        assert voice_span.attrs["turn_backend"] == mgr.smart_turn.backend_name
        assert voice_span.attrs.get("provider")
        for key in ("stt_ms", "batch_ms", "llm_ttfb_ms", "tts_init_ms", "total_to_audio_ms"):
            assert isinstance(voice_span.attrs[key], int) and voice_span.attrs[key] >= 0
        assert "SECRETO_DLP_RAW_PROMPT" not in repr(voice_span.to_record())
    finally:
        if mgr.current_task and not mgr.current_task.done():
            mgr.current_task.cancel()


@pytest.mark.asyncio
async def test_voice_turn_span_closes_once_on_dedup_leave_empty_worker_abort_and_barge_in():
    import telemetry
    from cogs.voice import GuildVoiceManager

    bot = MagicMock()
    mgr = GuildVoiceManager(guild_id=888, bot=bot)
    mgr.voice_engine = "classic"
    mgr.listen_mode = "continuous"
    mgr.active_text_channel = MagicMock()
    mgr.active_text_channel.send = AsyncMock()

    member_a = MagicMock(spec=discord.Member)
    member_a.id = 1001
    member_a.display_name = "Nero"
    member_a.display_avatar.url = "https://example.com/1.png"
    member_a.voice = MagicMock()

    member_b = MagicMock(spec=discord.Member)
    member_b.id = 1002
    member_b.display_name = "Killu"
    member_b.display_avatar.url = "https://example.com/2.png"
    member_b.voice = MagicMock()

    vc = MagicMock()
    vc.is_connected.return_value = True
    vc.is_playing.return_value = False
    vc.disconnect = AsyncMock()
    vc.channel = MagicMock(members=[member_a, member_b])
    guild = MagicMock(id=888, voice_client=vc)
    bot.get_guild.return_value = guild

    created_spans = []
    orig_start_span = telemetry.start_span

    def spy_start_span(*args, **kwargs):
        sp = orig_start_span(*args, **kwargs)
        sp._test_end_calls = 0
        orig_end = sp.end

        def counted_end(*e_args, **e_kwargs):
            sp._test_end_calls += 1
            return orig_end(*e_args, **e_kwargs)

        sp.end = counted_end
        created_spans.append(sp)
        return sp

    fake_pcm = b"\x01\x02" * 24000

    class FakeSpec:
        def __init__(self):
            self.closed = False

        def build_source(self):
            return MagicMock(cleanup=MagicMock())

        def close(self):
            self.closed = True

    try:
        with (
            patch("telemetry.start_span", side_effect=spy_start_span),
            patch("telemetry._emit"),
        ):
            # 1. Filtro temprano (RMS bajo)
            with patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 50)):
                await mgr.handle_user_speech(member_a, fake_pcm)
            s1 = [s for s in created_spans if s.kind == "voice"]
            assert len(s1) == 1 and s1[0]._ended and s1[0]._test_end_calls == 1 and s1[0].status == "filtered"

            # 2. Peer deduplication + sintesis vacia (spec=None)
            async def slow_stt(*_a, **_kw):
                await asyncio.sleep(0.01)
                return "hola amigos"

            async def slow_empty_agent(**kwargs):
                on_sentence = kwargs.get("on_sentence")
                await asyncio.sleep(0.02)
                if on_sentence:
                    await on_sentence("Hola amigos.")
                return "Hola amigos."

            with (
                patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 600)),
                patch("cogs.voice.transcribe_speech_audio", side_effect=slow_stt),
                patch("orion_bot.run_agent_loop", side_effect=slow_empty_agent),
                patch("cogs.voice.synthesize_tts_stream_source", new=AsyncMock(return_value=None)),
            ):
                t_a = asyncio.create_task(mgr.handle_user_speech(member_a, fake_pcm))
                t_b = asyncio.create_task(mgr.handle_user_speech(member_b, fake_pcm))
                await asyncio.gather(t_a, t_b)

            round2 = [s for s in created_spans[1:] if s.kind == "voice"]
            assert len(round2) == 2
            assert all(s._ended and s._test_end_calls == 1 for s in round2)
            assert sorted(s.status for s in round2) == ["empty", "filtered"]

            # 3. Trigger de salida temprano (LEAVE_TRIGGER_PHRASES)
            idx3 = len(created_spans)
            with (
                patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 600)),
                patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="chao orion vete")),
                patch("orion_bot.run_agent_loop", side_effect=AssertionError("No debe llamar LLM")),
            ):
                await mgr.handle_user_speech(member_a, fake_pcm)
            s3 = [s for s in created_spans[idx3:] if s.kind == "voice"]
            assert len(s3) == 1 and s3[0]._ended and s3[0]._test_end_calls == 1 and s3[0].status == "aborted"
            vc.disconnect.assert_awaited_once_with(force=True)

            # 4. Worker abort: disconnected + stale QueueAudioItem.on_abort
            idx4 = len(created_spans)
            vc.is_connected.return_value = False
            with (
                patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 600)),
                patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="dime algo")),
                patch("orion_bot.run_agent_loop", new=AsyncMock(return_value="Corto.")),
                patch("cogs.voice.synthesize_tts_stream_source", new=AsyncMock(return_value=FakeSpec())),
            ):
                await mgr.handle_user_speech(member_a, fake_pcm)
                await asyncio.wait_for(mgr.queue.join(), timeout=2.0)
            s4 = [s for s in created_spans[idx4:] if s.kind == "voice"]
            assert len(s4) == 1 and s4[0]._ended and s4[0]._test_end_calls == 1 and s4[0].status == "aborted"

            idx5 = len(created_spans)
            vc.is_connected.return_value = True
            with (
                patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 600)),
                patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="otra cosa")),
                patch("orion_bot.run_agent_loop", new=AsyncMock(return_value="Otro corto.")),
                patch("cogs.voice.synthesize_tts_stream_source", new=AsyncMock(return_value=FakeSpec())),
                patch.object(mgr, "start_worker", new=AsyncMock()),
            ):
                await mgr.handle_user_speech(member_a, fake_pcm)
            mgr._active_turn_id += 1
            await mgr.start_worker()
            await asyncio.wait_for(mgr.queue.join(), timeout=2.0)
            s5 = [s for s in created_spans[idx5:] if s.kind == "voice"]
            assert len(s5) == 1 and s5[0]._ended and s5[0]._test_end_calls == 1 and s5[0].status == "aborted"

            # 5. Barge-in antes del primer playback durante sintesis en vuelo
            idx6 = len(created_spans)
            synth_started = asyncio.Event()

            async def slow_synth(*a, **kw):
                synth_started.set()
                await asyncio.sleep(5.0)
                return FakeSpec()

            async def streaming_agent(**kwargs):
                await kwargs["on_sentence"]("Primera frase.")
                await asyncio.sleep(5.0)
                return "Primera frase."

            with (
                patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 600)),
                patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="cuentame un cuento")),
                patch("orion_bot.run_agent_loop", side_effect=streaming_agent),
                patch("cogs.voice.synthesize_tts_stream_source", side_effect=slow_synth),
            ):
                turn_task = asyncio.create_task(mgr.handle_user_speech(member_a, fake_pcm))
                await asyncio.wait_for(synth_started.wait(), timeout=2.0)
                mgr.interrupt_playback_for_barge_in(uid=member_b.id, pre_roll_pcm=b"\x01\x02" * 20)
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.wait_for(turn_task, timeout=2.0)

            s6 = [s for s in created_spans[idx6:] if s.kind == "voice"]
            assert len(s6) == 1 and s6[0]._ended and s6[0]._test_end_calls == 1 and s6[0].status == "aborted"

        assert all(s._ended for s in created_spans), "Cero spans abiertos filtrados"
    finally:
        if mgr.current_task and not mgr.current_task.done():
            mgr.current_task.cancel()


@pytest.mark.asyncio
async def test_voice_listener_watchdog_recovers_dropped_listener_and_dead_router():
    from cogs.voice import GuildVoiceManager

    bot = MagicMock()
    bot.loop = asyncio.get_running_loop()
    mgr = GuildVoiceManager(guild_id=777, bot=bot)
    mgr.is_listening = True

    vc = MagicMock()
    vc.is_connected.return_value = True
    vc.is_listening.return_value = False
    vc._reader = None
    guild = MagicMock()
    guild.voice_client = vc
    bot.get_guild.return_value = guild

    with patch("cogs.voice.voice_recv", object()):
        # Caso 1: vc.is_listening() == False -> watchdog re-adjunta sink
        recovered = mgr.ensure_voice_listener_alive(reason="post_playback")
        assert recovered is True
        assert mgr.sink is not None and mgr.sink.is_running is True
        vc.listen.assert_called_once_with(mgr.sink)

        # Caso 2: listener sano y router vivo -> no hace nada
        vc.listen.reset_mock()
        vc.stop_listening.reset_mock()
        vc.is_listening.return_value = True
        alive_router = MagicMock()
        alive_router.is_alive.return_value = True
        vc._reader = SimpleNamespace(packet_router=alive_router)
        assert mgr.ensure_voice_listener_alive(reason="periodic_watchdog") is False
        vc.listen.assert_not_called()

        # Caso 3: vc.is_listening() sigue True pero PacketRouter murió -> stop_listening + listen
        dead_router = MagicMock()
        dead_router.is_alive.return_value = False
        vc._reader = SimpleNamespace(packet_router=dead_router)
        recovered_router = mgr.ensure_voice_listener_alive(reason="periodic_watchdog")
        assert recovered_router is True
        vc.stop_listening.assert_called_once()
        vc.listen.assert_called_once_with(mgr.sink)

        # Caso 4: escucha desactivada manualmente -> no re-adjunta
        vc.listen.reset_mock()
        mgr.is_listening = False
        vc.is_listening.return_value = False
        assert mgr.ensure_voice_listener_alive(reason="periodic_watchdog") is False
        vc.listen.assert_not_called()

    if mgr.sink:
        mgr.sink.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("transcript", "expected_target"),
    [
        ("Orión.", "Orión."),
        ("¡Orión!", "¡Orión!"),
        ("Orión... ?", "Orión... ?"),
        ("Orión, ¿?", "Orión, ¿?"),
        ("Orión. ¿Qué hora es?", "Qué hora es?"),
        ("Orion, dime el clima", "dime el clima"),
    ],
)
async def test_wake_word_never_leaves_bare_punctuation_as_target_prompt(transcript, expected_target):
    from cogs.voice import GuildVoiceManager

    bot = MagicMock()
    bot.loop = asyncio.get_running_loop()
    mgr = GuildVoiceManager(guild_id=778, bot=bot)
    mgr.listen_mode = "wake_word"

    member = MagicMock(spec=discord.Member)
    member.id = 42
    member.display_name = "Nero"

    with (
        patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 600)),
        patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value=transcript)),
    ):
        res = await mgr._validate_user_speech(member, b"\x01\x02" * 500)

    assert res is not None
    clean_prompt, target_prompt = res
    assert clean_prompt == transcript
    assert target_prompt == expected_target
    assert target_prompt != "."


@pytest.mark.asyncio
async def test_barge_in_uses_stop_playing_without_killing_voice_recv_listener():
    from cogs.voice import GuildVoiceManager, UserSpeechAudioSink

    bot = MagicMock()
    bot.loop = asyncio.get_running_loop()
    mgr = GuildVoiceManager(guild_id=779, bot=bot)
    mgr.sink = UserSpeechAudioSink(mgr)

    class FakeVoiceRecvClient:
        def __init__(self):
            self.stop_playing_calls = 0
            self.stop_listening_calls = 0
            self.stop_calls = 0

        def stop_playing(self):
            self.stop_playing_calls += 1

        def stop_listening(self):
            self.stop_listening_calls += 1
            if mgr.sink:
                mgr.sink.cleanup()

        def stop(self):
            self.stop_calls += 1
            self.stop_playing()
            self.stop_listening()

    vc = FakeVoiceRecvClient()
    guild = MagicMock()
    guild.voice_client = vc
    bot.get_guild.return_value = guild

    pre_roll = b"\x01\x02" * 40
    mgr.interrupt_playback_for_barge_in(uid=99, pre_roll_pcm=pre_roll)

    assert vc.stop_playing_calls == 1
    assert vc.stop_calls == 0
    assert vc.stop_listening_calls == 0
    assert mgr.sink.is_running is True
    assert bytes(mgr.sink.buffers[99]) == pre_roll
    mgr.sink.stop()


def test_mutation_boundaries_voice_warn_throttle_and_resolve_cls(monkeypatch):
    import cogs.voice as voice_mod

    if voice_mod.voice_recv is not None:
        # cogs/voice.py line 64: exact >= 15.0 boundary
        voice_mod._LAST_DECODE_WARN_AT.clear()
        voice_mod._LAST_DECODE_WARN_AT[999] = 100.0
        monkeypatch.setattr(voice_mod.time, "monotonic", lambda: 115.0)
        with patch.object(voice_mod.logger, "warning") as mock_warn:
            voice_mod._warn_decode_throttled(999, "exact-boundary")
        mock_warn.assert_called_once_with("exact-boundary")

        # cogs/voice.py line 154: _resolve_voice_recv_cls respects raw vs mocked class
        fake_cls = type("FakeVR", (), {})
        with patch.object(voice_mod.voice_recv, "VoiceRecvClient", fake_cls):
            assert voice_mod._resolve_voice_recv_cls() is fake_cls
        with patch.object(voice_mod.voice_recv, "VoiceRecvClient", voice_mod._RAW_VOICE_RECV_CLS):
            assert voice_mod._resolve_voice_recv_cls() is voice_mod._OrionVoiceRecvClient

@pytest.mark.asyncio
async def test_voice_defaults_wake_word_pause_commands_48khz_and_auto_join():
    import io
    import wave

    import orion_bot
    from cogs.voice import GuildVoiceManager, pcm_to_wav
    from inference import SemanticRouter
    from orion_tools.tool_router import retrieve_relevant_tools
    from voice_engine.text_filters import is_meaningful_voice_transcript

    # 1. Default listen_mode es wake_word
    bot = MagicMock()
    mgr = GuildVoiceManager(guild_id=901, bot=bot)
    assert mgr.listen_mode == "wake_word"

    # 2. Alucinación de prompt-leak filtrada
    assert is_meaningful_voice_transcript("MESA 2, La Pecerita, Twitch, Killu.") is False

    # 3. pcm_to_wav entrega 48kHz mono por defecto
    pcm_48k = b"\x10\x00\x20\x00" * 480
    wav_bytes, rms = pcm_to_wav(pcm_48k)
    assert rms > 0
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getframerate() == 48000
        assert wf.getnchannels() == 1

    # 4. Ordenes de silencio/espera con wake-word abortan playback sin mandar al LLM
    member = MagicMock(spec=discord.Member)
    member.id = 256492108041551873
    member.display_name = "PanNero de Uva"
    for phrase in ("Orión, cállate", "Orión, espérame un segundo", "Orión, guarda silencio", "Orión, pausa esto"):
        with (
            patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 800)),
            patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value=phrase)),
            patch.object(mgr, "_abort_audio_pipeline") as mock_abort,
        ):
            res = await mgr._validate_user_speech(member, pcm_48k)
        assert res is None
        mock_abort.assert_called_once_with(abort_reason="user_pause")

    # 5. "orion conectate al canal" selecciona voice_join y escala a primary en voz
    tools_selected = retrieve_relevant_tools("orion conectate al canal", perm_level=0)
    assert tools_selected is not None
    assert "voice_join" in {t["function"]["name"] for t in tools_selected}
    assert SemanticRouter().voice_action_regex.search("orion muévete a mesa 1") is not None

    # 6. Identidad del creador y entidades registradas en sala compartida conservan su RBAC real
    id_ctx = orion_bot.resolve_user_identity_context(orion_bot.CREATOR_SNOWFLAKE_ID, "PanNero de Uva", perm_level=3)
    assert "rol real: Nivel 0" in id_ctx
    assert "Nivel 3 efectivo" in id_ctx

    fake_identities = {
        777001: {
            "canonical_name": "Killu",
            "primary_call_name": "Killu",
            "aliases": ["KilluVT"],
            "relation": "Amiga de confianza (Nivel 1)",
            "directive": "Trato cercano",
        }
    }
    with (
        patch.object(orion_bot, "load_known_user_identities", return_value=fake_identities),
        patch.object(orion_bot, "get_user_permission_level", return_value=1),
    ):
        compact_ctx = orion_bot.build_dynamic_context_block(
            permission_level=3,
            user_name="KilluBysmali",
            user_id=777001,
            voice_mode=True,
            compact_voice=True,
        )
    assert "Killu" in compact_ctx
    assert "RBAC real: Nivel 1" in compact_ctx
    assert "permiso efectivo sala compartida: Nivel 3" in compact_ctx


@pytest.mark.asyncio
async def test_crowd_conversation_user_timer_room_followup_silence_and_selective_barge_in(monkeypatch):
    from cogs import voice as voice_mod
    from cogs.voice import GuildVoiceManager

    now_box = [1000.0]
    monkeypatch.setattr(voice_mod.time, "monotonic", lambda: now_box[0])

    bot = MagicMock()
    bot.loop = asyncio.get_running_loop()
    mgr = GuildVoiceManager(guild_id=955, bot=bot)
    mgr.listen_mode = "wake_word"
    mgr.active_text_channel = MagicMock()
    mgr.active_text_channel.send = AsyncMock()

    member_a = MagicMock(spec=discord.Member)
    member_a.id = 101
    member_a.bot = False
    member_a.display_name = "Nero"
    member_a.name = "nero"
    member_a.display_avatar.url = "https://example.com/a.png"
    member_a.voice = MagicMock()

    member_b = MagicMock(spec=discord.Member)
    member_b.id = 202
    member_b.bot = False
    member_b.display_name = "Killu"
    member_b.name = "killu"
    member_b.display_avatar.url = "https://example.com/b.png"
    member_b.voice = MagicMock()

    vc = MagicMock()
    vc.is_connected.return_value = True
    vc.is_playing.return_value = False
    vc.channel = MagicMock(members=[member_a, member_b])
    guild = MagicMock(id=955, voice_client=vc)
    bot.get_guild.return_value = guild

    pcm = b"\x10\x00\x20\x00" * 480

    # 1. Sin wake-word ni timers activos -> ignorado
    with (
        patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 800)),
        patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="hola qué tal")),
    ):
        assert await mgr._validate_user_speech(member_a, pcm) is None

    # 2. Usuario A dice wake-word -> abre timer individual de 30s
    with (
        patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 800)),
        patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="Orión, dime el clima")),
    ):
        res_a1 = await mgr._validate_user_speech(member_a, pcm)
    assert res_a1 == ("Orión, dime el clima", "dime el clima")
    assert mgr._has_active_user_conversation(member_a.id) is True
    assert mgr._has_active_user_conversation(member_b.id) is False

    # 3. Barge-in selectivo en multitud: A puede interrumpir, B aún no
    assert mgr._can_barge_in(member_a.id) is True
    assert mgr._can_barge_in(member_b.id) is False

    # 4. Usuario A habla sin wake-word dentro de 30s -> aceptado, pero si nombra a Killu -> ignorado (0ms)
    now_box[0] += 10.0
    with (
        patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 800)),
        patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="Oye Killu, pásame el link")),
    ):
        assert await mgr._validate_user_speech(member_a, pcm) is None

    with (
        patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 800)),
        patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="¿y mañana también?")),
    ):
        res_a2 = await mgr._validate_user_speech(member_a, pcm)
    assert res_a2 == ("¿y mañana también?", "¿y mañana también?")

    # 5. Al abrir ventana de sala activa (12s), Usuario B entra como candidato con gate [SILENCE]
    mgr._touch_user_conversation(member_a.id, open_room_window=True)
    now_box[0] += 4.0
    with (
        patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 800)),
        patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="¿y el domingo?")),
    ):
        res_b = await mgr._validate_user_speech(member_b, pcm)
    assert res_b == ("¿y el domingo?", "¿y el domingo?")
    assert member_b.id in mgr._room_followup_candidates

    # 5a. Si LLM responde [SILENCE] para candidato B -> no TTS, no embed, no promueve a B
    turn_b = {
        "speaker_display": "Killu",
        "speaker_id": member_b.id,
        "channel_member": member_b,
        "effective_target_prompt": "pásame el agua",
        "raw_transcript": "pásame el agua",
        "embed_author_name": 'Killu: "pásame el agua"',
        "avatar_url": member_b.display_avatar.url,
    }
    captured_ctx = {}

    async def fake_agent_silence(**kwargs):
        captured_ctx["recent"] = kwargs.get("recent_channel_context", "")
        captured_ctx["on_sentence"] = kwargs.get("on_sentence")
        return "[SILENCE]"

    with (
        patch("orion_bot.run_agent_loop", side_effect=fake_agent_silence),
        patch.object(mgr, "enqueue_sentences", new=AsyncMock(return_value=True)) as mock_enq,
    ):
        status_sil = await mgr._run_voice_agent_turn(turn_b)
    assert status_sil == "filtered"
    assert "[MODO SALA ACTIVA]" in captured_ctx["recent"]
    assert captured_ctx["on_sentence"] is None
    mock_enq.assert_not_awaited()
    mgr.active_text_channel.send.assert_not_awaited()
    assert mgr._has_active_user_conversation(member_b.id) is False

    # 5b. Si LLM responde contenido real para candidato B -> TTS + embed + B promovido con timer propio
    mgr._room_followup_candidates.add(member_b.id)
    with (
        patch("orion_bot.run_agent_loop", new=AsyncMock(return_value="El domingo estará despejado.")),
        patch.object(mgr, "enqueue_sentences", new=AsyncMock(return_value=True)) as mock_enq_ok,
    ):
        status_ok = await mgr._run_voice_agent_turn(turn_b)
    assert status_ok == "handed_off"
    mock_enq_ok.assert_awaited_once()
    assert mgr._has_active_user_conversation(member_b.id) is True
    assert mgr._can_barge_in(member_b.id) is True

    # 6. Comando de pausa ("espérame") de B expira el timer de B sin tocar el de A
    with (
        patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 800)),
        patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="espérame un segundo")),
        patch.object(mgr, "_abort_audio_pipeline") as mock_abort,
    ):
        assert await mgr._validate_user_speech(member_b, pcm) is None
    mock_abort.assert_called_once_with(abort_reason="user_pause")
    assert mgr._has_active_user_conversation(member_b.id) is False
    assert mgr._has_active_user_conversation(member_a.id) is True

    # 7. Tras expirar 30s de A, ambos vuelven a requerir wake-word
    now_box[0] += 35.0
    assert mgr._has_active_user_conversation(member_a.id) is False
    with (
        patch("cogs.voice.pcm_to_wav", return_value=(b"RIFF", 800)),
        patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="sigues ahí")),
    ):
        assert await mgr._validate_user_speech(member_a, pcm) is None


@pytest.mark.asyncio
async def test_leave_trigger_phonetic_variants_and_call_text_chat_awareness():
    import orion_bot
    from cogs.voice import VoiceCog, _matches_leave_trigger

    for phrase in (
        "No, déjala, puede irte.",
        "Descorrectate.",
        "Orión desconéctate",
        "puedes irte ya",
        "sal de la llamada",
        "retírate por favor",
    ):
        assert _matches_leave_trigger(phrase) is True, phrase
    assert _matches_leave_trigger("hola qué tal") is False

    # Consciencia del chat de la llamada (MESA 1) con resolución de entidad registrada
    bot = MagicMock()
    bot.loop = asyncio.get_running_loop()
    cog = VoiceCog(bot)
    mgr = cog.get_manager(966)

    vc_ch = MagicMock()
    vc_ch.id = 555111
    vc = MagicMock()
    vc.is_connected.return_value = True
    vc.channel = vc_ch

    guild = MagicMock()
    guild.id = 966
    guild.voice_client = vc
    bot.get_guild.return_value = guild

    msg = MagicMock(spec=discord.Message)
    msg.guild = guild
    msg.channel = vc_ch
    msg.attachments = []
    msg.author = MagicMock()
    msg.author.bot = False
    msg.author.id = 888001
    msg.author.display_name = "Pan de Galletas"
    msg.clean_content = "pero si eso, ya voy alguito mejor"

    fake_ids = {888001: {"canonical_name": "Danni", "primary_call_name": "Danni", "aliases": ["Dani"]}}
    with patch.object(orion_bot, "load_known_user_identities", return_value=fake_ids):
        await cog.track_voice_images_on_message(msg)

    ctx_block = mgr._build_recent_call_chat_context()
    assert "CHAT DE TEXTO DE LA LLAMADA" in ctx_block
    assert "Danni (Pan de Galletas)" in ctx_block
    assert "ya voy alguito mejor" in ctx_block

    # seed_recent_call_chat precarga mensajes escritos ANTES del /join
    mgr2 = cog.get_manager(967)
    assert "NO inventes mensajes" in mgr2._build_recent_call_chat_context()

    async def fake_history(limit=15):
        yield msg

    vc_ch.history = fake_history
    with patch.object(orion_bot, "load_known_user_identities", return_value=fake_ids):
        await mgr2.seed_recent_call_chat(vc_ch)
    seeded = mgr2._build_recent_call_chat_context()
    assert "Danni (Pan de Galletas)" in seeded
    assert "ya voy alguito mejor" in seeded
