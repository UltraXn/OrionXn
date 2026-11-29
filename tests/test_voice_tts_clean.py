"""clean_text_for_tts no debe dejar que el TTS lea emojis custom, menciones ni shortcodes."""

import pytest

from cogs.voice import clean_text_for_tts


@pytest.mark.parametrize(
    "texto,esperado",
    [
        ("hola <:pepe:123456789012345678> fin", "hola fin"),
        ("baila <a:baila:12345678901234567> ya", "baila ya"),
        ("oye <@123456789> y <@!987654321> mira", "oye y mira"),
        ("en <#123456789012345678> o <@&123456789012345678>", "en o"),
        ("jaja :kekw: buena", "jaja buena"),
        ("son las 10:30:45 en punto", "son las 10:30:45 en punto"),  # horas no son shortcodes
        ("**negrita** y `codigo`", "negrita y"),
    ],
)
def test_clean_text_for_tts(texto, esperado):
    assert clean_text_for_tts(texto) == esperado
