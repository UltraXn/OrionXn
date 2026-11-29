import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest


@pytest.mark.asyncio
async def test_guild_voice_manager_serializes_and_batches_concurrent_speakers():
    from cogs.voice import GuildVoiceManager

    bot = MagicMock()
    mgr = GuildVoiceManager(guild_id=12345, bot=bot)
    mgr.voice_engine = "classic"
    mgr.active_text_channel = MagicMock()
    mgr.active_text_channel.send = AsyncMock()

    # Dos usuarios distintos en la llamada de voz
    member_a = MagicMock(spec=discord.Member)
    member_a.id = 10001
    member_a.display_name = "PaNana"
    member_a.display_avatar.url = "http://example.com/panana.png"
    member_a.voice = MagicMock()

    member_b = MagicMock(spec=discord.Member)
    member_b.id = 10002
    member_b.display_name = "PanKillu"
    member_b.display_avatar.url = "http://example.com/killu.png"
    member_b.voice = MagicMock()

    fake_pcm = b"\x00\x00" * 48000

    executed_prompts = []

    async def fake_run_agent_loop(*args, **kwargs):
        # Simular tiempo de procesamiento
        prompt = kwargs.get("user_message", "")
        executed_prompts.append(prompt)
        await asyncio.sleep(0.05)
        return "Respuesta coordinada a ambos"

    with (
        patch("cogs.voice.pcm_to_wav", return_value=(b"fake_wav", 500)),
        patch("cogs.voice.transcribe_speech_audio", new_callable=AsyncMock) as mock_stt,
        patch("orion_bot.run_agent_loop", side_effect=fake_run_agent_loop),
    ):
        # Simular que Whisper transcribe textos diferentes para cada uno
        async def mock_stt_dispatch(wav_bytes, prompt=None):
            nonlocal mock_stt_call_count
            mock_stt_call_count += 1
            if mock_stt_call_count == 1:
                return "¿Orion, qué opinas del dibujo?"
            return "Sí Orion, dime si te gusta la corona."

        mock_stt_call_count = 0
        mock_stt.side_effect = mock_stt_dispatch

        # Disparar ambos audios concurrentemente (como ocurre en Discord cuando dos personas hablan a la vez)
        task_a = asyncio.create_task(mgr.handle_user_speech(member_a, fake_pcm))
        task_b = asyncio.create_task(mgr.handle_user_speech(member_b, fake_pcm))

        await asyncio.gather(task_a, task_b)

        # Verificación: Se ejecutó exactamente 1 turno batched y coordinado (cero colisiones ni atropellos)
        assert len(executed_prompts) == 1, (
            f"Debería agrupar en un solo turno coordinado, pero hubo {len(executed_prompts)} ejecuciones"
        )
        combined_text = executed_prompts[0]
        assert "dibujo" in combined_text
        assert "corona" in combined_text
        assert "PaNana" in combined_text
        assert "PanKillu" in combined_text
