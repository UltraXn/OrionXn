"""
Fase 2 de la integración Sirius ↔ Orion: registro único de herramientas.
Una sola definición por herramienta alimenta el MCP de Rigel y el bot (esquema, RBAC, timeout, scoring).
"""

import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

from navigator import sirius_registry
from navigator.sirius_registry import REGISTRY

ROOT = Path(__file__).resolve().parent.parent
RIGEL_SCHEMAS = json.loads((ROOT / "tests" / "fixtures" / "sirius_mcp_rigel.json").read_text(encoding="utf-8"))

sirius_registry.load()


def test_mcp_keeps_rigels_seven_tools_and_only_adds_autopilot():
    names = {c.name for c in sirius_registry.mcp_capabilities()}
    assert names - set(RIGEL_SCHEMAS) == {"sirius_navigate", "sirius_snapshot", "sirius_act", "sirius_run_goal"}
    assert set(RIGEL_SCHEMAS) <= names


def test_bot_sees_only_safe_tools():
    assert {c.name for c in sirius_registry.bot_capabilities()} == {
        "sirius_check_stock",
        "sirius_extract_page",
        "sirius_hunt",
        "sirius_audit",
    }
    for name in ("sirius_evaluate_js", "sirius_screenshot", "sirius_download_file", "sirius_extract_design_spec"):
        assert not REGISTRY[name].bot


def test_mcp_schemas_match_what_rigel_has():
    """El esquema que publica el servidor MCP es el mismo que Rigel tiene guardado."""
    pytest.importorskip("mcp.server.mcpserver")
    code = (
        "import asyncio, json, sys; sys.path.insert(0, %r)\n"
        "import navigator.sirius_mcp as m\n"
        "tools = asyncio.run(m.mcp.list_tools())\n"
        "print(json.dumps({t.name: {'description': t.description, 'parameters': t.input_schema} for t in tools}))\n"
    ) % str(ROOT)
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT))
    assert res.returncode == 0, res.stderr
    published = json.loads(res.stdout.strip().splitlines()[-1])
    assert set(RIGEL_SCHEMAS) <= set(published)
    for name, expected in RIGEL_SCHEMAS.items():
        assert published[name]["parameters"] == expected["parameters"], name
        # Python < 3.13 conserva la sangría del docstring; el texto es el mismo.
        assert inspect.cleandoc(published[name]["description"]) == inspect.cleandoc(expected["description"]), name


def test_bot_schema_from_signature():
    schema = REGISTRY["sirius_hunt"].bot_schema()["function"]
    params = schema["parameters"]
    assert schema["name"] == "sirius_hunt"
    assert params["required"] == ["query"]
    assert {k: v["type"] for k, v in params["properties"].items()} == {
        "query": "string",
        "sources": "integer",
        "items": "integer",
        "verify_cart": "boolean",
    }
    stock = REGISTRY["sirius_check_stock"].bot_schema()["function"]["parameters"]
    assert stock["required"] == ["url"] and stock["properties"]["keywords"]["type"] == "string"


def test_coerce_args_casts_and_drops_unknown():
    cap = REGISTRY["sirius_hunt"]
    assert cap.coerce_args({"query": "rtx", "sources": "2", "verify_cart": "true", "extra": 1, "items": None}) == {
        "query": "rtx",
        "sources": 2,
        "verify_cart": True,
    }


def test_rbac_levels():
    assert sirius_registry.names_for_level(2) == []
    assert set(sirius_registry.names_for_level(1)) == {c.name for c in sirius_registry.bot_capabilities()}
    assert not sirius_registry.is_allowed("sirius_evaluate_js", 1)
    assert sirius_registry.is_allowed("web_search", 2)  # las que no son de Sirius no se tocan


def test_timeouts_and_intent():
    timeouts = sirius_registry.bot_timeouts()
    assert timeouts["sirius_hunt"] == 90.0
    assert sirius_registry.intent_score("sirius_check_stock", lambda triggers: "stock" in triggers) == 90
    assert sirius_registry.intent_score("web_search", lambda triggers: True) == 0


async def test_bot_handler_denies_level_2():
    handler = sirius_registry.bot_dispatch()["sirius_check_stock"]
    out = await handler({"url": "https://example.com"}, 2, 0, 0)
    assert out.startswith("⛔ Permiso denegado")


async def test_bot_handler_blocks_loopback_before_opening_a_tab(monkeypatch):
    class NoTab:
        profile = "public"

        def tab(self):
            raise AssertionError("no debe abrir pestaña para una URL bloqueada")

    monkeypatch.setattr(sirius_registry, "_RUNTIME", NoTab())
    handler = sirius_registry.bot_dispatch()["sirius_audit"]
    out = await handler({"url": "http://127.0.0.1:8080/admin"}, 1, 0, 0)
    assert out.startswith("⛔ RECHAZADO POR GUARDRAILS ANTI-SSRF")


async def test_bot_handler_turns_errors_into_text(monkeypatch):
    class BrokenTab:
        profile = "public"

        def tab(self):
            raise RuntimeError("chrome no arrancó")

    monkeypatch.setattr(sirius_registry, "_RUNTIME", BrokenTab())
    monkeypatch.setattr(
        "navigator.guard.socket.getaddrinfo", lambda host, port: [(None, None, None, "", ("93.184.215.14", 0))]
    )
    out = await sirius_registry.bot_dispatch()["sirius_check_stock"]({"url": "https://example.com"}, 1, 0, 0)
    assert out.startswith("❌ Error ejecutando sirius_check_stock") and "chrome no arrancó" in out


def test_registry_imports_without_mcp_package():
    code = (
        "import sys; sys.modules['mcp'] = None; sys.path.insert(0, %r)\n"
        "from navigator import sirius_registry as r\n"
        "assert len(r.bot_tool_definitions()) == 4\n"
    ) % str(ROOT)
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT))
    assert res.returncode == 0, res.stderr
