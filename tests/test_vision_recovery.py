from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from inference import engine
from orion_bot import _process_message_media


def test_vision_timeout_is_longer_than_text_timeout():
    text_timeout = engine._get_cloud_timeout_seconds(has_vision=False)
    vision_timeout = engine._get_cloud_timeout_seconds(has_vision=True)
    tiered_text = engine._get_cloud_timeout_seconds(has_vision=False, model="antigravity/gemini-3.8-flash-tiered")
    tiered_vision = engine._get_cloud_timeout_seconds(has_vision=True, model="antigravity/gemini-3.8-flash-tiered")

    assert text_timeout <= 35.0, "El timeout base cloud para texto debe mantenerse acotado (<=35s)"
    assert vision_timeout >= 30.0, "El timeout para visión debe ser suficiente (>=30s)"
    assert vision_timeout >= text_timeout
    assert tiered_vision > tiered_text


@pytest.mark.asyncio
async def test_process_message_media_recovers_recent_channel_image():
    # Simular mensaje actual del usuario sin adjunto pero mencionando la captura
    msg = MagicMock(spec=discord.Message)
    msg.id = 999
    msg.attachments = []
    msg.reference = None
    msg.channel = MagicMock(spec=discord.TextChannel)
    msg.channel.id = 12345

    # Simular mensaje anterior con una imagen
    prev_att = MagicMock(spec=discord.Attachment)
    prev_att.filename = "captura.png"
    prev_att.content_type = "image/png"
    prev_att.url = "https://cdn.discordapp.com/attachments/123/captura.png"
    prev_att.read = AsyncMock(
        return_value=b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    prev_msg = MagicMock(spec=discord.Message)
    prev_msg.id = 998
    prev_msg.author = MagicMock()
    prev_msg.author.display_name = "Churly"
    prev_msg.attachments = [prev_att]

    async def fake_history(limit=6):
        yield prev_msg

    msg.channel.history = fake_history

    content, img_urls = await _process_message_media(
        message=msg,
        clean_content="Orion te he pasado una captura no la ves?",
        existing_image_urls=[],
    )

    assert len(img_urls) == 1, "Debe recuperar la imagen reciente del canal ante preguntas sobre la captura"
    assert "data:image/jpeg;base64," in img_urls[0] or "data:image/png;base64," in img_urls[0]
