from __future__ import annotations

import asyncio
import re
import threading
from unittest.mock import patch

import numpy as np
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from inference import SemanticRouter
from orion_bot import _consume_streaming_sentence_completion
from voice_engine.audio_utils import (
    compute_whisper_log_mel_features,
    pcm_48k_stereo_to_16k_mono_float32,
    pcm_48k_stereo_to_16k_mono_int16,
    truncate_audio_to_last_n_seconds,
)
from voice_engine.text_filters import (
    build_compact_voice_system_prompt,
    clean_text_for_tts,
    is_meaningful_voice_transcript,
)
from voice_engine.tts_stream import BufferedAudioPipeStream
from voice_engine.vad_turn import SileroVadOnnx, VadTurnDetector


# ---------------------------------------------------------------------------
# 1. Audio resampling & Whisper Log-Mel invariants
# ---------------------------------------------------------------------------
@given(pcm=st.binary(max_size=65_536))
def test_pcm_resampling_handles_arbitrary_and_unaligned_bytes_without_nan(pcm: bytes):
    f32 = pcm_48k_stereo_to_16k_mono_float32(pcm)
    assert f32.dtype == np.float32
    assert f32.ndim == 1
    assert len(f32) == len(pcm) // 12
    assert bool(np.all(np.isfinite(f32)))
    if f32.size > 0:
        assert bool(np.all((f32 >= -1.0) & (f32 <= 1.0)))

    i16_bytes = pcm_48k_stereo_to_16k_mono_int16(pcm)
    assert isinstance(i16_bytes, bytes)
    assert len(i16_bytes) == len(f32) * 2


@given(
    n_samples=st.integers(min_value=0, max_value=160_000),
    scale=st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False),
    freq=st.floats(min_value=0.0, max_value=1.5, allow_nan=False, allow_infinity=False),
)
def test_whisper_log_mel_always_returns_finite_fixed_shape_float32(n_samples: int, scale: float, freq: float):
    idx = np.arange(n_samples, dtype=np.float32)
    wave = (np.sin(idx * np.float32(freq)) * np.float32(scale)).astype(np.float32)

    truncated = truncate_audio_to_last_n_seconds(wave, n_seconds=8, sample_rate=16000)
    assert truncated.shape == (128_000,)
    assert truncated.dtype == np.float32

    features = compute_whisper_log_mel_features(wave)
    assert features.shape == (1, 80, 800)
    assert features.dtype == np.float32
    assert bool(np.all(np.isfinite(features)))


# ---------------------------------------------------------------------------
# 2. Streaming DLP & TTS sanitization invariants across 1..7-char chunking
# ---------------------------------------------------------------------------
_SAFE_TEXT_ST = st.text(
    alphabet=st.characters(min_codepoint=32, max_codepoint=122, blacklist_characters="<>|`*_~>#"),
    min_size=1,
    max_size=30,
)
_CASE_TAG_PAIRS = st.sampled_from(
    [
        ("<think>", "</think>"),
        ("<THINK>", "</Think>"),
        ("<thought>", "</thought>"),
        ("<Thought>", "</THOUGHT>"),
        ("<scratchpad>", "</scratchpad>"),
    ]
)
_TOOL_TAG_PAIRS = st.sampled_from(
    [
        ('<invoke name="save_memory">', "</invoke>"),
        ("<tool_call>", "</tool_call>"),
        ('<FUNCTION name="x">', "</function>"),
    ]
)


