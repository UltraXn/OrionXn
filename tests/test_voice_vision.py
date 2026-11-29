import time
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest


@pytest.mark.asyncio
async def test_find_recent_voice_images_detects_candidate_attachments():
    from cogs.voice import GuildVoiceManager

    bot = MagicMock()
    mgr = GuildVoiceManager(guild_id=12345, bot=bot)

    # Mock member in voice channel
    voice_ch = MagicMock(spec=discord.VoiceChannel)
    voice_ch.name = "MESA 1"

    # Mock attachment
    att = MagicMock(spec=discord.Attachment)
    att.filename = "crown.png"
    att.content_type = "image/png"
    att.size = 1024 * 50
    att.read = AsyncMock(return_value=b"\x89PNG\r\n\x1a\nfakeimagebytes")

    # Mock recent message in voice channel
    msg = MagicMock(spec=discord.Message)
    msg.created_at = MagicMock()
    msg.created_at.timestamp.return_value = time.time() - 30  # 30s ago
    msg.attachments = [att]
    msg.author.display_name = "PaNana"
    msg.channel = voice_ch
    msg.clean_content = "opción 2"

    async def fake_history(limit=8):
        yield msg

    voice_ch.history = fake_history

    member = MagicMock(spec=discord.Member)
    member.display_name = "PaNana"
    member.voice = MagicMock()
    member.voice.channel = voice_ch

    image_urls, visual_context = await mgr.find_recent_voice_images(member, "mira la corona")

    assert len(image_urls) == 1
    assert image_urls[0].startswith("data:image/")
    assert "Visión Multimodal Activada" in visual_context
    assert "PaNana" in visual_context
    assert "MESA 1" in visual_context
    assert "crown.png" in visual_context
