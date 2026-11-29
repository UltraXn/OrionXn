from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from reminders.sla import classify, parse_note
from reminders.store import ReminderStore, default_db_path
from reminders.timeparse import local_tz, parse_when


@pytest.mark.parametrize(
    "raw, now_dt",
    [
        ("2026-02-31 10:00", datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc)),
        ("9999-99-99", datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc)),
        ("9999-12-31T23:59:59-10:00", datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc)),
        ("0001-01-01T00:00:00+10:00", datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc)),
        ("29/02", datetime(2024, 3, 1, 10, 0, tzinfo=timezone.utc)),
        ("en 999999999999 semanas", datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc)),
        ("23:59", datetime(9999, 12, 31, 23, 59, 59, tzinfo=local_tz())),
    ],
)
def test_parse_when_invalid_dates_and_overflow_return_none(raw: str, now_dt: datetime):
    assert parse_when(raw, now=now_dt) is None


@given(text=st.text())
def test_parse_when_never_crashes_on_arbitrary_text(text: str):
    fixed_now = datetime(2026, 6, 15, 12, 0, tzinfo=local_tz())
    res = parse_when(text, now=fixed_now)
    if res is not None:
        assert isinstance(res, datetime) and res.tzinfo is not None
        assert 0 <= res.hour <= 23 and 0 <= res.minute <= 59


@given(dt=st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2099, 12, 31)))
def test_parse_when_iso_roundtrip(dt: datetime):
    tz = local_tz()
    aware = dt.replace(tzinfo=timezone.utc).astimezone(tz)
    parsed = parse_when(aware.isoformat(), now=aware)
    assert parsed is not None
    assert parsed.astimezone(timezone.utc) == aware.astimezone(timezone.utc)


@given(body=st.text(max_size=400))
def test_sla_parse_note_never_crashes_on_arbitrary_markdown(tmp_path_factory, body: str):
    vault = tmp_path_factory.mktemp("vault")
    note = vault / "proj.md"
    note.write_text(body, encoding="utf-8")
    items = parse_note(note, vault)
    assert isinstance(items, list)
    fixed_now = datetime(2026, 6, 15, 12, 0, tzinfo=local_tz())
    for item in items:
        assert isinstance(classify(item, fixed_now), str)


def test_reminder_store_terminal_states_and_zero_next_due(tmp_path: Path):
    store = ReminderStore(tmp_path / "r.db")
    rid_done = store.add(1, "done item", 100.0)
    rid_cancel = store.add(1, "cancel item", 100.0)
    rid_zero = store.add(1, "zero item", 100.0, repeat="diario")

    assert store.set_status(rid_done, "hecho", user_id=1) is True
    assert store.set_status(rid_cancel, "cancelado", user_id=1) is True
    assert store.snooze(rid_done, 500.0, user_id=1) is False
    assert store.snooze(rid_cancel, 500.0, user_id=1) is False
    assert store.get(rid_done)["status"] == "hecho"
    assert store.get(rid_cancel)["status"] == "cancelado"

    store.mark_notified(rid_done)
    assert store.get(rid_done)["status"] == "hecho"
    store.mark_notified(rid_zero, next_due=0.0)
    row_zero = store.get(rid_zero)
    assert row_zero["status"] == "pendiente" and row_zero["due_at"] == 0.0

    rid_chan = store.add(1, "ping", 1000.0, channel_id=98765)
    assert store.get(rid_chan)["channel_id"] == 98765


def test_default_db_path_and_ampm_timeparse(monkeypatch: pytest.MonkeyPatch):
    assert default_db_path().name == "reminders.db"
    monkeypatch.setitem(sys.modules, "config", None)
    fallback_path = default_db_path()
    assert fallback_path.parts[-2:] == ("data", "reminders.db")

    tz = local_tz()
    fixed_now = datetime(2026, 6, 15, 10, 0, tzinfo=tz)
    dt_colon_pm = parse_when("mañana a las 03:15 pm", now=fixed_now)
    dt_loose_pm = parse_when("mañana a las 9 y 15 pm", now=fixed_now)
    dt_noon_pm = parse_when("mañana a las 12:30 pm", now=fixed_now)
    assert dt_colon_pm is not None and (dt_colon_pm.hour, dt_colon_pm.minute) == (15, 15)
    assert dt_loose_pm is not None and (dt_loose_pm.hour, dt_loose_pm.minute) == (21, 15)
    assert dt_noon_pm is not None and (dt_noon_pm.hour, dt_noon_pm.minute) == (12, 30)


