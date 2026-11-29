import time
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest


@pytest.mark.asyncio
async def test_guild_voice_manager_is_actively_speaking():
    from cogs.voice import GuildVoiceManager

    bot = MagicMock()
    mgr = GuildVoiceManager(guild_id=12345, bot=bot)

    # Inicialmente en silencio
    assert not mgr.is_actively_speaking

    # Cuando is_playing es True
    mgr.is_playing = True
    assert mgr.is_actively_speaking
    mgr.is_playing = False

    # Cuando is_synthesizing es True
    mgr.is_synthesizing = True
    assert mgr.is_actively_speaking
    mgr.is_synthesizing = False

    # Cuando hay audios en cola
    await mgr.queue.put(("fake_path.mp3", True))
    assert mgr.is_actively_speaking
    await mgr.queue.get()
    mgr.queue.task_done()

    # Ventana de decaimiento acústico (cooldown post-playback)
    mgr.last_playback_stop_time = time.time()
    assert mgr.is_actively_speaking

    # Si pasaron más de 2 segundos, ya no se considera activo
    mgr.last_playback_stop_time = time.time() - 2.5
    assert not mgr.is_actively_speaking


def test_is_acoustic_self_echo_detection():
    from cogs.voice import GuildVoiceManager

    bot = MagicMock()
    mgr = GuildVoiceManager(guild_id=12345, bot=bot)

    orion_speech = (
        "Pero sí, toda la razón, llevo como cuatro mensajes diciendo que me caigo de sueño "
        "y sigo acá pegado en la barra dando jugo. Cuéntame antes de que me apague de verdad."
    )
    mgr.record_spoken_phrase(orion_speech)

    # 1. Eco como fragmento de subcadena exacto captado por el micro del usuario
    echo_sample_1 = "me caigo de sueño y sigo acá pegado"
    is_echo, ratio, match = mgr.is_acoustic_self_echo(echo_sample_1)
    assert is_echo, f"Debería detectar eco por subcadena: {ratio}"
    assert "barra dando jugo" in match

    # 2. Eco con ligera variación de Whisper / puntuación
    echo_sample_2 = "cuéntame antes de que me apague de verdad"
    is_echo, ratio, match = mgr.is_acoustic_self_echo(echo_sample_2)
    assert is_echo, f"Debería detectar eco: {ratio}"

    # 3. Eco con solapamiento léxico de varias palabras
    echo_sample_3 = "toda la razón llevo cuatro mensajes diciendo"
    is_echo, ratio, match = mgr.is_acoustic_self_echo(echo_sample_3)
    assert is_echo, f"Debería detectar eco por token overlap: {ratio}"

    # 4. Mensaje genuino de un usuario real que NO es eco
    genuine_user_query = "Orion, qué opinas del nuevo trailer de Silent Hill?"
    is_echo, ratio, _ = mgr.is_acoustic_self_echo(genuine_user_query)
    assert not is_echo, f"No debería ser clasificado como eco: {ratio}"


@pytest.mark.asyncio
async def test_handle_user_speech_discards_echo_without_calling_agent():
    from cogs.voice import GuildVoiceManager

    bot = MagicMock()
    mgr = GuildVoiceManager(guild_id=12345, bot=bot)
    mgr.active_text_channel = MagicMock()
    mgr.active_text_channel.send = AsyncMock()

    orion_speech = "Ándate a dormir mejor po, nos vemos mañana."
    mgr.record_spoken_phrase(orion_speech)

    member = MagicMock(spec=discord.Member)
    member.id = 99999
    member.display_name = "PaNana"
    member.display_avatar.url = "http://example.com/avatar.png"
    member.voice = MagicMock()
    member.voice.channel = MagicMock()

    # Audio simulado con transcripción que coincide con el eco
    fake_pcm = b"\x00\x00" * 48000  # 1 seg de dummy PCM

    with (
        patch("cogs.voice.pcm_to_wav", return_value=(b"fake_wav", 500)),
        patch("cogs.voice.transcribe_speech_audio", new_callable=AsyncMock) as mock_stt,
        patch("orion_bot.run_agent_loop", new_callable=AsyncMock) as mock_agent,
    ):
        # Whisper transcribe el eco captado por los parlantes de PaNana
        mock_stt.return_value = "Ándate a dormir mejor po"

        await mgr.handle_user_speech(member, fake_pcm)

        # Se debe descartar antes de llamar a run_agent_loop
        mock_agent.assert_not_called()
        # No se debe enviar ningún embed al canal de texto
        mgr.active_text_channel.send.assert_not_called()
