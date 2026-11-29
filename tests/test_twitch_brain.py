from unittest.mock import AsyncMock, patch

import pytest

from twitch.brain import TwitchBrain


@pytest.fixture
def brain():
    return TwitchBrain(bot_username="orionxnbot", channel="killubysmalivt")


@pytest.mark.asyncio
async def test_brain_evaluates_and_returns_response(brain):
    mock_inference_res = {
        "choices": [
            {"message": {"role": "assistant", "content": "¡Buena jugada Killu! Casi te atrapa ese monstruo jaja"}}
        ]
    }

    with patch("inference.engine.chat_completion", new_callable=AsyncMock) as mock_complete:
        mock_complete.return_value = mock_inference_res

        response = await brain.evaluate(
            image_b64="fake_base64_image",
            stream_voice_text="Nooo me asusté, Orion viste eso?",
            recent_chat_messages=["viewer1: qué susto!", "viewer2: jajaja rip"],
            stream_metadata={"game_name": "Silent Hill 2"},
        )

        assert response == "¡Buena jugada Killu! Casi te atrapa ese monstruo jaja"
        mock_complete.assert_called_once()
        call_kwargs = mock_complete.call_args.kwargs
        assert call_kwargs.get("forced_provider") == "omniroute"


@pytest.mark.asyncio
async def test_brain_returns_none_on_silence(brain):
    mock_inference_res = {"choices": [{"message": {"role": "assistant", "content": "[SILENCE]"}}]}

    with patch("inference.engine.chat_completion", new_callable=AsyncMock) as mock_complete:
        mock_complete.return_value = mock_inference_res

        response = await brain.evaluate(
            image_b64=None,
            stream_voice_text="Voy a revisar el inventario a ver qué tengo...",
            recent_chat_messages=["viewer: f en el chat"],
            stream_metadata={"game_name": "Silent Hill 2"},
        )

        assert response is None


@pytest.mark.asyncio
async def test_brain_sanitizes_newlines_and_truncates(brain):
    long_multiline = "Hola Killu!\nEsta es la línea 2.\r\nY la línea 3." + (" a" * 300)
    mock_inference_res = {"choices": [{"message": {"role": "assistant", "content": long_multiline}}]}

    with patch("inference.engine.chat_completion", new_callable=AsyncMock) as mock_complete:
        mock_complete.return_value = mock_inference_res

        response = await brain.evaluate(stream_voice_text="Orion qué opinas?")
        assert response is not None
        assert "\n" not in response
        assert "\r" not in response
        assert len(response) <= 450


@pytest.mark.asyncio
async def test_brain_handles_inference_failure_gracefully(brain):
    with patch("inference.engine.chat_completion", side_effect=RuntimeError("OmniRoute 503")):
        response = await brain.evaluate(stream_voice_text="Orion hola")
        assert response is None


@pytest.mark.asyncio
async def test_brain_enforces_multilingual_language_directive(brain):
    mock_inference_res = {
        "choices": [{"message": {"role": "assistant", "content": "Hallo Swiss_Lisa! Schön dich im Stream zu sehen."}}]
    }

    with patch("inference.engine.chat_completion", new_callable=AsyncMock) as mock_complete:
        mock_complete.return_value = mock_inference_res

        response = await brain.evaluate(
            recent_chat_messages=["Swiss_Lisa: Hallo zusammen!"],
            target_user="Swiss_Lisa",
            target_language="alemán",
        )

        assert response == "Hallo Swiss_Lisa! Schön dich im Stream zu sehen."
        mock_complete.assert_called_once()
        messages = mock_complete.call_args.kwargs.get("messages", [])
        system_content = messages[0]["content"]

        assert "REGLA ESTRICTA DE IDIOMA MULTILINGÜE" in system_content
        assert "Swiss_Lisa" in system_content
        assert "ALEMÁN" in system_content
        assert "QUEDA TERMINANTEMENTE PROHIBIDO responderle en español" in system_content


@pytest.mark.asyncio
async def test_brain_integrates_mood_and_memory(brain):
    mock_inference_res = {
        "choices": [{"message": {"role": "assistant", "content": "Recuerdo esa partida épica Killu!"}}]
    }

    with (
        patch("inference.engine.chat_completion", new_callable=AsyncMock) as mock_complete,
        patch(
            "mood_engine.mood_engine.get_current_state",
            return_value={"current_mood": "SARCASTIC", "emoji": "🃏", "energy": 0.9, "sarcasm": 0.8},
        ),
        patch(
            "memory_engine.GraphAwareMemoryEngine.get_facts_for_subject",
            return_value=[{"predicate": "juego_favorito", "object_val": "Silent Hill"}],
        ),
        patch("memory_engine.GraphAwareMemoryEngine.save_fact") as mock_save_fact,
    ):
        mock_complete.return_value = mock_inference_res

        response = await brain.evaluate(
            stream_voice_text="Orion te acuerdas?",
            target_user="Killu",
            target_language="español",
        )

        assert response == "Recuerdo esa partida épica Killu!"
        messages = mock_complete.call_args.kwargs.get("messages", [])
        system_content = messages[0]["content"]

        assert "ESTADO EMOCIONAL" in system_content
        assert "SARCASTIC" in system_content
        assert "Silent Hill" in system_content
        mock_save_fact.assert_called_once()