@settings(max_examples=8, stateful_step_count=10, deadline=None)
class ReminderStoreStateMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self._tmp = tempfile.TemporaryDirectory(prefix="orion_rem_sm_", ignore_cleanup_errors=True)
        self.store = ReminderStore(Path(self._tmp.name) / "reminders.db")
        self.model: dict[int, dict] = {}

    def teardown(self) -> None:
        self._tmp.cleanup()

    @rule(
        user_id=st.sampled_from([1, 2]),
        text=st.text(min_size=1, max_size=40),
        due_at=st.floats(min_value=0.0, max_value=1e9, allow_nan=False, allow_infinity=False),
        repeat=st.sampled_from(["", "diario", "semanal"]),
    )
    def add_item(self, user_id: int, text: str, due_at: float, repeat: str) -> None:
        rid = self.store.add(user_id, text, due_at, repeat=repeat)
        self.model[rid] = {"user_id": user_id, "due_at": float(due_at), "status": "pendiente"}

    @precondition(lambda self: bool(self.model))
    @rule(
        idx=st.integers(min_value=0, max_value=100),
        new_status=st.sampled_from(["pendiente", "avisado", "hecho", "cancelado"]),
        user_id=st.sampled_from([1, 2]),
    )
    def change_status(self, idx: int, new_status: str, user_id: int) -> None:
        rid = sorted(self.model)[idx % len(self.model)]
        ok = self.store.set_status(rid, new_status, user_id=user_id)
        if self.model[rid]["user_id"] == user_id:
            assert ok is True
            self.model[rid]["status"] = new_status
        else:
            assert ok is False

    @precondition(lambda self: bool(self.model))
    @rule(
        idx=st.integers(min_value=0, max_value=100),
        new_due=st.floats(min_value=0.0, max_value=1e9, allow_nan=False, allow_infinity=False),
        user_id=st.sampled_from([1, 2]),
    )
    def snooze_item(self, idx: int, new_due: float, user_id: int) -> None:
        rid = sorted(self.model)[idx % len(self.model)]
        ok = self.store.snooze(rid, new_due, user_id=user_id)
        item = self.model[rid]
        if item["user_id"] == user_id and item["status"] in ("pendiente", "avisado"):
            assert ok is True
            item["status"] = "pendiente"
            item["due_at"] = float(new_due)
        else:
            assert ok is False

    @precondition(lambda self: bool(self.model))
    @rule(
        idx=st.integers(min_value=0, max_value=100),
        next_due=st.one_of(st.none(), st.floats(min_value=0.0, max_value=1e9, allow_nan=False, allow_infinity=False)),
    )
    def notify_item(self, idx: int, next_due: float | None) -> None:
        rid = sorted(self.model)[idx % len(self.model)]
        self.store.mark_notified(rid, next_due=next_due)
        item = self.model[rid]
        if item["status"] == "pendiente":
            if next_due is not None:
                item["due_at"] = float(next_due)
            else:
                item["status"] = "avisado"

    @invariant()
    def store_matches_model(self) -> None:
        open_rows = self.store.list_open(limit=500)
        assert {r["id"] for r in open_rows} == {
            rid for rid, m in self.model.items() if m["status"] in ("pendiente", "avisado")
        }
        now_probe = 5e8
        due_ids = {r["id"] for r in self.store.due(now=now_probe)}
        assert due_ids == {
            rid for rid, m in self.model.items() if m["status"] == "pendiente" and m["due_at"] <= now_probe
        }
        with self.store._conn() as conn:
            rows = {r["id"]: dict(r) for r in conn.execute("SELECT id, status, due_at FROM reminders")}
        assert set(rows) == set(self.model)
        for rid, m in self.model.items():
            assert rows[rid]["status"] == m["status"] and rows[rid]["due_at"] == m["due_at"]


TestReminderStoreStateful = pytest.mark.timeout(60)(ReminderStoreStateMachine.TestCase)
