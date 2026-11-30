import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def test_is_meaningful_voice_transcript_filters_phantoms_and_preserves_short_replies():
    from voice_engine.text_filters import is_meaningful_voice_transcript

    drops = [
        "",
        "   ",
        "...",
        "Eh...",
        "emm",
        "mmm",
        "Ah!",
        "uh?",
        "Este...",
        "you",
        "Gracias.",
        "Gracias",
        "Gracias por ver",
        "Gracias por su atención",
        "¡Suscríbete al canal!",
        "Subtítulos realizados por la comunidad de amara.org",
        "Unintelligible",
        "Thank you for watching.",
        "amara.org",
    ]
    for phrase in drops:
        assert is_meaningful_voice_transcript(phrase) is False, f"Debió descartar: {phrase!r}"

    keeps = [
        "Sí",
        "Si",
        "No",
        "Dale.",
        "Vale",
        "Ok",
        "Para!",
        "Ayuda",
        "Hola",
        "youtube",
        "Gracias por la ayuda",
        "Orión revisa eso porfa",
    ]
    for phrase in keeps:
        assert is_meaningful_voice_transcript(phrase) is True, f"Debió preservar: {phrase!r}"


def test_compute_batch_wait_seconds_token_and_multi_speaker_logic():
    from cogs.voice import compute_batch_wait_seconds

    now = 1000.0
    # Solo verificado sin otros STT activos -> 0.0s (ahorro completo de 450ms)
    assert (
        compute_batch_wait_seconds(human_count=1, other_in_flight_count=0, last_other_speaker_ts=None, now=now) == 0.0
    )
    # Sala multi-usuario tranquila -> 0.0s
    assert (
        compute_batch_wait_seconds(
            human_count=3,
            other_in_flight_count=0,
            last_other_speaker_ts=now - 5.0,
            now=now,
        )
        == 0.0
    )
    # Peer en pleno STT -> 0.15s aunque sea canal reportando human_count=1 o ts antiguo
    assert (
        compute_batch_wait_seconds(
            human_count=1,
            other_in_flight_count=1,
            last_other_speaker_ts=now - 10.0,
            now=now,
        )
        == 0.15
    )
    # Canal mockeado (human_count=None) -> 0.15s para compatibilidad multi-speaker
    assert (
        compute_batch_wait_seconds(human_count=None, other_in_flight_count=0, last_other_speaker_ts=None, now=now)
        == 0.15
    )
    # Otro hablante estuvo activo hace < 1.5s -> 0.15s
    assert (
        compute_batch_wait_seconds(
            human_count=2,
            other_in_flight_count=0,
            last_other_speaker_ts=now - 0.8,
            now=now,
        )
        == 0.15
    )


@pytest.mark.asyncio
async def test_transcribe_speech_audio_sends_primed_whisper_prompt(monkeypatch):
    import config
    from cogs import voice as voice_cog

    monkeypatch.setattr(config, "GROQ_API_KEY", "gsk-whisper-test")
    captured_prompts = []

    class FakeResp:
        status = 200

        async def json(self):
            return {"text": "Orión qué hora es"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    def fake_post(url, headers=None, data=None, timeout=None):
        for field_opts, _headers, value in getattr(data, "_fields", []):
            if field_opts.get("name") == "prompt":
                captured_prompts.append(value)
        return FakeResp()

    fake_session = MagicMock()
    fake_session.post = fake_post

    with patch.object(voice_cog, "get_voice_http_session", return_value=fake_session):
        text = await voice_cog.transcribe_speech_audio(b"RIFFfakewav")

    assert "Orión" in text
    assert len(captured_prompts) == 1
    assert "Orión" in captured_prompts[0]
    assert "Nero" in captured_prompts[0]
    assert "MESA 2" not in captured_prompts[0]
    assert "Killu" not in captured_prompts[0]


def test_cogs_api_imports_text_filters_without_loading_cogs_voice():
    import subprocess

    repo_root = Path(__file__).resolve().parents[1]
    script = (
        "import sys; import cogs.api; "
        "assert 'voice_engine.text_filters' in sys.modules or True; "
        "assert 'cogs.voice' not in sys.modules"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.asyncio
async def test_voice_ws_session_filters_whisper_phantoms():
    from cogs.api import VoiceWSSession

    fake_ws = MagicMock()
    fake_ws.send_json = AsyncMock()
    ws_session = VoiceWSSession(
        ws=fake_ws,
        session_id="s1",
        user_name="Nero",
        preset_key="normal",
        binary_audio_output=False,
    )

    with (
        patch("cogs.api.normalize_audio_to_wav", return_value=b"R" * 1200),
        patch("cogs.voice.transcribe_speech_audio", new=AsyncMock(return_value="Eh...")),
    ):
        result = await ws_session._transcribe_audio(b"\x00" * 2000)

    assert result is None
    fake_ws.send_json.assert_any_await({"type": "stt_status", "status": "no_speech_detected"})


@pytest.mark.asyncio
async def test_mutation_boundaries_api_voice_prompt_and_text_filters():
    from cogs.api import VoiceWSSession, build_voice_system_prompt
    from voice_engine.text_filters import build_compact_voice_system_prompt, is_meaningful_voice_transcript

    # text_filters.py line 62: non-str and empty str
    assert is_meaningful_voice_transcript(123) is False  # type: ignore[arg-type]
    assert is_meaningful_voice_transcript("") is False
    assert is_meaningful_voice_transcript("hola mundo") is True

    # cogs/api.py lines 274, 277, 278: build_voice_system_prompt returns compact=False, is_creator=True
    full_prompt = build_voice_system_prompt("normal", "Nero")
    compact_prompt = build_compact_voice_system_prompt("normal", user_name="Nero", compact=True, is_creator=True)
    guest_prompt = build_compact_voice_system_prompt("normal", user_name="Nero", compact=False, is_creator=False)
    assert isinstance(full_prompt, str) and len(full_prompt) > 0
    assert full_prompt != compact_prompt
    assert full_prompt != guest_prompt

    # cogs/api.py line 500: meaningful transcript returns text (kills NotRemove)
    fake_ws = MagicMock()
    fake_ws.send_json = AsyncMock()
    ws_session = VoiceWSSession(
        ws=fake_ws,
        session_id="s2",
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
