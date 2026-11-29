"""
Tests de recordatorios y SLA (reminders/): fechas en español, registro en SQLite,
herramientas reminder y sla_status, lectura de SLA desde notas y avisos del cog.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio
from datetime import datetime, timedelta

import pytest

from reminders import sla
from reminders.store import ReminderStore
from reminders.timeparse import local_tz, next_occurrence, parse_when
from reminders.tool import pending_alerts, tool_reminder, tool_sla_status

TZ = local_tz()
NOW = datetime(2026, 10, 23, 1, 0, tzinfo=TZ)  # viernes


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def store(tmp_path):
    return ReminderStore(tmp_path / "reminders.db")


# ---------------------------------------------------------------------------
# Fechas
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,expected",
    [
        ("en 20 min", (23, 1, 20)),
        ("en dos horas", (23, 3, 0)),
        ("dentro de media hora", (23, 1, 30)),
        ("mañana a las 10", (24, 10, 0)),
        ("mañana a las 10 de la mañana", (24, 10, 0)),
        ("hoy 18:30", (23, 18, 30)),
        ("pasado mañana 9am", (25, 9, 0)),
        ("el lunes", (26, 9, 0)),
        ("a las 3", (23, 15, 0)),
        ("25/10 15:00", (25, 15, 0)),
        ("2026-10-25T09:00", (25, 9, 0)),
        ("mañana", (24, 9, 0)),
    ],
)
def test_parse_when(text, expected):
    dt = parse_when(text, NOW)
    assert (dt.day, dt.hour, dt.minute) == expected


def test_parse_when_unknown():
    assert parse_when("cuando pueda", NOW) is None
    assert parse_when("", NOW) is None


def test_next_occurrence():
    fri = datetime(2026, 10, 23, 9, 0, tzinfo=TZ)
    assert next_occurrence(fri, "diario").day == 24
    assert next_occurrence(fri, "habiles").day == 26  # salta el fin de semana
    assert next_occurrence(fri, "semanal").day == 30
    assert next_occurrence(datetime(2026, 1, 31, 9, 0, tzinfo=TZ), "mensual").day == 28
    assert next_occurrence(fri, "") is None


# ---------------------------------------------------------------------------
# Herramienta reminder
# ---------------------------------------------------------------------------
def test_reminder_add_list_done(store):
    out = run(tool_reminder("add", "llamar al banco", "en 2 horas", user_id=1, store=store))
    assert "llamar al banco" in out and "#1" in out
    listed = run(tool_reminder("list", user_id=1, store=store))
    assert "llamar al banco" in listed
    assert "No tienes" in run(tool_reminder("list", user_id=2, store=store))  # cada uno ve los suyos
    assert "No encontré" in run(tool_reminder("done", reminder_id=1, user_id=2, store=store))
    assert "hecho" in run(tool_reminder("done", reminder_id=1, user_id=1, store=store))
    assert "No tienes" in run(tool_reminder("list", user_id=1, store=store))


def test_reminder_validation(store):
    assert "No entendí" in run(tool_reminder("add", "x", "algún día", user_id=1, store=store))
    assert "Falta el texto" in run(tool_reminder("add", "", "mañana", user_id=1, store=store))
    assert "Repetición no válida" in run(
        tool_reminder("add", "x", "mañana", repeat="cada luna", user_id=1, store=store)
    )
    assert run(tool_reminder("list", user_id=1, permission_level=2, store=store)).startswith("❌")


def test_reminder_repeat_and_snooze(store):
    run(tool_reminder("add", "standup", "mañana a las 9", repeat="días hábiles", user_id=1, store=store))
    row = store.get(1)
    assert row["repeat"] == "habiles"
    assert "Pospuesto" in run(tool_reminder("snooze", reminder_id=1, when="en 10 min", user_id=1, store=store))


def test_due_and_mark_notified(store):
    rid = store.add(1, "tomar agua", 100.0)
    rid2 = store.add(1, "diario", 100.0, repeat="diario")
    assert [r["id"] for r in store.due(now=200.0)] == [rid, rid2]
    store.mark_notified(rid)
    store.mark_notified(rid2, next_due=86500.0)
    assert store.due(now=200.0) == []
    assert store.get(rid)["status"] == "avisado"
    assert store.get(rid2)["status"] == "pendiente"


# ---------------------------------------------------------------------------
# SLA
# ---------------------------------------------------------------------------
NOTE_EXPLICIT = """---
titulo: "Proyecto X"
fecha: 2026-10-20 08:00:00
---
# Proyecto X
**SLA Target:** 2026-10-24 (Ventana: 24 - 48 Horas)
## ⏱️ SLA & Control de Tiempos
- [ ] **Fase 1 (Backend):** SLA 24h (Límite: 2026-10-22)
- [ ] **Fase 2 (UI):** SLA 48h (Límite: 2026-10-23 05:00)
- [x] **Fase 3 (Docs):** SLA 24h (Límite: 2026-10-21)
"""

NOTE_RELATIVE = """---
fecha: 2026-10-22 12:00:00
---
## Protocolo de Ejecución & SLA
* **SLA Fase 1 (Alertas):** 24 Horas.
* **SLA Fase 2 (Altavoz):** 72 Horas.
> * **SLA Módulo 3 (posts):** 48 Horas tras completar Módulo 2.
> - **SLA Fase 4 (Comandos):** ✅ Implementado con comandos `/mood`.
"""


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "Vault"
    (v / "10-Proyectos").mkdir(parents=True)
    (v / "00-Meta").mkdir()
    (v / "10-Proyectos" / "Proyecto X.md").write_text(NOTE_EXPLICIT, encoding="utf-8")
    (v / "10-Proyectos" / "Relativo.md").write_text(NOTE_RELATIVE, encoding="utf-8")
    (v / "00-Meta" / "Recordatorios_Pendientes.md").write_text(NOTE_EXPLICIT, encoding="utf-8")
    return v


def test_parse_explicit(vault):
    items = {it.phase: it for it in sla.parse_note(vault / "10-Proyectos" / "Proyecto X.md", vault)}
    assert set(items) == {"Fase 1 (Backend)", "Fase 2 (UI)", "Fase 3 (Docs)"}  # el Target se descarta si hay fases
    assert items["Fase 1 (Backend)"].deadline.strftime("%d %H:%M") == "22 23:59"
    assert items["Fase 2 (UI)"].deadline.strftime("%d %H:%M") == "23 05:00"
    assert items["Fase 3 (Docs)"].done


def test_parse_relative(vault):
    items = {it.phase: it for it in sla.parse_note(vault / "10-Proyectos" / "Relativo.md", vault)}
    assert items["Fase 1 (Alertas)"].deadline.strftime("%d %H:%M") == "23 12:00"
    assert items["Fase 2 (Altavoz)"].deadline.strftime("%d %H:%M") == "25 12:00"
    assert items["Módulo 3 (posts)"].chained and items["Módulo 3 (posts)"].deadline is None
    assert "Fase 4 (Comandos)" not in items  # sin plazo ni límite: no es un SLA medible


def test_scan_levels_and_skip_generated(vault):
    items = sla.scan(vault, NOW)
    levels = {it.phase: it.level for it in items}
    assert levels == {
        "Fase 1 (Backend)": "vencido",
        "Fase 2 (UI)": "crítico",
        "Fase 3 (Docs)": "cumplido",
        "Fase 1 (Alertas)": "próximo",
        "Fase 2 (Altavoz)": "en plazo",
        "Módulo 3 (posts)": "en espera",
    }
    assert all("Recordatorios_Pendientes" not in it.note for it in items)
    assert items[0].level == "vencido"


def test_pending_alerts_once_per_level(vault):
    items = sla.scan(vault, NOW)
    first = pending_alerts(items, {}, NOW)
    assert {it.phase for it in first} == {"Fase 1 (Backend)", "Fase 2 (UI)"}
    states = {it.item_id: {"level": it.level} for it in first}
    assert pending_alerts(items, states, NOW) == []
    later = NOW + timedelta(hours=6)
    items2 = sla.scan(vault, later, states)
    again = pending_alerts(items2, states, later)
    # UI pasó de crítico a vencido y Alertas entró en las últimas 6 h
    assert {it.phase: it.level for it in again} == {"Fase 2 (UI)": "vencido", "Fase 1 (Alertas)": "crítico"}


def test_sla_tool_close_and_snooze(vault, store, monkeypatch):
    monkeypatch.setattr(sla, "vault_dir", lambda: vault)
    out = run(tool_sla_status("list", store=store))
    assert "Fase 1 (Backend)" in out and "Fase 3 (Docs)" not in out
    assert run(tool_sla_status("list", permission_level=1, store=store)).startswith("❌")
    assert "Hay varios" in run(tool_sla_status("close", item="proyecto x", store=store))
    assert "Cerré" in run(tool_sla_status("close", item="backend", store=store))
    assert "Fase 1 (Backend)" not in run(tool_sla_status("list", store=store))
    assert "No te aviso" in run(tool_sla_status("snooze", item="ui", when="en 2 días", store=store))
    out = run(tool_sla_status("list", store=store))
    assert "Fase 2 (UI)" not in out
    assert "Reabrí" in run(tool_sla_status("reopen", item="backend", store=store))


# ---------------------------------------------------------------------------
# Cog (sin Discord real)
# ---------------------------------------------------------------------------
class _FakeUser:
    def __init__(self):
        self.sent = []

    async def send(self, text):
        self.sent.append(text)


class _FakeBot:
    def __init__(self):
        self.user_obj = _FakeUser()

    def get_user(self, uid):
        return self.user_obj

    def get_channel(self, cid):
        return None


def _cog(monkeypatch):
    from cogs import reminders as cogmod

    monkeypatch.setattr(cogmod.RemindersCog, "__init__", lambda self, bot: setattr(self, "bot", bot))
    return cogmod, cogmod.RemindersCog(_FakeBot())


def test_cog_delivers_and_reschedules(store, monkeypatch):
    cogmod, cog = _cog(monkeypatch)
    once = store.add(1, "tomar agua", 100.0)
    daily = store.add(1, "standup", 100.0, repeat="diario")
    assert run(cog.deliver_due(store)) == 2
    assert any("tomar agua" in m for m in cog.bot.user_obj.sent)
    assert store.get(once)["status"] == "avisado"
    nxt = store.get(daily)
    assert nxt["status"] == "pendiente" and nxt["due_at"] > __import__("time").time()
    assert run(cog.deliver_due(store)) == 0


def test_cog_sla_first_run_then_only_changes(vault, store, monkeypatch):
    cogmod, cog = _cog(monkeypatch)
    monkeypatch.setattr(sla, "vault_dir", lambda: vault)
    monkeypatch.setattr(cogmod.config, "CREATOR_ID", 1, raising=False)
    first = run(cog.check_sla_once(store))
    assert first >= 2 and "Te los muestro una vez" in cog.bot.user_obj.sent[0]
    assert run(cog.check_sla_once(store)) == 0
