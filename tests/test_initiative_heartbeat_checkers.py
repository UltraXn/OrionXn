"""Los verificadores por defecto del heartbeat deben usar las APIs reales (revisión del 2026-11-06).

Antes llamaban a `deadman_sentinel.get_hours_remaining()`, a la tabla `presence` y a `reminders.store.get_store()`,
que no existen; cada uno atrapaba la excepción y el heartbeat devolvía siempre HEARTBEAT_OK.
"""

from __future__ import annotations

import sys
import time
from types import SimpleNamespace

import pytest

from initiative import heartbeat


# --- Dead Man's Switch ----------------------------------------------------------------------------------
def _fake_deadman(monkeypatch, status):
    fake = SimpleNamespace(deadman_sentinel=SimpleNamespace(get_status=lambda: status))
    monkeypatch.setitem(sys.modules, "deadman_sentinel", fake)


def test_deadman_checker_reads_real_status(monkeypatch):
    _fake_deadman(monkeypatch, {"status": "critical", "days_remaining": 0.1, "hours_remaining": 2.4})
    data = heartbeat._default_deadman_checker()
    assert data["hours_left"] == pytest.approx(2.4)
    assert data["status"] == "critical"


def test_deadman_checker_vacation_is_not_an_alert(monkeypatch):
    _fake_deadman(monkeypatch, {"status": "vacation", "label": "pausa"})
    result = heartbeat.HeartbeatEngine(nodes_checker=list, sla_checker=list, curiosity_checker=lambda: 0).evaluate()
    assert result.status == "HEARTBEAT_OK"


def test_deadman_close_to_trigger_alerts_end_to_end(monkeypatch):
    _fake_deadman(monkeypatch, {"status": "critical", "days_remaining": 0.1})
    result = heartbeat.HeartbeatEngine(nodes_checker=list, sla_checker=list, curiosity_checker=lambda: 0).evaluate()
    assert result.status == "ALERT"


# --- Nodos ------------------------------------------------------------------------------------------------
def _fake_presence(monkeypatch, snapshot):
    import nodes.presence

    monkeypatch.setattr(nodes.presence, "get_presence", lambda: SimpleNamespace(snapshot=lambda: snapshot))


def test_nodes_checker_reports_offline_critical_node(monkeypatch):
    monkeypatch.setenv("HEARTBEAT_CRITICAL_NODES", "AGY-Termux")
    _fake_presence(monkeypatch, {"AGY-Termux": {"last_seen": time.time() - 7200}})
    assert heartbeat._default_nodes_checker() == ["Bellatrix (AGY-Termux)"]


def test_nodes_checker_ignores_connected_and_non_critical_nodes(monkeypatch):
    monkeypatch.setenv("HEARTBEAT_CRITICAL_NODES", "AGY-Termux")
    _fake_presence(
        monkeypatch,
        {
            "AGY-Termux": {"last_seen": time.time() - 7200, "ws": True},  # WebSocket abierto: está vivo
            "AGY-IDE": {"last_seen": time.time() - 7200},  # no es crítico
        },
    )
    assert heartbeat._default_nodes_checker() == []


def test_nodes_checker_without_configuration_never_alerts(monkeypatch):
    """Sin HEARTBEAT_CRITICAL_NODES no hay nodos críticos: el PC apagado de noche no genera spam."""
    monkeypatch.delenv("HEARTBEAT_CRITICAL_NODES", raising=False)
    _fake_presence(monkeypatch, {"AGY-IDE": {"last_seen": time.time() - 99999}})
    assert heartbeat._default_nodes_checker() == []


def test_nodes_checker_never_seen_critical_node_is_offline(monkeypatch):
    monkeypatch.setenv("HEARTBEAT_CRITICAL_NODES", "AGY-Kali")
    _fake_presence(monkeypatch, {})
    assert heartbeat._default_nodes_checker() == ["Betelgeuse (AGY-Kali)"]


# --- SLA ----------------------------------------------------------------------------------------------------
def test_sla_checker_reports_overdue_items(monkeypatch):
    import reminders.sla
    import reminders.tool

    items = [
        SimpleNamespace(level="vencido", project="Radar", phase="Fase 1"),
        SimpleNamespace(level="en plazo", project="Radar", phase="Fase 2"),
        SimpleNamespace(level="cerrado", project="Otro", phase="Fase 9"),
    ]
    monkeypatch.setattr(reminders.sla, "scan", lambda *a, **k: items)
    monkeypatch.setattr(reminders.tool, "get_store", lambda: SimpleNamespace(sla_states=dict))

    overdue = heartbeat._default_sla_checker()
    assert len(overdue) == 1 and "Fase 1" in overdue[0]
