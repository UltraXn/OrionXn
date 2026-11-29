from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from orion_bot import _process_single_attachment


@pytest.mark.asyncio
async def test_attachment_image_detected_by_extension_even_if_mime_is_octet_stream():
    att = MagicMock(spec=discord.Attachment)
    att.filename = "screenshot_mobile.jpg"
    att.content_type = "application/octet-stream"
    att.url = "https://cdn.discordapp.com/attachments/123/screenshot_mobile.jpg"
    # 1x1 GIF bytes
    att.read = AsyncMock(
        return_value=b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
    )

    data_url, note = await _process_single_attachment(att, 12345)
    assert data_url is not None, "Debe detectar que es una imagen por su extensión .jpg aunque el mime sea octet-stream"
    assert "data:image/" in data_url


@pytest.mark.asyncio
async def test_attachment_text_file_content_is_extracted():
    att = MagicMock(spec=discord.Attachment)
    att.filename = "error_log.txt"
    att.content_type = "text/plain"
    att.url = "https://cdn.discordapp.com/attachments/123/error_log.txt"
    att.read = AsyncMock(return_value=b"Traceback: ValueError at line 42")

    data_url, note = await _process_single_attachment(att, 12345)
    assert data_url is None
    assert note is not None
    assert "error_log.txt" in note
    assert "ValueError at line 42" in note


@pytest.mark.asyncio
async def test_attachment_binary_file_metadata_is_noted():
    att = MagicMock(spec=discord.Attachment)
    att.filename = "manual.pdf"
    att.content_type = "application/pdf"
    att.url = "https://cdn.discordapp.com/attachments/123/manual.pdf"
    att.read = AsyncMock(return_value=b"%PDF-1.5 fake content")

    data_url, note = await _process_single_attachment(att, 12345)
    assert data_url is None
    assert note is not None
    assert "manual.pdf" in note
    assert "application/pdf" in note
