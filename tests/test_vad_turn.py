import asyncio
import hashlib
import io
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest


def _make_sine_pcm_48k_stereo(freq_hz: float = 440.0, amplitude: int = 8000, duration_s: float = 0.06) -> bytes:
    n_samples = int(48000 * duration_s)
    t = np.arange(n_samples, dtype=np.float32) / 48000.0
    mono = (np.sin(2.0 * np.pi * freq_hz * t) * amplitude).astype(np.int16)
    stereo = np.column_stack([mono, mono]).reshape(-1)
    return stereo.tobytes()


def test_audio_resampler_and_whisper_log_mel_features():
    from voice_engine.audio_utils import (
        build_slaney_mel_filterbank,
        compute_whisper_log_mel_features,
        pcm_48k_stereo_to_16k_mono_float32,
        pcm_48k_stereo_to_16k_mono_int16,
        truncate_audio_to_last_n_seconds,
    )

    # Vacío o < 12 bytes -> array/bytes vacíos sin NaN
    assert pcm_48k_stereo_to_16k_mono_float32(b"").size == 0
    assert pcm_48k_stereo_to_16k_mono_float32(b"\x01\x02" * 5).size == 0
    assert pcm_48k_stereo_to_16k_mono_int16(b"\x01\x02" * 5) == b""

    # 60ms @ 48kHz stereo = 2880 stereo frames = 11520 bytes (+ 7 bytes cola truncada) -> 960 muestras 16kHz
    pcm_60ms = _make_sine_pcm_48k_stereo(amplitude=12000, duration_s=0.06)
    out_f32 = pcm_48k_stereo_to_16k_mono_float32(pcm_60ms + b"\xff\x01\x02\x03\x04\x05\x06")
    out_i16 = pcm_48k_stereo_to_16k_mono_int16(pcm_60ms)
    assert out_f32.dtype == np.float32
    assert out_f32.shape == (960,)
    assert np.all(np.isfinite(out_f32))
    assert len(out_i16) == 960 * 2

    # Truncado/left-padding 8s (128,000 samples)
    short = np.ones(1000, dtype=np.float32) * 0.5
    padded = truncate_audio_to_last_n_seconds(short, n_seconds=8, sample_rate=16000)
    assert padded.shape == (128000,)
    assert np.all(padded[:-1000] == 0.0)
    assert np.allclose(padded[-1000:], 0.5)

    longer = np.arange(150000, dtype=np.float32)
    trimmed = truncate_audio_to_last_n_seconds(longer, n_seconds=8, sample_rate=16000)
    assert trimmed.shape == (128000,)
    assert trimmed[0] == 150000 - 128000

    # Banco de filtros Slaney y log-mel (1, 80, 800) finite float32
    fb = build_slaney_mel_filterbank()
    assert fb.shape == (201, 80)
    assert np.all(np.isfinite(fb))
    feats = compute_whisper_log_mel_features(out_f32)
    assert feats.shape == (1, 80, 800)
    assert feats.dtype == np.float32
    assert np.all(np.isfinite(feats))
    # Clamp de rango dinámico 8.0 en log10 -> diferencia peak-floor <= 2.0 tras /4.0
    assert float(feats.max() - feats.min()) <= 2.0001
    silent_feats = compute_whisper_log_mel_features(np.zeros(16000, dtype=np.float32))
    assert np.allclose(silent_feats, -1.5, atol=1e-4)