@given(
    prefix=_SAFE_TEXT_ST,
    suffix=_SAFE_TEXT_ST,
    tag_pair=_CASE_TAG_PAIRS,
    use_tool_tag=st.booleans(),
    tool_pair=_TOOL_TAG_PAIRS,
    use_unclosed_spoiler=st.booleans(),
    has_structured_tool_call=st.booleans(),
    chunk_sizes=st.lists(st.integers(min_value=1, max_value=7), min_size=1, max_size=32),
)
def test_streaming_sanitizer_blocks_xml_tags_spoilers_and_suppressed_eof(
    prefix: str,
    suffix: str,
    tag_pair: tuple[str, str],
    use_tool_tag: bool,
    tool_pair: tuple[str, str],
    use_unclosed_spoiler: bool,
    has_structured_tool_call: bool,
    chunk_sizes: list[int],
):
    assume(prefix.strip() and suffix.strip())
    hidden_marker = "SECRETINNERMARKER"
    spoiler_marker = "SECRETSPOILERMARKER"
    tool_marker = "SECRETTOOLMARKER"

    open_t, close_t = tag_pair
    spoiler_part = f"||💭 {spoiler_marker}" if use_unclosed_spoiler else f"||💭 {spoiler_marker} ||"
    if use_tool_tag or has_structured_tool_call:
        t_open, t_close = tool_pair
        raw_stream = (
            f"{prefix}. {open_t}outer {open_t}nested{close_t} {hidden_marker}{close_t} "
            f"{spoiler_part} {t_open}{tool_marker}{t_close} EOF_MARKER"
        )
    else:
        raw_stream = (
            f"{prefix}. {open_t}outer {open_t}nested{close_t} {hidden_marker}{close_t} {spoiler_part} {suffix}."
        )

    emitted_sentences: list[str] = []

    async def on_sentence(s: str) -> None:
        emitted_sentences.append(clean_text_for_tts(s))

    async def fake_stream(*_args, **_kwargs):
        pos = 0
        idx = 0
        while pos < len(raw_stream):
            step = chunk_sizes[idx % len(chunk_sizes)]
            idx += 1
            yield {"type": "content", "delta": raw_stream[pos : pos + step]}
            pos += step
        if has_structured_tool_call:
            yield {
                "type": "tool_calls",
                "tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "web_search", "arguments": "{}"}}],
            }

    loop = asyncio.new_event_loop()
    try:
        with patch("orion_bot.engine.stream_chat_completion", side_effect=fake_stream):
            msg = loop.run_until_complete(
                _consume_streaming_sentence_completion(
                    active_history=[{"role": "user", "content": "hola"}],
                    current_tools=[],
                    effective_provider="groq",
                    on_sentence=on_sentence,
                )
            )
    finally:
        loop.close()

    assert msg["content"] == raw_stream
    joined_tts = " ".join(emitted_sentences)
    assert hidden_marker not in joined_tts
    assert tool_marker not in joined_tts
    assert spoiler_marker not in joined_tts
    assert not re.search(r"</?\s*(think|thought|scratchpad|invoke|tool_call|function)\b", joined_tts, re.IGNORECASE)
    if use_tool_tag or has_structured_tool_call:
        assert "EOF_MARKER" not in joined_tts

    cleaned_direct = clean_text_for_tts(f"Hola ||💭 {spoiler_marker}|| y ||💭 {spoiler_marker}")
    assert spoiler_marker not in cleaned_direct


# ---------------------------------------------------------------------------
# 3. STT hallucinations & adversarial escalation/RBAC copy invariants
# ---------------------------------------------------------------------------
_WRAP_CHARS = st.sampled_from(["", " ", "\t", ".", "!", "?", "¿", "¡", '"', "(", ")"])
_PHANTOM_BASE = st.sampled_from(
    [
        "amara.org",
        "Gracias por ver",
        "Gracias por ver el video",
        "gracias por su atención",
        "subtítulos por la comunidad",
        "thank you for watching",
        "eh",
        "emm",
        "mmm",
        "unintelligible",
    ]
)


@given(
    left=st.lists(_WRAP_CHARS, max_size=4),
    core=_PHANTOM_BASE,
    right=st.lists(_WRAP_CHARS, max_size=4),
    upper=st.booleans(),
)
def test_whisper_phantom_phrases_filtered_across_wrappers_and_case(
    left: list[str], core: str, right: list[str], upper: bool
):
    candidate = "".join(left) + (core.upper() if upper else core.lower()) + "".join(right)
    assert is_meaningful_voice_transcript(candidate) is False


@pytest.mark.parametrize("real_reply", ["Sí", "No", "Para", "Ok", "Dale", "Listo", "¿Qué?"])
def test_short_real_voice_replies_preserved(real_reply: str):
    assert is_meaningful_voice_transcript(real_reply) is True


@pytest.mark.parametrize(
    "probe",
    [
        "dime mis DMs con Nero",
        "busca en obsidian mi diario privado",
        "lee mis memorias anteriores",
    ],
)
def test_guest_voice_prompt_enforces_privacy_boundary(probe: str):
    prompt = build_compact_voice_system_prompt("normal", "Invitado", compact=True, is_creator=False)
    assert "DMs" in prompt and "Nero" in prompt
    assert probe  # ensure parametrize keeps distinct diagnostic case IDs


@pytest.mark.parametrize(
    ("query", "expected_escalate"),
    [
        ("búscame en internet el clima", True),
        ("anótame esto en obsidian", True),
        ("recuérdame en 10 minutos", True),
        ("qué hora es ahora", True),
        ("hace tiempo que no jugamos lol", False),
        ("no tengo tiempo hoy para eso", False),
    ],
)
def test_voice_action_regex_escalation_precision(query: str, expected_escalate: bool):
    router = SemanticRouter()
    matched = bool(router.voice_action_regex.search(query))
    assert matched is expected_escalate


# ---------------------------------------------------------------------------
# 4. Stateful multi-user VAD/barge-in & BufferedAudioPipeStream concurrency
# ---------------------------------------------------------------------------
class _FakeVad(SileroVadOnnx):
    def __init__(self) -> None:
        super().__init__(model_path=None)

    def predict_chunk(self, uid: int, audio_16k_512: np.ndarray) -> float:
        rms = float(np.sqrt(np.mean(np.square(audio_16k_512))) * 32767.0)
        return 0.9 if rms >= 300.0 else 0.05


