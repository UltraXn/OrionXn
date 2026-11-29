"""
Tests de wake_pc (nodes/wake.py): paquete mágico, configuración, permisos, Rigel ya
prendido, errores de Bellatrix y aviso cuando Rigel se conecta. Más el script de Termux.
"""

import asyncio
import importlib.util
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from nodes import wake
from nodes.presence import Presence


@pytest.fixture
def presence(tmp_path):
    return Presence(tmp_path / "nodes.db")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("ORION_NODE", "OCI")
    for var in ("WAKE_PC_MAC", "WAKE_PC_BROADCAST", "WAKE_PC_PORT"):
        monkeypatch.delenv(var, raising=False)


class FakeApi:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def dispatch_hardware_action(self, action, params=None, timeout=20.0, node_hint=""):
        self.calls.append((action, params, node_hint))
        return self.result


def run(coro):
    return asyncio.run(coro)


def test_magic_packet():
    pkt = wake.magic_packet("00-11-22-33-44-55")
    assert len(pkt) == 102
    assert pkt[:6] == b"\xff" * 6
    assert pkt[6:12] == bytes.fromhex("001122334455")
    assert pkt[6:] == bytes.fromhex("001122334455") * 16


@pytest.mark.parametrize("bad", ["", "20:05:3B", "zz:05:3B:00:04:9D", "00:11:22:33:44:55:00"])
def test_bad_mac(bad):
    with pytest.raises(ValueError):
        wake.normalize_mac(bad)


def test_target_config_defaults_and_env(monkeypatch):
    assert wake.target_config() == {"mac": "00:11:22:33:44:55", "broadcast": "192.0.2.255", "port": 9}
    monkeypatch.setenv("WAKE_PC_MAC", "aa-bb-cc-dd-ee-ff")
    monkeypatch.setenv("WAKE_PC_BROADCAST", "10.0.0.255")
    monkeypatch.setenv("WAKE_PC_PORT", "7")
    assert wake.target_config() == {"mac": "AA:BB:CC:DD:EE:FF", "broadcast": "10.0.0.255", "port": 7}


@pytest.mark.parametrize("level", [1, 2, 5])
def test_only_creator(level, presence):
    api = FakeApi({"status": "ok"})
    assert "Solo Nero" in run(wake.tool_wake_pc(level, api, presence))
    assert api.calls == []


def test_rigel_already_on(presence):
    presence.connected("AGY-IDE")
    api = FakeApi({"status": "ok"})
    assert "ya está conectado" in run(wake.tool_wake_pc(0, api, presence))
    assert api.calls == []


def test_sends_to_termux(presence):
    presence.record("AGY-IDE", "poll", now=time.time() - 3 * 3600)
    api = FakeApi({"status": "ok"})
    out = run(wake.tool_wake_pc(0, api, presence))
    assert "mandó la señal" in out
    action, params, hint = api.calls[0]
    assert action == "wake_on_lan" and hint == "termux"
    assert params == {"mac": "00:11:22:33:44:55", "broadcast": "192.0.2.255", "port": 9}


@pytest.mark.parametrize(
    "error,expected",
    [
        ("Nodo AGY-Termux no está conectado por WebSocket actualmente.", "no está conectada"),
        ("Tiempo de espera agotado (15.0s) esperando hardware en AGY-Termux.", "no respondió"),
        ("Acción desconocida: wake_on_lan", "no conoce"),
        ("Network is unreachable", "Network is unreachable"),
    ],
)
def test_errors(error, expected, presence):
    out = run(wake.tool_wake_pc(0, FakeApi({"status": "error", "error": error}), presence))
    assert expected in out


def test_watch_notifies_when_rigel_appears(presence):
    sent = time.time() - 1
    msgs = []

    async def notify(text):
        msgs.append(text)

    async def scenario():
        task = asyncio.create_task(wake.watch_rigel(sent, notify, presence, timeout_s=2, every_s=0.05))
        await asyncio.sleep(0.12)
        presence.connected("AGY-IDE")
        return await task

    assert run(scenario()) is True
    assert len(msgs) == 1 and "ya está prendido" in msgs[0]


def test_watch_gives_up(presence):
    msgs = []

    async def notify(text):
        msgs.append(text)

    assert run(wake.watch_rigel(time.time(), notify, presence, timeout_s=0.2, every_s=0.05)) is False
    assert len(msgs) == 1 and "no dio señal" in msgs[0]