def test_silero_and_smart_turn_missing_or_corrupt_fallbacks(tmp_path):
    from voice_engine.vad_turn import SileroVadOnnx, SmartTurnV3Onnx

    missing = tmp_path / "does_not_exist.onnx"
    corrupt = tmp_path / "corrupt.onnx"
    corrupt.write_bytes(b"not-a-valid-protobuf-onnx-payload")

    for path in (missing, corrupt):
        vad = SileroVadOnnx(model_path=path)
        assert vad.is_onnx_loaded is False
        assert vad.backend_name == "rms_fallback"
        silence_score = vad.predict_chunk(101, np.zeros(512, dtype=np.float32))
        tone_score = vad.predict_chunk(101, np.full(512, 0.5, dtype=np.float32))
        assert silence_score < 0.2
        assert tone_score > 0.5

        st = SmartTurnV3Onnx(model_path=path)
        assert st.is_onnx_loaded is False
        assert st.backend_name == "silero_only"
        complete, prob = st.predict_complete(np.zeros(16000, dtype=np.float32))
        assert complete is True
        assert prob == 1.0

    # Fake session injection para SmartTurnV3Onnx -> valida {"input_features": (1, 80, 800)}
    seen_feeds = []

    class FakeSmartSession:
        def run(self, _outputs, feeds):
            seen_feeds.append({k: (v.shape, str(v.dtype)) for k, v in feeds.items()})
            return [np.array([[0.25]], dtype=np.float32)]

    st_injected = SmartTurnV3Onnx(session=FakeSmartSession(), threshold=0.50)
    assert st_injected.is_onnx_loaded is True
    assert st_injected.backend_name == "smart_turn_v3"
    done, score = st_injected.predict_complete(np.zeros(16000, dtype=np.float32))
    assert done is False
    assert pytest.approx(score, abs=1e-5) == 0.25
    assert seen_feeds == [{"input_features": ((1, 80, 800), "float32")}]


def test_pinned_onnx_download_and_sha256_verification(tmp_path):
    from voice_engine import vad_turn

    payload_vad = b"fake-silero-onnx-bytes"
    digest_vad = hashlib.sha256(payload_vad).hexdigest()
    payload_turn = b"fake-smart-turn-onnx-bytes"
    digest_turn = hashlib.sha256(payload_turn).hexdigest()

    with (
        patch.object(vad_turn, "VOICE_MODEL_DIR", tmp_path),
        patch.object(vad_turn, "SILERO_VAD_SHA256", digest_vad),
        patch.object(vad_turn, "SMART_TURN_SHA256", digest_turn),
    ):
        # 1. Corrupto/incorrecto preexistente sin descarga -> None
        target = tmp_path / "silero_vad.onnx"
        target.write_bytes(b"wrong-bytes")
        assert vad_turn.ensure_silero_vad_model(auto_download=False) is None

        # 2. Digest mismatch en descarga -> limpia temporales y retorna None
        bad_resp = MagicMock()
        bad_resp.__enter__ = lambda s: io.BytesIO(b"tampered")
        bad_resp.__exit__ = lambda s, *a: False
        with patch("voice_engine.vad_turn.urllib.request.urlopen", return_value=bad_resp):
            assert vad_turn.ensure_silero_vad_model(auto_download=True) is None
        assert not any(p.name.endswith(".tmp") for p in tmp_path.iterdir())

        # 3. Digest verificado -> descarga atómica OK para ambos modelos
        ok_vad_resp = MagicMock()
        ok_vad_resp.__enter__ = lambda s: io.BytesIO(payload_vad)
        ok_vad_resp.__exit__ = lambda s, *a: False
        with patch("voice_engine.vad_turn.urllib.request.urlopen", return_value=ok_vad_resp):
            p1 = vad_turn.ensure_silero_vad_model(auto_download=True)
        assert p1 == tmp_path / "silero_vad.onnx"
        assert p1.read_bytes() == payload_vad

        ok_turn_resp = MagicMock()
        ok_turn_resp.__enter__ = lambda s: io.BytesIO(payload_turn)
        ok_turn_resp.__exit__ = lambda s, *a: False
        with patch("voice_engine.vad_turn.urllib.request.urlopen", return_value=ok_turn_resp):
            p2 = vad_turn.ensure_smart_turn_model(auto_download=True)
        assert p2 == tmp_path / "smart-turn-v3.2-cpu.onnx"
        assert p2.read_bytes() == payload_turn


