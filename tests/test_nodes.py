"""
Tests de la constelación (nodes/): resolución de nombres estelares y alias, registro de
presencia en SQLite, estados por antigüedad, herramienta node_status y bloque de prompt.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from nodes import catalog, tool
from nodes.presence import Presence


@pytest.fixture
def presence(tmp_path):
    return Presence(tmp_path / "nodes.db")


@pytest.fixture(autouse=True)
def _here_is_oci(monkeypatch):
    monkeypatch.setenv("ORION_NODE", "OCI")


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Rigel", "AGY-IDE"),
        ("orion rigel", "AGY-IDE"),
        ("agy-ide", "AGY-IDE"),
        ("AGY_IDE", "AGY-IDE"),
        ("bellatrix", "AGY-Termux"),
        ("Termux", "AGY-Termux"),
        ("Betelgeuse", "AGY-Kali"),
        ("alnilam", "OCI"),
        ("AGY-Server", "OCI"),
        ("doggo", "sirius-dogo"),
        ("Sirius Canis", "sirius-canis"),
        ("Mintaka", "Compactor/Context"),
        ("Sirius", "Navigator/Deals"),
    ],
)
def test_resolve(name, expected):
    assert catalog.resolve(name).node_id == expected


def test_resolve_unknown():
    assert catalog.resolve("Vega") is None
    assert catalog.resolve("") is None


def test_aliases_are_unique():
    seen = {}
    for node in catalog.CATALOG:
        for key in (node.node_id, node.star, *node.aliases):
            k = catalog._norm(key)
            assert seen.setdefault(k, node.node_id) == node.node_id, f"alias repetido: {key}"


def test_canis_is_part_of_dogo_and_dogo_of_sirius():
    canis = catalog.resolve("canis")
    dogo = catalog.by_id(canis.parent)
    assert dogo.star == "Sirius Dogo"
    assert catalog.by_id(dogo.parent).star == "Sirius"


def test_canonical_target():
    assert catalog.canonical_target("Rigel") == "AGY-IDE"
    assert catalog.canonical_target("todos") == "all"
    assert catalog.canonical_target("AGY-Kali") == "AGY-Kali"
    # Servicios no son destinos de despacho: pasan tal cual
    assert catalog.canonical_target("sirius") == "sirius"
    assert catalog.canonical_target("raro") == "raro"


def test_record_ignores_services_and_unknown(presence):
    assert presence.record("sirius", "poll") is None
    assert presence.record("DESKTOP-123", "poll") is None
    assert presence.snapshot() == {}


def test_status_by_age(presence):
    now = 1_000_000.0
    presence.record("rigel", "poll", now=now - 30)
    presence.record("bellatrix", "heartbeat", now=now - 20 * 60)
    presence.record("kali", "reply", now=now - 5 * 3600)
    assert presence.status("AGY-IDE", now=now)["icon"] == "🟢"
    assert presence.status("AGY-Termux", now=now)["icon"] == "🟡"
    st = presence.status("AGY-Kali", now=now)
    assert st["icon"] == "🔴" and "5 h" in st["text"] and "reply" in st["text"]
    assert presence.status("OCI", now=now)["icon"] == "⚪"


def test_websocket_counts(presence):
    presence.connected("AGY-IDE")
    presence.connected("rigel")
    presence.disconnected("AGY-IDE")
    assert presence.status("AGY-IDE")["text"].startswith("conectado")
    presence.disconnected("rigel")
    assert not presence.status("AGY-IDE")["text"].startswith("conectado")


def test_persists_between_instances(tmp_path):
    p1 = Presence(tmp_path / "nodes.db")
    p1.record("rigel", "sync", "v42", now=123.0)
    p2 = Presence(tmp_path / "nodes.db")
    row = p2.snapshot()["AGY-IDE"]
    assert row["last_seen"] == 123.0 and row["via"] == "sync" and row["detail"] == "v42"


def test_writes_are_throttled(presence, monkeypatch):
    writes = []
    orig = presence._persist
    monkeypatch.setattr(presence, "_persist", lambda nid, row: (writes.append(nid), orig(nid, row)))
    presence.record("rigel", "heartbeat", now=100.0)
    presence.record("rigel", "heartbeat", now=110.0)
    presence.record("rigel", "heartbeat", now=140.0)
    presence.record("rigel", "poll", now=141.0)
    assert writes == ["AGY-IDE", "AGY-IDE", "AGY-IDE"]


def test_node_status_overview(presence):
    presence.record("rigel", "poll")
    out = tool.tool_node_status(presence=presence)
    for star in ("Rigel", "Bellatrix", "Betelgeuse", "Alnilam", "Sirius", "Sirius Dogo", "Sirius Canis", "Mintaka"):
        assert star in out
    assert "aquí corre este proceso" in out  # Alnilam, porque ORION_NODE=OCI


def test_node_status_detail_and_unknown(presence):
    out = tool.tool_node_status("canis", presence=presence)
    assert "Sirius Canis" in out and "Parte de:** Sirius Dogo" in out
    assert "No conozco" in tool.tool_node_status("Vega", presence=presence)


def test_node_status_permissions(presence):
    assert tool.tool_node_status(permission_level=2, presence=presence).startswith("❌")
    assert tool.prompt_block(permission_level=2, presence=presence) == ""


def test_prompt_block(presence):
    block = tool.prompt_block(0, presence=presence)
    assert "Rigel = `AGY-IDE`" in block
    assert "Dogo (incluye Canis)" in block
    assert block.count("\n") < 15


def test_self_node(monkeypatch):
    monkeypatch.setenv("ORION_NODE", "rigel")
    assert tool.self_node_id() == "AGY-IDE"
