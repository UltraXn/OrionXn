from pathlib import Path
from unittest.mock import patch

from deals.chair_sentinel import (
    build_chair_alert_view_and_embed,
    evaluate_chair_deals,
    is_valid_new_chair_variant,
    load_sentinel_state,
    save_sentinel_state,
)


def test_is_valid_new_chair_variant():
    # 1. Variante válida de silla completa nueva
    valid_variant = {
        "title": "Without Footrest / Gray",
        "price": "379.00",
        "available": True,
    }
    assert is_valid_new_chair_variant(valid_variant, "HBADA E3 Air Ergonomic Office Chair 2026 Edition") is True

    # 2. Variante B-Ware / Reacondicionada (debe ser rechazada)
    bware_variant = {
        "title": "B-Ware / Como nueva",
        "price": "299.00",
        "available": True,
    }
    assert is_valid_new_chair_variant(bware_variant, "HBADA E3 Air Ergonomic Office Chair 2026 Edition") is False

    refurb_variant = {
        "title": "Refurbished - Black",
        "price": "280.00",
        "available": True,
    }
    assert is_valid_new_chair_variant(refurb_variant, "HBADA E3 Air") is False

    # 3. Accesorios o repuestos (precio menor al piso de 180€)
    accessory_variant = {
        "title": "Replacement Wheels (Set of 5)",
        "price": "29.99",
        "available": True,
    }
    assert is_valid_new_chair_variant(accessory_variant, "HBADA E3 Air") is False

    # 4. Accesorio con precio elevado pero nombre explícito de repuesto
    expensive_part = {
        "title": "Footrest Only Replacement",
        "price": "199.00",
        "available": True,
    }
    assert is_valid_new_chair_variant(expensive_part, "HBADA E3 Air") is False


def test_save_and_load_sentinel_state(tmp_path: Path):
    state_file = tmp_path / "data" / "chair_sentinel_state.json"

    initial_state = {
        "hbada_e3_air": {
            "last_seen_price": 379.0,
            "last_alerted_price": 379.0,
            "in_stock": True,
            "last_alerted_at": 1731170000,
        }
    }

    # Guardar por primera vez
    save_sentinel_state(initial_state, state_file)
    assert state_file.exists()

    # Cargar y verificar
    loaded = load_sentinel_state(state_file)
    assert loaded["hbada_e3_air"]["last_seen_price"] == 379.0

    # Sobreescribir el archivo existente para validar que os.replace funciona en Windows
    updated_state = {
        "hbada_e3_air": {
            "last_seen_price": 349.0,
            "last_alerted_price": 349.0,
            "in_stock": True,
            "last_alerted_at": 1731173600,
        }
    }
    save_sentinel_state(updated_state, state_file)
    reloaded = load_sentinel_state(state_file)
    assert reloaded["hbada_e3_air"]["last_seen_price"] == 349.0


def test_evaluate_chair_deals_triggers_alert_on_price_drop(tmp_path: Path):
    state_file = tmp_path / "test_state.json"

    # Estado previo: alertado a 379.00 €
    prior_state = {
        "hbada_e3_air": {
            "last_seen_price": 379.0,
            "last_alerted_price": 379.0,
            "in_stock": True,
            "last_alerted_at": 1731170000,
        }
    }
    save_sentinel_state(prior_state, state_file)

    mock_product_data = {
        "product": {
            "title": "HBADA E3 Air Ergonomic Office Chair 2026 Edition",
            "variants": [
                {
                    "title": "Without Footrest",
                    "price": "349.00",  # Bajada de 30 € (>= 15 €)
                    "compare_at_price": "499.00",
                    "available": True,
                }
            ],
            "images": [{"src": "https://cdn.shopify.com/hbada_e3.jpg"}],
        }
    }

    with patch("deals.chair_sentinel.fetch_shopify_product_data", return_value=mock_product_data):
        alerts = evaluate_chair_deals(state_path=state_file, target_keys=["hbada_e3_air"])

    assert len(alerts) == 1
    alert = alerts[0]
    assert alert["key"] == "hbada_e3_air"
    assert alert["price"] == 349.0
    assert alert["savings_eur"] == 30.0

    # El estado persistido debe haberse actualizado con el nuevo precio alertado
    updated_state = load_sentinel_state(state_file)
    assert updated_state["hbada_e3_air"]["last_alerted_price"] == 349.0


def test_evaluate_chair_deals_suppresses_minor_fluctuation(tmp_path: Path):
    state_file = tmp_path / "test_state.json"

    prior_state = {
        "hbada_e3_air": {
            "last_seen_price": 379.0,
            "last_alerted_price": 379.0,
            "in_stock": True,
            "last_alerted_at": 1731170000,
        }
    }
    save_sentinel_state(prior_state, state_file)

    mock_product_data = {
        "product": {
            "title": "HBADA E3 Air Ergonomic Office Chair 2026 Edition",
            "variants": [
                {
                    "title": "Without Footrest",
                    "price": "374.00",  # Solo bajó 5 € (< 15 € de delta)
                    "compare_at_price": "499.00",
                    "available": True,
                }
            ],
        }
    }

    with patch("deals.chair_sentinel.fetch_shopify_product_data", return_value=mock_product_data):
        alerts = evaluate_chair_deals(state_path=state_file, target_keys=["hbada_e3_air"])

    assert len(alerts) == 0  # No debe spammear


def test_build_chair_alert_view_and_embed():
    import discord

    sample_alert = {
        "key": "hbada_e3_air",
        "title": "HBADA E3 Air Ergonomic Office Chair 2026 Edition",
        "variant_title": "Without Footrest - Gray",
        "price": 349.0,
        "compare_at_price": 499.0,
        "savings_eur": 30.0,
        "coupon_code": "THEOZSPACE (o PATIENCEPAYS para 5% extra)",
        "brand": "HBADA",
        "official_url": "https://hbada.eu/products/hbada-e3-air-ergonomic-office-chair",
        "amazon_url": "https://www.amazon.it/s?k=hbada+e3+air",
        "amazon_de_url": "https://www.amazon.de/s?k=hbada+e3+air",
        "galaxus_url": "https://www.galaxus.it/it/search?q=hbada+e3",
        "image_url": "https://cdn.shopify.com/hbada_e3.jpg",
    }

    embed, view = build_chair_alert_view_and_embed(sample_alert)

    # 1. Validar Embed
    assert isinstance(embed, discord.Embed)
    assert embed.color.value == 0x00D2FF  # Orion Cyan
    assert "HBADA E3 Air" in embed.title
    assert "349.00 €" in embed.description
    assert any("Cupón sugerido" in field.name for field in embed.fields)
    assert embed.image.url == "https://cdn.shopify.com/hbada_e3.jpg"

    # 2. Validar View y Botones Link
    assert isinstance(view, discord.ui.View)
    assert view.timeout is None  # Sin timeout para evitar fugas de memoria

    buttons = [item for item in view.children if isinstance(item, discord.ui.Button)]
    assert len(buttons) >= 3  # Oficial, Amazon IT/DE, Galaxus

    for btn in buttons:
        assert btn.style == discord.ButtonStyle.link
        assert btn.url.startswith("https://")
