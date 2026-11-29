import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from deals.solotodo import CATEGORY_MAP, is_verified_product_id, register_verified_product, sanitize_solotodo_urls
from deals.specs import parse_query_specs


def test_solotodo_audio_categories():
    assert "audifonos" in CATEGORY_MAP
    assert CATEGORY_MAP["audifonos"] == 50
    assert CATEGORY_MAP["headset"] == 50
    assert CATEGORY_MAP["auriculares"] == 50
    assert CATEGORY_MAP["headphones"] == 50


def test_specs_audio_detection():
    spec1 = parse_query_specs("audifonos cerrados para gaming")
    assert spec1["category"] == "audifonos"

    spec2 = parse_query_specs("Audio-Technica ATH-M50x")
    assert spec2["category"] == "audifonos"

    spec3 = parse_query_specs("HyperX Cloud Alpha Wireless")
    assert spec3["category"] == "audifonos"


def test_sanitize_solotodo_urls_hallucinated():
    # 1. Markdown link with fake ID (the microwave bug)
    text = "Te recomiendo los [Audio-Technica ATH-M50x](https://www.solotodo.cl/products/12318-audio-technica-professional-monitor-headphones-ath-m50x) por su sonido."
    sanitized = sanitize_solotodo_urls(text)
    assert "12318" not in sanitized
    assert "solotodo.cl/search?search=" in sanitized
    assert "Audio-Technica+ATH-M50x" in sanitized
    print("Sanitized Markdown:", sanitized)

    # 2. Raw link with fake ID (the ThinkPad bug)
    raw_text = (
        "Mira este modelo: https://www.solotodo.cl/products/38891-hyperx-cloud-alpha-hx-hsca-rdam está en oferta."
    )
    sanitized_raw = sanitize_solotodo_urls(raw_text)
    assert "38891" not in sanitized_raw
    assert "solotodo.cl/search?search=" in sanitized_raw
    assert "hyperx+cloud+alpha" in sanitized_raw.lower()
    print("Sanitized Raw:", sanitized_raw)


def test_sanitize_solotodo_urls_verified_preserved():
    # Register real product
    register_verified_product(52336, "audio-technica-professional-monitor-headphones-ath-m50x")
    assert is_verified_product_id(52336, "audio-technica-professional-monitor-headphones-ath-m50x")

    text = "El precio real es [ATH-M50x](https://www.solotodo.cl/products/52336-audio-technica-professional-monitor-headphones-ath-m50x) por $199.990 CLP."
    sanitized = sanitize_solotodo_urls(text)
    assert "https://www.solotodo.cl/products/52336-audio-technica-professional-monitor-headphones-ath-m50x" in sanitized
    print("Verified preserved:", sanitized)


def test_orion_bot_sanitize_outgoing():
    import json
    import sys
    from unittest.mock import MagicMock

    if "orjson" not in sys.modules:
        sys.modules["orjson"] = json
    if "structlog" not in sys.modules:
        sys.modules["structlog"] = MagicMock()
    if "discord" not in sys.modules:
        mock_discord = MagicMock()
        mock_discord.Message = MagicMock
        mock_discord.DMChannel = type("DMChannel", (), {})
        sys.modules["discord"] = mock_discord
        sys.modules["discord.ext"] = MagicMock()
        sys.modules["discord.ext.commands"] = MagicMock()
        sys.modules["discord.ext.tasks"] = MagicMock()

    from orion_bot import _sanitize_outgoing_message_text

    text = "Te recomiendo los [Audio-Technica ATH-M50x](https://www.solotodo.cl/products/12318-audio-technica-professional-monitor-headphones-ath-m50x) por su sonido."

    # Creator private DM (where the bug occurred)
    sanitized_creator, chunks_creator = _sanitize_outgoing_message_text(
        text, destination=None, is_creator_private_dm=True
    )
    assert "12318" not in sanitized_creator
    assert "solotodo.cl/search?search=" in sanitized_creator

    # Regular public channel
    sanitized_public, chunks_public = _sanitize_outgoing_message_text(
        text, destination=None, is_creator_private_dm=False
    )
    assert "12318" not in sanitized_public
    assert "solotodo.cl/search?search=" in sanitized_public


if __name__ == "__main__":
    test_orion_bot_sanitize_outgoing()
    test_solotodo_audio_categories()
    test_specs_audio_detection()
    test_sanitize_solotodo_urls_hallucinated()
    test_sanitize_solotodo_urls_verified_preserved()
    print("All SoloTodo tests passed!")
