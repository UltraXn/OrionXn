import contextlib

"""
Fase 3 de la integración Sirius ↔ Orion: `!sirius stats` sobre los spans de telemetry.db.
"""

from datetime import datetime, timedelta, timezone

import pytest

import telemetry
from navigator import sirius_stats
from navigator.guard import BlockedURLError


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "telemetry.db"
    telemetry.configure(path, enabled=True)
    yield path
    telemetry.configure(None)


def _spans(kind, name, n, caller="discord", fail=None, **attrs):
    for _ in range(n):
        with contextlib.suppress(Exception), telemetry.span(kind, name, caller, **attrs):
            if fail:
                raise fail


def test_percentile_nearest_rank():
    assert sirius_stats.percentile([], 50) is None
    assert sirius_stats.percentile([10, 20, 30, 40], 50) == 20
    assert sirius_stats.percentile(list(range(1, 101)), 95) == 95


def test_collect_counts_errors_blocks_timeouts_and_callers(db):
    _spans("sirius", "sirius_check_stock", 3)
    _spans("sirius", "sirius_check_stock", 2, caller="mcp:rigel")
    _spans("sirius", "sirius_check_stock", 1, fail=BlockedURLError("loopback"))
    _spans("sirius", "sirius_audit", 1, fail=TimeoutError("lento"))
    _spans("sirius", "sirius_audit", 1, fail=RuntimeError("chrome cayó en https://ejemplo.com/carrito?token=1"))
    _spans("cdp", "navigate", 4)
    _spans("tool", "web_search", 5)  # no es de Sirius
    assert telemetry.flush(5.0)

    stats = sirius_stats.collect(db, hours=24)
    stock = stats.tools["sirius_check_stock"]
    assert stock.calls == 6 and stock.blocked == 1 and stock.errors == 0
    assert stock.callers == {"discord": 4, "mcp": 2}
    audit = stats.tools["sirius_audit"]
    assert audit.timeouts == 1 and audit.errors == 1
    assert set(stats.tools) == {"sirius_check_stock", "sirius_audit"}
    assert stats.phases["navigate"].calls == 4
    assert [e[1] for e in stats.recent_errors] == ["sirius_audit"]
    assert "token=1" not in stats.recent_errors[0][3]  # el span ya guarda el error sin la URL completa


def test_window_excludes_old_spans(db):
    _spans("sirius", "sirius_extract_page", 2)
    assert telemetry.flush(5.0)
    later = datetime.now(timezone.utc) + timedelta(hours=3)
    assert sirius_stats.collect(db, hours=1, now=later).tools == {}
    assert sirius_stats.collect(db, hours=24, now=later).tools["sirius_extract_page"].calls == 2


def test_decision_path_share(db):
    _spans("decision", "s1", 2)
    _spans("decision", "rules", 1)
    _spans("decision", "s2", 1)
    assert telemetry.flush(5.0)
    stats = sirius_stats.collect(db)
    assert stats.s1_share == 0.5
    assert stats.path_share("rules", "s1") == 0.75
    assert "75%" in sirius_stats.format_report(stats)


def test_report_without_database_or_calls(tmp_path, db):
    missing = sirius_stats.format_report(sirius_stats.collect(tmp_path / "no-existe.db"))
    assert "No hay base de telemetría" in missing
    _spans("tool", "web_search", 1)
    assert telemetry.flush(5.0)
    assert "Sin llamadas a Sirius" in sirius_stats.format_report(sirius_stats.collect(db))


def test_report_fits_in_a_discord_message(db):
    for i in range(60):
        _spans("sirius", f"sirius_tool_{i:02d}", 2, fail=RuntimeError("x" * 300))
        _spans("cdp", f"fase_{i:02d}", 1)
    assert telemetry.flush(10.0)
    text = sirius_stats.format_report(sirius_stats.collect(db))
    assert len(text) <= 2000
    assert text.count("```") % 2 == 0
