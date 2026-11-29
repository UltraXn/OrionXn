"""Tests para el motor de Heartbeat determinista (HEARTBEAT.md) en el cron de iniciativa."""

from unittest.mock import MagicMock

import pytest

from initiative.heartbeat import HeartbeatEngine, HeartbeatResult


@pytest.fixture
def mock_dependencies():
    deadman_mock = MagicMock()
    deadman_mock.get_status.return_value = {"status": "ok", "hours_left": 48.0}

    nodes_mock = MagicMock()
    nodes_mock.get_offline_critical_nodes.return_value = []

    reminders_mock = MagicMock()
    reminders_mock.get_overdue_slas.return_value = []

    curiosity_mock = MagicMock()
    curiosity_mock.count_pending.return_value = 0

    return {
        "deadman": deadman_mock,
        "nodes": nodes_mock,
        "reminders": reminders_mock,
        "curiosity": curiosity_mock,
    }


def test_heartbeat_normal_silent_ok(mock_dependencies):
    engine = HeartbeatEngine(
        deadman_checker=mock_dependencies["deadman"].get_status,
        nodes_checker=mock_dependencies["nodes"].get_offline_critical_nodes,
        sla_checker=mock_dependencies["reminders"].get_overdue_slas,
        curiosity_checker=mock_dependencies["curiosity"].count_pending,
        salience_threshold=70,
    )

    result = engine.evaluate()
    assert isinstance(result, HeartbeatResult)
    assert result.status == "HEARTBEAT_OK"
    assert result.salience < 70
    assert result.should_notify_discord is False
    assert result.alert_message == ""


def test_heartbeat_critical_deadman_triggers_alert(mock_dependencies):
    # Deadman a menos de 5 horas
    mock_dependencies["deadman"].get_status.return_value = {"status": "warning", "hours_left": 4.5}

    engine = HeartbeatEngine(
        deadman_checker=mock_dependencies["deadman"].get_status,
        nodes_checker=mock_dependencies["nodes"].get_offline_critical_nodes,
        sla_checker=mock_dependencies["reminders"].get_overdue_slas,
        curiosity_checker=mock_dependencies["curiosity"].count_pending,
        salience_threshold=70,
    )

    result = engine.evaluate()
    assert result.status == "ALERT"
    assert result.salience >= 70
    assert result.should_notify_discord is True
    assert "Dead Man" in result.alert_message


def test_heartbeat_offline_node_and_sla_breach_triggers_alert(mock_dependencies):
    mock_dependencies["nodes"].get_offline_critical_nodes.return_value = ["bellatrix (Termux)"]
    mock_dependencies["reminders"].get_overdue_slas.return_value = ["SLA-101: Deploy OCI"]

    engine = HeartbeatEngine(
        deadman_checker=mock_dependencies["deadman"].get_status,
        nodes_checker=mock_dependencies["nodes"].get_offline_critical_nodes,
        sla_checker=mock_dependencies["reminders"].get_overdue_slas,
        curiosity_checker=mock_dependencies["curiosity"].count_pending,
        salience_threshold=70,
    )

    result = engine.evaluate()
    assert result.status == "ALERT"
    # 40 (nodo) + 50 (SLA) = 90 >= 70
    assert result.salience >= 70
    assert result.should_notify_discord is True
    assert "bellatrix" in result.alert_message
    assert "SLA-101" in result.alert_message


def test_heartbeat_signals_curiosity_idle_worker(mock_dependencies):
    mock_dependencies["curiosity"].count_pending.return_value = 3

    engine = HeartbeatEngine(
        deadman_checker=mock_dependencies["deadman"].get_status,
        nodes_checker=mock_dependencies["nodes"].get_offline_critical_nodes,
        sla_checker=mock_dependencies["reminders"].get_overdue_slas,
        curiosity_checker=mock_dependencies["curiosity"].count_pending,
        salience_threshold=70,
    )

    result = engine.evaluate()
    # Con solo curiosidad (10 puntos), no debe alertar en Discord
    assert result.status == "HEARTBEAT_OK"
    assert result.should_notify_discord is False
    assert result.should_investigate_curiosity is True
    assert result.pending_curiosities == 3
