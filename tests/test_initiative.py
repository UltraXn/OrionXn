"""
Tests del motor de iniciativa (initiative/): horario de sueño, briefing una vez al día,
cierre de la noche, una pregunta a la vez con enfriamiento, espacio mínimo entre mensajes,
curiosidad sobre los temas que sigue Nero y herramientas briefing / follow_topic.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio
from datetime import datetime

import pytest

from initiative import signals, tool
from initiative.engine import Initiative, Settings, is_quiet
from initiative.signals import Signal
from initiative.store import InitiativeStore
from reminders.timeparse import local_tz

TZ = local_tz()


@pytest.fixture(autouse=True)
def _heartbeat_quieto(monkeypatch, tmp_path):
    """El heartbeat y los colectores de señales leen Vault/estado real: se aíslan en tmp_path."""
    import config
    from initiative import heartbeat
    from reminders import sla

    fake_vault = tmp_path / "Vault"
    fake_vault.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(config, "VAULT_DIR", fake_vault)
    monkeypatch.setattr(sla, "vault_dir", lambda: fake_vault)
    monkeypatch.setattr(signals, "vault_signals", lambda _now: [])
    monkeypatch.setattr(heartbeat, "_default_deadman_checker", lambda: {"status": "healthy", "hours_left": 48.0})
    monkeypatch.setattr(heartbeat, "_default_nodes_checker", list)
    monkeypatch.setattr(heartbeat, "_default_sla_checker", list)
    monkeypatch.setattr(heartbeat, "_default_curiosity_checker", lambda: 0)


def run(coro):
    return asyncio.run(coro)


def at(day, hour, minute=0):
    return datetime(2026, 10, day, hour, minute, tzinfo=TZ)


@pytest.fixture
def store(tmp_path):
    return InitiativeStore(tmp_path / "initiative.db")


SIGS = [
    Signal("reminder", "rem:1", 40, "⏰ llamar al banco · hoy a las 10:00", section="Hoy"),
    Signal("sla", "sla:abc", 60, "🔴 **X** · Fase 1", "El SLA X está vencido. ¿Lo cierro?", section="SLA"),
    Signal("node", "node-silent:AGY-IDE", 45, "", "Rigel no da señales. ¿Reviso?"),
    Signal("node", "node:AGY-IDE", 5, "🔴 **Rigel**: sin señal", section="Constelación"),
]


@pytest.fixture
def fixed_signals(monkeypatch):
    monkeypatch.setattr(signals, "gather", lambda now, cid, st: list(SIGS))


class Bot:
    def __init__(self):
        self.sent = []

    async def send(self, text):
        self.sent.append(text)
        return True


def make(store, research=None, **kw):
    bot = Bot()
    s = Settings(quiet=(23, 8), morning_hour=9, evening_hour=21, min_gap_min=45, curiosity_every_h=20)
    for k, v in kw.items():
        setattr(s, k, v)
    return bot, Initiative(bot.send, research=research, store=store, creator_id=1, settings=s)


def test_is_quiet():
    assert is_quiet(23, (23, 8)) and is_quiet(3, (23, 8)) and not is_quiet(8, (23, 8))
    assert is_quiet(14, (13, 15)) and not is_quiet(15, (13, 15))
    assert not is_quiet(5, (0, 0))


def test_quiet_hours_do_nothing(store, fixed_signals):
    bot, ini = make(store)
    assert run(ini.tick(at(23, 2))) == "quiet"
    assert bot.sent == []


def test_morning_briefing_once(store, fixed_signals):
    bot, ini = make(store)
    assert run(ini.tick(at(23, 9, 5))) == "briefing"
    text = bot.sent[0]
    assert "Buenos días" in text and "llamar al banco" in text and "Rigel" in text and "2 cosa(s)" in text
    # Justo después: espacio mínimo
    assert run(ini.tick(at(23, 9, 15))) == "gap"
    # Al día siguiente vuelve a mandarlo
    assert run(ini.tick(at(24, 9, 0))) == "briefing"


def test_questions_one_at_a_time_by_priority_with_cooldown(store, fixed_signals):
    bot, ini = make(store)
    store.set("briefing_date", "2026-10-23")
    assert run(ini.tick(at(23, 11))) == "question"
    assert "SLA X" in bot.sent[-1]  # prioridad 60 antes que el nodo (45)
    assert run(ini.tick(at(23, 11, 30))) == "gap"
    assert run(ini.tick(at(23, 12, 0))) == "question"
    assert "Rigel" in bot.sent[-1]
    assert run(ini.tick(at(23, 13, 0))) == "nothing"  # todo preguntado y en enfriamiento
    # A los 3 días el SLA vuelve a estar disponible; el nodo (2 días) también
    store.set("briefing_date", "2026-10-26")
    assert run(ini.tick(at(26, 12, 0))) == "question"
    assert "SLA X" in bot.sent[-1]


def test_curiosity_researches_oldest_topic(store, monkeypatch):
    monkeypatch.setattr(signals, "gather", lambda now, cid, st: [])
    asked = []

    async def research(q, reason):
        asked.append((q, reason))
        return "**En corto:** hay novedades [1]."

    store.add_topic("MCP y agentes", "trabajas con sirius")
    store.add_topic("precios RTX 5070")
    store.set("briefing_date", "2026-10-23")
    bot, ini = make(store, research=research)
    assert run(ini.tick(at(23, 12))) == "curiosity"
    assert asked[0][0] == "Novedades recientes sobre MCP y agentes" and asked[0][1] == "trabajas con sirius"
    assert "por mi cuenta: MCP y agentes" in bot.sent[-1]
    # No repite antes de 20 h aunque pase el espacio mínimo
    assert run(ini.tick(at(23, 15))) == "nothing"
    assert run(ini.tick(at(24, 12))) == "briefing"
    assert run(ini.tick(at(24, 13))) == "curiosity"
    assert asked[-1][0].endswith("precios RTX 5070")


def test_curiosity_only_in_daytime(store, monkeypatch):
    monkeypatch.setattr(signals, "gather", lambda now, cid, st: [])

    async def research(q, reason):
        return "x"

    store.add_topic("tema")
    store.set("briefing_date", "2026-10-23")
    bot, ini = make(store, research=research)
    assert run(ini.tick(at(23, 20))) == "nothing"


def test_evening_wrap_only_with_content(store, monkeypatch):
    monkeypatch.setattr(signals, "gather", lambda now, cid, st: [])
    store.set("briefing_date", "2026-10-23")
    bot, ini = make(store)
    assert run(ini.tick(at(23, 21, 5))) == "nothing"  # nada que contar: no manda cierre
    store.mark_said("sla:abc", "sla", "El SLA X está vencido", at(23, 11).timestamp())
    assert run(ini.tick(at(24, 21, 5))) in ("nothing", "wrap")
    store.mark_said("sla:abc", "sla", "El SLA X está vencido", at(25, 11).timestamp())
    store.set("briefing_date", "2026-10-25")
    assert run(ini.tick(at(25, 21, 5))) == "wrap"
    assert "Cierre del día" in bot.sent[-1] and "SLA X" in bot.sent[-1]


def test_failed_send_is_not_marked(store, fixed_signals):
    async def nope(text):
        return False

    s = Settings(quiet=(23, 8), morning_hour=9, evening_hour=21, min_gap_min=45, curiosity_every_h=20)
    ini = Initiative(nope, store=store, creator_id=1, settings=s)
    assert run(ini.tick(at(23, 9))) == "nothing"
    assert store.get("briefing_date") == ""


def test_due_question_cooldown(store):
    sig = Signal("job", "job:1", 50, "", "¿Postulamos?")
    now = at(23, 12).timestamp()
    assert signals.due_question([sig], store, now) is sig
    store.mark_said("job:1", "job", "¿Postulamos?", now)
    assert signals.due_question([sig], store, now + 3 * 86400) is None
    assert signals.due_question([sig], store, now + 4 * 86400) is sig


def test_topic_seed_question(store):
    assert signals.topic_signals(store)[0].key == "topics:seed"
    store.add_topic("algo")
    assert signals.topic_signals(store) == []


def test_follow_topic_tool(store):
    out = run(tool.tool_follow_topic("add", "MCP, agentes; precios GPU", "curiosidad", store=store))
    assert "**MCP**" in out and "**precios GPU**" in out
    assert "MCP" in run(tool.tool_follow_topic("list", store=store))
    assert "Dejé de seguir" in run(tool.tool_follow_topic("remove", "mcp", store=store))
    assert "MCP" not in run(tool.tool_follow_topic("list", store=store))
    assert run(tool.tool_follow_topic("list", permission_level=1, store=store)).startswith("❌")


def test_briefing_tool(store, fixed_signals):
    out = run(tool.tool_briefing(1, 0, store=store))
    assert "Buenos días" in out
    assert run(tool.tool_briefing(1, 1, store=store)).startswith("❌")


def test_gather_survives_broken_collectors(store, monkeypatch):
    def boom(now):
        raise RuntimeError("x")

    monkeypatch.setattr(signals, "COLLECTORS", [boom])
    monkeypatch.setattr(signals, "reminders_today", lambda uid, now: [])
    out = signals.gather(at(23, 10), 1, store)
    assert [s.key for s in out] == ["topics:seed"]


def test_heartbeat_alert_on_initiative_tick(store):
    from unittest.mock import MagicMock

    from initiative.heartbeat import HeartbeatResult

    bot = Bot()
    hb_mock = MagicMock()
    hb_mock.evaluate.return_value = HeartbeatResult(
        status="ALERT",
        salience=85,
        should_notify_discord=True,
        alert_message="Dead Man's Switch crítico: 3.2h restantes",
    )

    s = Settings(quiet=(23, 8), morning_hour=9, evening_hour=21, min_gap_min=45)
    ini = Initiative(bot.send, store=store, creator_id=1, settings=s, heartbeat_engine=hb_mock)
    assert run(ini.tick(at(23, 15))) == "heartbeat_alert"
    assert "Alerta Heartbeat" in bot.sent[-1]
    assert "Dead Man" in bot.sent[-1]


def test_heartbeat_curiosity_worker_silent_on_initiative_tick(store):
    from unittest.mock import AsyncMock, MagicMock

    from initiative.heartbeat import HeartbeatResult

    bot = Bot()
    hb_mock = MagicMock()
    hb_mock.evaluate.return_value = HeartbeatResult(
        status="HEARTBEAT_OK",
        salience=10,
        should_notify_discord=False,
        should_investigate_curiosity=True,
        pending_curiosities=1,
    )

    worker_mock = AsyncMock()
    worker_mock.process_next.return_value = 1

    s = Settings(quiet=(23, 8), morning_hour=9, evening_hour=21, min_gap_min=45)
    ini = Initiative(
        bot.send,
        store=store,
        creator_id=1,
        settings=s,
        heartbeat_engine=hb_mock,
        curiosity_worker=worker_mock,
    )
    # Debe procesar la curiosidad silenciosamente y continuar
    run(ini.tick(at(23, 15)))
    assert worker_mock.process_next.called
    assert not any("Alerta Heartbeat" in msg for msg in bot.sent)