def test_silero_v5_context_window_and_per_speaker_state_isolation():
    from voice_engine.vad_turn import SileroVadOnnx

    calls = []

    class FakeSileroSession:
        def run(self, _outputs, feeds):
            inp = feeds["input"]
            st = feeds["state"]
            sr = feeds["sr"]
            assert inp.shape == (1, 576)
            assert inp.dtype == np.float32
            assert st.shape == (2, 1, 128)
            assert st.dtype == np.float32
            assert sr.shape == ()
            assert sr.dtype == np.int64
            marker = float(st[0, 0, 0])
            calls.append((inp[:, :64].copy(), marker))
            next_st = np.full((2, 1, 128), marker + 1.0, dtype=np.float32)
            return [np.array([[0.8]], dtype=np.float32), next_st]

    vad = SileroVadOnnx(session=FakeSileroSession())
    assert vad.is_onnx_loaded is True

    chunk_a1 = np.full(512, 0.25, dtype=np.float32)
    chunk_b1 = np.full(512, -0.4, dtype=np.float32)
    chunk_a2 = np.full(512, 0.3, dtype=np.float32)

    assert vad.predict_chunk(1, chunk_a1) == pytest.approx(0.8)
    assert vad.predict_chunk(2, chunk_b1) == pytest.approx(0.8)
    assert vad.predict_chunk(1, chunk_a2) == pytest.approx(0.8)

    # Speaker 1 segunda llamada recibe últimos 64 samples de chunk_a1 y marker==1.0 (no contaminado por speaker 2)
    ctx_a2, marker_a2 = calls[2]
    assert marker_a2 == 1.0
    assert np.allclose(ctx_a2, 0.25)
    assert calls[1][1] == 0.0  # Speaker 2 arrancó con estado limpio


def test_vad_turn_detector_20ms_60ms_barge_in_and_latch():
    from voice_engine.vad_turn import VadTurnDetector

    class StaticVad:
        is_onnx_loaded = True
        backend_name = "silero_onnx"

        def __init__(self, prob: float):
            self.prob = prob
            self.resets = []

        def predict_chunk(self, uid: int, chunk: np.ndarray) -> float:
            return self.prob

        def reset_user(self, uid: int) -> None:
            self.resets.append(uid)

    fake_vad = StaticVad(prob=0.90)
    detector = VadTurnDetector(
        vad=fake_vad,
        speech_threshold=0.50,
        barge_in_enabled=True,
        barge_in_prob=0.65,
        barge_in_rms_floor=450,
        barge_in_frames=5,
        pre_roll_max_bytes=48000,
    )

    # 20ms @ 48kHz stereo = 960 stereo frames -> 320 samples @ 16kHz (< 512)
    pcm_20ms = _make_sine_pcm_48k_stereo(amplitude=8000, duration_s=0.02)
    res_short = detector.ingest_packet(uid=42, pcm_48k_stereo=pcm_20ms, is_bot_playing=True)
    assert res_short.chunk_evaluated is False
    assert res_short.should_barge_in is False

    # Ráfaga < 5 frames durante playback (resetear y probar 3 frames -> sin barge-in)
    detector.reset_user(42)
    pcm_60ms = _make_sine_pcm_48k_stereo(amplitude=9000, duration_s=0.06)  # ~960 samples 16k (~1-2 chunks 512)
    for _ in range(2):
        r = detector.ingest_packet(uid=42, pcm_48k_stereo=pcm_60ms, is_bot_playing=True)
        assert r.should_barge_in is False

    # Completar >= 5 frames consecutivos con RMS>=450 y prob>=0.65 -> dispara barge-in + pre_roll <= 48,000
    fired = None
    for _ in range(6):
        r = detector.ingest_packet(uid=42, pcm_48k_stereo=pcm_60ms, is_bot_playing=True)
        if r.should_barge_in:
            fired = r
            break
    assert fired is not None
    assert 0 < len(fired.pre_roll_pcm) <= 48000

    # Con latch activo tras barge-in, incluso paquetes cortos de 20ms mantienen keep_forwarding=True
    r_follow = detector.ingest_packet(uid=42, pcm_48k_stereo=pcm_20ms, is_bot_playing=True)
    assert r_follow.should_barge_in is False
    assert r_follow.keep_forwarding is True

    # Al terminar reproducción (is_bot_playing=False), el latch se resetea limpio
    r_idle = detector.ingest_packet(uid=42, pcm_48k_stereo=pcm_20ms, is_bot_playing=False)
    assert r_idle.keep_forwarding is False
    detector.reset_user(42)
    assert 42 in fake_vad.resets


