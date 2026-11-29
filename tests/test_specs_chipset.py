"""Filtro de chipset en placas madre: solo aplica si el usuario lo pidió explícitamente."""

import pytest

from deals.specs import parse_query_specs, validate_product_against_specs


@pytest.fixture
def spec_b650():
    return parse_query_specs("placa madre B650 asus")


def test_chipset_explicito_descarta_otro_chipset(spec_b650):
    ok, motivo = validate_product_against_specs("ASUS TUF Gaming X670E-Plus WiFi AM5", 180.0, spec_b650)
    assert not ok
    assert "X670E" in motivo.upper()


@pytest.mark.parametrize(
    "titulo",
    [
        "ASUS TUF Gaming B650-Plus WiFi AM5 ATX",
        "ASUS ROG Strix B650M-A WiFi AM5 mATX",  # sufijo de formato (M) sigue siendo B650
        "ASUS Prime motherboard AM5 DDR5",  # sin chipset en el título: no se descarta
    ],
)
def test_chipset_explicito_acepta_mismo_chipset_o_titulo_sin_chipset(spec_b650, titulo):
    ok, motivo = validate_product_against_specs(titulo, 180.0, spec_b650)
    assert ok, motivo


def test_chipset_inferido_no_filtra():
    spec = parse_query_specs("placa madre am5")
    assert spec["target_chipset"] == "B650"  # se infiere para armar la búsqueda...
    ok, motivo = validate_product_against_specs("MSI MAG X670E Tomahawk WiFi AM5", 250.0, spec)
    assert ok, motivo  # ...pero no debe descartar otros chipsets AM5


def test_chipset_e_no_confunde_con_base():
    spec = parse_query_specs("motherboard x670e msi")
    ok, _ = validate_product_against_specs("MSI PRO X670-P WiFi AM5", 200.0, spec)
    assert not ok  # se pidió X670E, el título es X670 (sin E)
