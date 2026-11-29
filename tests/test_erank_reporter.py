"""Unit tests for eRank Automated Reporter, NotebookLM Bridge, and ErankReporterCog."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

import config
from orion_tools import erank_reporter, notebooklm_bridge

TZ_CL = ZoneInfo("America/Santiago")


# =============================================================================
# 1. Schedule Persistence & Due Logic
# =============================================================================


def test_schedule_config_defaults_and_persistence(tmp_path: Path):
    cfg_path = tmp_path / "erank_schedule.json"
    cfg = erank_reporter.load_schedule_config(cfg_path)
    assert cfg["enabled"] is True
    assert cfg["frequency"] == "weekly"
    assert config.CREATOR_ID in cfg["recipients"]
    assert erank_reporter.MOCHI_USER_ID in cfg["recipients"]
    assert cfg["notebooklm_id"] == notebooklm_bridge.DEFAULT_ETSY_NOTEBOOK_ID

    updated = erank_reporter.update_schedule_config(
        frequency="daily",
        hour=9,
        minute=30,
        add_keywords=["floral wedding invite"],
        remove_keywords=["digital wedding invite"],
        country="gbr",
        path=cfg_path,
    )
    assert updated["frequency"] == "daily"
    assert updated["hour"] == 9
    assert updated["minute"] == 30
    assert updated["country"] == "GBR"
    assert "floral wedding invite" in updated["keywords"]
    assert "digital wedding invite" not in updated["keywords"]

    reloaded = erank_reporter.load_schedule_config(cfg_path)
    assert reloaded["hour"] == 9
    assert reloaded["country"] == "GBR"


def test_parse_hhmm_validation():
    assert erank_reporter.parse_hhmm("09:05") == (9, 5)
    assert erank_reporter.parse_hhmm("23:59") == (23, 59)
    with pytest.raises(ValueError):
        erank_reporter.parse_hhmm("25:00")
    with pytest.raises(ValueError):
        erank_reporter.parse_hhmm("10am")


def test_is_schedule_due_weekly_and_no_double_fire():
    cfg = erank_reporter.default_schedule_config()
    cfg["frequency"] = "weekly"
    cfg["weekday"] = 0  # Monday
    cfg["hour"] = 10
    cfg["minute"] = 0

    # Monday 09:59 -> not due yet
    mon_early = datetime(2026, 11, 16, 9, 59, tzinfo=TZ_CL)
    assert erank_reporter.is_schedule_due(cfg, now=mon_early) is False

    # Monday 10:05 -> due!
    mon_due = datetime(2026, 11, 16, 10, 5, tzinfo=TZ_CL)
    assert erank_reporter.is_schedule_due(cfg, now=mon_due) is True

    # After running Monday 10:05, Monday 15:00 -> must NOT double fire
    cfg["last_run_at"] = mon_due.isoformat()
    mon_later = datetime(2026, 11, 16, 15, 0, tzinfo=TZ_CL)
    assert erank_reporter.is_schedule_due(cfg, now=mon_later) is False

    # Tuesday 10:05 -> wrong weekday
    tue = datetime(2026, 11, 17, 10, 5, tzinfo=TZ_CL)
    assert erank_reporter.is_schedule_due(cfg, now=tue) is False

    # Next Monday 10:00 -> due again
    next_mon = datetime(2026, 11, 23, 10, 0, tzinfo=TZ_CL)
    assert erank_reporter.is_schedule_due(cfg, now=next_mon) is True


def test_is_schedule_due_daily_every_n_days_and_paused():
    cfg = erank_reporter.default_schedule_config()
    cfg["enabled"] = False
    assert erank_reporter.is_schedule_due(cfg, now=datetime(2026, 11, 16, 12, 0, tzinfo=TZ_CL)) is False

    cfg["enabled"] = True
    cfg["frequency"] = "every_n_days"
    cfg["interval_days"] = 3
    cfg["hour"] = 10
    cfg["last_run_at"] = datetime(2026, 11, 15, 10, 1, tzinfo=TZ_CL).isoformat()

    assert erank_reporter.is_schedule_due(cfg, now=datetime(2026, 11, 17, 10, 5, tzinfo=TZ_CL)) is False
    assert erank_reporter.is_schedule_due(cfg, now=datetime(2026, 11, 18, 10, 5, tzinfo=TZ_CL)) is True


# =============================================================================
# 2. Normalization, Deltas & Full Pipeline
# =============================================================================


def test_normalize_keyword_row_handles_dict_and_scalars():
    row_dict = erank_reporter.normalize_keyword_row(
        {
            "keyword": "bilingual wedding invite",
            "avg_searches": {"order_value": 1200},
            "avg_clicks": {"order_value": 950},
            "avg_ctr": {"value": "79%"},
            "competition": {"order_value": 2400},
        }
    )
    assert row_dict["searches"] == 1200
    assert row_dict["clicks"] == 950
    assert row_dict["ctr"] == 79.0
    assert row_dict["competition"] == 2400
    assert row_dict["ratio"] == 0.5


def test_compute_deltas():
    prev = {
        "all_keywords": [
            {"keyword": "canva wedding website", "searches": 800, "competition": 1500},
        ]
    }
    curr = [
        {"keyword": "canva wedding website", "searches": 1050, "competition": 1400},
    ]
    deltas = erank_reporter.compute_deltas(curr, prev)
    assert len(deltas) == 1
    assert deltas[0]["delta_searches"] == 250
    assert deltas[0]["delta_competition"] == -100


@pytest.mark.asyncio
async def test_run_erank_report_pipeline_end_to_end(tmp_path: Path):
    cfg_path = tmp_path / "schedule.json"
    hist_path = tmp_path / "history.json"
    reports_dir = tmp_path / "reports"
    csv_dir = tmp_path / "csvs"

    fake_client = MagicMock()
    fake_client.search_related_keywords = AsyncMock(
        return_value={
            "data": [
                {
                    "keyword": "bilingual wedding invitation",
                    "avg_searches": {"order_value": 1800},
                    "avg_clicks": {"order_value": 1400},
                    "avg_ctr": {"value": 78},
                    "competition": {"order_value": 2100},
                },
                {
                    "keyword": "spanish english wedding invite",
                    "avg_searches": 950,
                    "avg_clicks": 820,
                    "avg_ctr": 86,
                    "competition": 900,
                },
            ]
        }
    )
    fake_client.export_related_searches = AsyncMock(side_effect=lambda keyword, country, output_path: output_path)
    fake_client.check_quota = AsyncMock(return_value={"daily": {"remaining": 198, "limit": 200}})

    cfg = erank_reporter.update_schedule_config(
        keywords=["bilingual wedding invitation"],
        sync_notebooklm=True,
        export_csv=True,
        path=cfg_path,
    )

    mock_nlm = AsyncMock(
        return_value={
            "ok": True,
            "notebook_id": cfg["notebooklm_id"],
            "source_id": "src-12345",
            "title": "eRank Informe Etsy",
            "url": notebooklm_bridge.notebook_url(cfg["notebooklm_id"]),
        }
    )

    with patch.object(notebooklm_bridge, "add_source_file", mock_nlm):
        res = await erank_reporter.run_erank_report_pipeline(
            cfg,
            client=fake_client,
            config_path=cfg_path,
            history_path=hist_path,
            reports_dir=reports_dir,
            csv_dir=csv_dir,
        )

    assert Path(res["report_path"]).is_file()
    assert (reports_dir / "LATEST_REPORT.md").is_file()
    assert res["notebooklm_sync"]["ok"] is True
    assert res["notebooklm_sync"]["source_id"] == "src-12345"
    assert len(res["top_opportunities"]) == 2
    assert mock_nlm.await_count == 1

    saved_cfg = erank_reporter.load_schedule_config(cfg_path)
    assert saved_cfg["last_notebooklm_source_id"] == "src-12345"
    assert saved_cfg["last_run_at"] is not None

    summary = erank_reporter.get_latest_report_summary(
        keyword_filter="spanish",
        include_history=True,
        config_path=cfg_path,
        history_path=hist_path,
        reports_dir=reports_dir,
    )
    assert "spanish english wedding invite" in summary


# =============================================================================
# 3. NotebookLM Bridge Subprocess Parsing
# =============================================================================


@pytest.mark.asyncio
async def test_notebooklm_ask_parses_json_response():
    fake_proc = MagicMock()
    fake_proc.returncode = 0
    fake_proc.communicate = AsyncMock(
        return_value=(
            json.dumps(
                {
                    "answer": "El margen neto estimado es del 80% [1].",
                    "references": [{"source_id": "s1", "citation_number": 1}],
                    "conversation_id": "conv-1",
                }
            ).encode("utf-8"),
            b"",
        )
    )

    with (
        patch.object(notebooklm_bridge, "resolve_notebooklm_executable", return_value="/usr/bin/notebooklm"),
        patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)),
    ):
        res = await notebooklm_bridge.ask_notebook("¿Cuál es el margen neto?")

    assert res["ok"] is True
    assert "80%" in res["answer"]
    assert len(res["references"]) == 1
    assert res["conversation_id"] == "conv-1"


# =============================================================================
# 4. Cog Embed, Authorization & DM Broadcast
# =============================================================================


def test_cog_authorization_and_embed():
    from cogs import erank_reporter as cog_mod

    assert cog_mod._is_authorized(config.CREATOR_ID) is True
    assert cog_mod._is_authorized(erank_reporter.MOCHI_USER_ID) is True
    assert cog_mod._is_authorized(900000000000000001) is False

    run_data = {
        "date_label": "2026-11-18",
        "country": "USA",
        "seed_keywords": ["wedding invitation template"],
        "top_opportunities": [
            {
                "keyword": "bilingual wedding invite",
                "searches": 1800,
                "clicks": 1400,
                "ctr": 78.0,
                "competition": 2100,
                "ratio": 0.857,
                "score": 12.5,
            }
        ],
        "deltas": [],
        "notebooklm_sync": {"ok": True, "title": "eRank Informe Etsy 2026-11-18"},
        "quota": {"daily": {"remaining": 195, "limit": 200}},
        "csv_paths": ["a.csv"],
    }
    embed = cog_mod.build_report_embed(run_data, erank_reporter.default_schedule_config())
    assert "2026-11-18" in (embed.title or "")
    field_names = [f.name for f in embed.fields]
    assert any("NotebookLM" in n for n in field_names)
    assert any("Oportunidades" in n for n in field_names)


# =============================================================================
# 5. Long-Lived Rolling Cookie Jar & Remember-Me Auto-Refresh
# =============================================================================


@pytest.mark.asyncio
async def test_erank_client_rotates_cookies_and_recovers_via_remember(tmp_path: Path):
    from orion_tools.erank_client import ErankClient, load_session_store, save_session_store, session_diagnostics

    sess_path = tmp_path / "erank_session.json"
    save_session_store(
        {
            "sid_er": "old_sid",
            "XSRF-TOKEN": "old_xsrf",
            "remember_web_59ba36addc2b2f9401580f014c7f58ea4e30989d": "long_lived_token",
        },
        session_path=sess_path,
    )

    diag = session_diagnostics(sess_path)
    assert diag["has_remember_cookie"] is True
    assert diag["has_sid"] is True

    # 1st API call returns 401, then GET /keyword-tool returns Set-Cookie with fresh sid/xsrf,
    # then 2nd API call succeeds with 200 and new rotated cookie!
    class _FakeResp:
        def __init__(self, status: int, payload=None, set_cookies=None):
            self.status = status
            self._payload = payload or {}
            self.cookies = {}
            self._set_cookies = set_cookies or []
            self.headers = MagicMock()
            self.headers.getall = MagicMock(return_value=self._set_cookies)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def json(self):
            return self._payload

        async def text(self):
            return json.dumps(self._payload)

    api_responses = [
        _FakeResp(401, {"message": "Unauthenticated"}),
        _FakeResp(200, {"remaining": 200, "limit": 200}, set_cookies=["sid_er=final_sid; Path=/"]),
    ]

    fake_session = MagicMock()
    fake_session.request = MagicMock(side_effect=api_responses)
    fake_session.get = MagicMock(
        return_value=_FakeResp(
            200,
            set_cookies=["sid_er=refreshed_sid; Path=/", "XSRF-TOKEN=refreshed_xsrf; Path=/"],
        )
    )

    client = ErankClient(session=fake_session, session_path=sess_path)
    res = await client.keep_alive()

    assert res["ok"] is True
    assert res["daily"]["remaining"] == 200
    assert client.sid_cookie == "final_sid"
    assert client.xsrf_token == "refreshed_xsrf"

    persisted = load_session_store(sess_path)
    assert persisted["cookies"]["sid_er"] == "final_sid"
    assert persisted["cookies"]["XSRF-TOKEN"] == "refreshed_xsrf"
    assert persisted["last_keepalive_at"] is not None