@pytest.mark.asyncio
async def test_smart_turn_caching_1_5s_cap_sink_guards_and_classic_switch():
    import cogs.voice as voice_mod
    from cogs.voice import GuildVoiceManager, UserSpeechAudioSink, VoiceCog

    bot = MagicMock()
    bot.loop = MagicMock()  # No es asyncio.AbstractEventLoop -> ruta sincrónica sin hilos
    mgr = GuildVoiceManager(guild_id=321, bot=bot)
    mgr.handle_user_speech = AsyncMock()
    sink = UserSpeechAudioSink(mgr)

    user = MagicMock(spec=voice_mod.discord.Member)
    user.id = 777
    user.bot = False
    user.display_name = "Nero"

    # 1. data.pcm is None no lanza error, ni usa executor en MagicMock loop
    sink.write(user, SimpleNamespace(pcm=None))
    assert sink._vad_executor is None

    loud_60ms = _make_sine_pcm_48k_stereo(amplitude=9000, duration_s=0.06)
    sink.write(user, SimpleNamespace(pcm=loud_60ms))
    assert sink._vad_executor is None
    assert 777 in sink.buffers

    # 2. SmartTurn cacheado por len(buf) y techo 1.5s en _silence_watcher_loop
    calls = []

    class DeferSmartTurn:
        is_onnx_loaded = True
        backend_name = "smart_turn_v3"

        def predict_complete(self, arr):
            calls.append(len(arr))
            return False, 0.30

    mgr.smart_turn = DeferSmartTurn()
    sink.buffers[777] = bytearray(loud_60ms * 5)  # >= MIN_SPEECH_BYTES (57,600)
    sink.last_audio_time[777] = time.time() - 0.50  # > 0.35s pero < 1.5s

    await sink._poll_silence_once()
    await sink._poll_silence_once()
    assert len(calls) == 1  # No re-evalúa ONNX en cada tick con buffer sin cambios
    assert mgr.handle_user_speech.await_count == 0

    # Crece el buffer -> invalida caché y re-evalúa una vez más
    sink.buffers[777].extend(loud_60ms)
    sink._smart_turn_cache.pop(777, None)
    await sink._poll_silence_once()
    assert len(calls) == 2

    # Pasa el techo de 1.5s -> fuerza flush sin esperar más
    sink.last_audio_time[777] = time.time() - 1.60
    await sink._poll_silence_once()
    await asyncio.gather(*list(sink._speech_tasks), return_exceptions=True)
    mgr.handle_user_speech.assert_awaited_once()
    sink.stop()

    # 3. Executor real con loop activo, backpressure (>25 in-flight) y shutdown seguro
    loop = asyncio.get_running_loop()
    real_bot = MagicMock()
    real_bot.loop = loop
    mgr2 = GuildVoiceManager(guild_id=654, bot=real_bot)
    sink2 = UserSpeechAudioSink(mgr2)
    for _ in range(30):
        sink2.write(user, SimpleNamespace(pcm=loud_60ms))
    assert sink2._vad_executor is not None
    assert sink2._inflight_vad_futures <= 25
    sink2.stop()
    assert sink2.is_running is False

    # 4. /voice_engine classic y _fallback_to_classic llaman ensure_vad_ready()
    cog = VoiceCog(real_bot)
    mgr3 = cog.get_manager(777)
    mgr3.voice_engine = "live"
    ctx = MagicMock()
    ctx.guild = MagicMock(id=777)
    vc = MagicMock()
    vc.is_connected.return_value = True
    vc.is_playing.return_value = False
    ctx.voice_client = vc
    ctx.reply = AsyncMock()
    motor_choice = SimpleNamespace(value="classic", name="Classic")

    with (
        patch.object(mgr3, "ensure_vad_ready", new=AsyncMock()) as mock_vad_ready,
        patch.object(mgr3, "start_worker", new=AsyncMock()),
    ):
        await cog.voice_engine.callback(cog, ctx, motor_choice)
        mock_vad_ready.assert_awaited_once()


def test_mutation_boundary_audio_utils_sub_group_bytes():
    from voice_engine.audio_utils import pcm_48k_stereo_to_16k_mono_float32

    # len < 12 -> usable == 0 -> empty array (kills LtE->Lt on usable <= 0)
    out = pcm_48k_stereo_to_16k_mono_float32(b"\x01\x02\x03\x04")
    assert out.size == 0
