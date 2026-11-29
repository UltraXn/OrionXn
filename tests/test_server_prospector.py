"""
Unit & Integration Tests for Server Prospector & Auction Tool
=============================================================
Valida la recuperacion dinamica de la herramienta, evaluacion de scoring,
verificacion de enlaces y renderizado anti-alucinacion.
"""

import sys
from pathlib import Path

# Forzar codificación UTF-8 en terminal de Windows
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio

import pytest

from deals.server_prospector import LiveServerDeal, get_combined_server_deals
from tools import retrieve_relevant_tools, tool_server_auction_search


def test_retrieve_relevant_tools_server_auction():
    """Valida que consultas sobre servidores en subasta o Hetzner activen server_auction_search."""
    queries = [
        "revisa un servidor dedicado i7 en subasta hetzner",
        "necesito un servidor en subasta a precio haitiano",
        "busca servidores dedicados bare metal baratos",
        "subastas de servidores hetzner serverbörse",
    ]
    for q in queries:
        tools = retrieve_relevant_tools(query=q, perm_level=0)
        assert tools is not None, f"Fallo al recuperar herramientas para '{q}'"
        tool_names = [t.get("function", {}).get("name") for t in tools]
        assert "server_auction_search" in tool_names, (
            f"server_auction_search no fue seleccionada para la consulta '{q}'. Herramientas obtenidas: {tool_names}"
        )


@pytest.mark.timeout(30)
def test_get_combined_server_deals_canonical():
    """Valida que get_combined_server_deals devuelva servidores evaluados con DecisionEngine."""
    deals = asyncio.run(get_combined_server_deals(query="i7", max_price_usd=75.0))
    assert isinstance(deals, list)
    assert len(deals) > 0, "Debe retornar al menos los candidatos canonicos o de subasta"

    top_deal = deals[0]
    assert isinstance(top_deal, LiveServerDeal)
    assert top_deal.price_usd > 0
    assert top_deal.price_clp > 0
    assert 0.0 <= top_deal.decision_score <= 10.0
    assert top_deal.verified_url.startswith("http")


@pytest.mark.timeout(30)
def test_tool_server_auction_search_output():
    """Valida que tool_server_auction_search genere el formato correcto con reglas anti-alucinacion."""
    output = asyncio.run(tool_server_auction_search(query="i7", max_price=75.0, region="ALL"))
    assert "🛰️ **Rastreo en Vivo de Servidores Dedicados & Subasta:**" in output
    assert "Decision Score:" in output
    assert "CLP" in output
    assert "Enlace Verificado (HTTP 200):" in output
    assert "REGLA ESTRICTA ANTI-ALUCINACIÓN" in output


@pytest.mark.timeout(30)
def test_default_source_does_not_include_serverhunter():
    """Valida que la consulta por defecto (source='auto') NO incluya ServerHunter y se enfoque en subastas/liquidaciones."""
    deals = asyncio.run(get_combined_server_deals(query="i7", max_price_usd=75.0, source="auto"))
    assert isinstance(deals, list)
    for d in deals:
        assert "ServerHunter" not in d.provider, (
            f"ServerHunter no debe incluirse como fuente predeterminada ('auto'): {d.provider}"
        )


def test_retrieve_relevant_tools_serverhunter_query():
    """Valida que consultas específicas sobre ServerHunter activen server_auction_search."""
    queries = [
        "busca qué hay en serverhunter de servidores i7",
        "revisa el directorio de serverhunter.com",
    ]
    for q in queries:
        tools = retrieve_relevant_tools(query=q, perm_level=0)
        assert tools is not None
        tool_names = [t.get("function", {}).get("name") for t in tools]
        assert "server_auction_search" in tool_names, (
            f"server_auction_search debe activarse para consulta '{q}'. Herramientas: {tool_names}"
        )


if __name__ == "__main__":
    print("Testing retrieve_relevant_tools...")
    test_retrieve_relevant_tools_server_auction()
    print("Testing retrieve_relevant_tools_serverhunter_query...")
    test_retrieve_relevant_tools_serverhunter_query()
    print("Testing get_combined_server_deals_canonical...")
    test_get_combined_server_deals_canonical()
    print("Testing default_source_does_not_include_serverhunter...")
    test_default_source_does_not_include_serverhunter()
    print("Testing tool_server_auction_search_output...")
    test_tool_server_auction_search_output()
    print("ALL TESTS PASSED SUCCESSFULLY!")