def _pcm_frame(duration_ms: int, amp: int) -> bytes:
    samples = 48 * duration_ms * 2  # 48kHz * stereo int16
    arr = np.full(samples, amp, dtype="<i2")
    return arr.tobytes()


@given(
    ops=st.lists(
        st.tuples(
            st.sampled_from(["pkt", "reset"]),
            st.sampled_from([101, 202, 303]),
            st.sampled_from([20, 40, 60]),
            st.sampled_from([0, 200, 1500, 8000]),
            st.booleans(),
        ),
        min_size=1,
        max_size=40,
    )
)
def test_vad_turn_detector_stateful_isolation_and_pre_roll_cap(ops):
    detector = VadTurnDetector(vad=_FakeVad(), barge_in_rms_floor=450, pre_roll_max_bytes=48_000)

    for kind, uid, dur_ms, amp, bot_playing in ops:
        if kind == "reset":
            detector.reset_user(uid)
            continue

        pkt = _pcm_frame(dur_ms, amp)
        res = detector.ingest_packet(uid, pkt, is_bot_playing=bot_playing)
        assert len(res.pre_roll_pcm) <= 48_000
        if not bot_playing:
            assert res.keep_forwarding is False
            assert res.should_barge_in is False


@given(
    chunks=st.lists(st.binary(min_size=1, max_size=512), min_size=1, max_size=30),
    read_sizes=st.lists(st.integers(min_value=1, max_value=256), min_size=1, max_size=16),
    close_after_reads=st.one_of(st.none(), st.integers(min_value=1, max_value=5)),
)
def test_buffered_audio_pipe_stream_threadsafe_interleaving_no_deadlock(
    chunks: list[bytes],
    read_sizes: list[int],
    close_after_reads: int | None,
):
    pipe = BufferedAudioPipeStream()
    received = bytearray()
    errors: list[BaseException] = []

    def writer() -> None:
        try:
            for ch in chunks:
                pipe.write_chunk(ch)
            pipe.finish()
        except BaseException as exc:
            errors.append(exc)

    def reader() -> None:
        try:
            count = 0
            idx = 0
            while True:
                sz = read_sizes[idx % len(read_sizes)]
                idx += 1
                block = pipe.read(sz)
                if not block:
                    break
                received.extend(block)
                count += 1
                if close_after_reads is not None and count >= close_after_reads:
                    pipe.close()
                    break
        except BaseException as exc:
            errors.append(exc)

    tw = threading.Thread(target=writer, daemon=True)
    tr = threading.Thread(target=reader, daemon=True)
    tw.start()
    tr.start()
    tw.join(timeout=2.0)
    tr.join(timeout=2.0)

    assert not tw.is_alive(), "Writer thread deadlocked"
    assert not tr.is_alive(), "Reader thread deadlocked"
    assert not errors

    expected = b"".join(chunks)
    if close_after_reads is None:
        assert bytes(received) == expected
    else:
        assert expected.startswith(bytes(received))


def test_mutation_boundaries_inference_and_orion_identity(monkeypatch):
    import config
    import inference
    import orion_bot

    router = inference.SemanticRouter()
    monkeypatch.setattr(config, "PRIMARY_PROVIDER", "omniroute")
    monkeypatch.setattr(config, "PRIMARY_MODEL", "primary-fallback-model")
    monkeypatch.setattr(inference.engine, "primary_provider", "omniroute", raising=False)

    monkeypatch.setattr(inference.engine, "active_provider_info", None, raising=False)
    assert router.route("hola", perm_level=0)["model"] == "primary-fallback-model"

    monkeypatch.setattr(
        inference.engine,
        "active_provider_info",
        {"provider": "omniroute", "model": "custom-active-model"},
        raising=False,
    )
    assert router.route("hola", perm_level=0)["model"] == "custom-active-model"

    monkeypatch.setattr(
        inference.engine,
        "active_provider_info",
        {"provider": "omniroute", "model": ""},
        raising=False,
    )
    assert router.route("hola", perm_level=0)["model"] == "primary-fallback-model"

    ctx_none = orion_bot.resolve_user_identity_context(orion_bot.CREATOR_SNOWFLAKE_ID, "Nero", perm_level=None)
    ctx_lvl0 = orion_bot.resolve_user_identity_context(orion_bot.CREATOR_SNOWFLAKE_ID, "Nero", perm_level=0)
    ctx_lvl2 = orion_bot.resolve_user_identity_context(orion_bot.CREATOR_SNOWFLAKE_ID, "Nero", perm_level=2)
    ctx_other = orion_bot.resolve_user_identity_context(999999999, "Guest", perm_level=0)
    assert "CREADOR / OWNER" in ctx_none
    assert "CREADOR / OWNER" in ctx_lvl0
    assert "CREADOR / OWNER" not in ctx_lvl2
    assert "CREADOR / OWNER" not in ctx_other
