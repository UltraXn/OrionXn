from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp.test_utils import make_mocked_request

import config
import desktop_hud
from coding_harness.tools_adapter import set_shared_coding_worker
from hud_approvals import ApprovalStatus, HudApprovalRegistry


def test_build_desktop_hud_payload_includes_coding_jobs_and_pending_approvals(tmp_path: Path) -> None:
    reg = HudApprovalRegistry(db_path=tmp_path / "approvals.db")
    reg.create(source="coding_harness", action_type="git_auto_commit", summary="Commit fix", job_id="j-100")

    payload = desktop_hud.build_desktop_hud_payload(
        latest_agy_telemetry={"power_draw_w": 180.0, "temperature_c": 61},
        telemetry_db_path=tmp_path / "missing_tel.db",
        hermes_db_path=tmp_path / "missing_hermes.db",
        coding_db_path=tmp_path / "missing_coding.db",
        approval_registry=reg,
    )
    assert payload["coding_jobs"] == []
    assert len(payload["pending_approvals"]) == 1
    assert payload["pending_approvals"][0]["source"] == "coding_harness"
    assert payload["pending_approvals"][0]["job_id"] == "j-100"


def test_get_active_coding_jobs_filters_and_redacts(tmp_path: Path) -> None:
    coding_db = tmp_path / "coding_test.db"
    conn = sqlite3.connect(str(coding_db), timeout=30.0)
    conn.execute(
        """
        CREATE TABLE coding_jobs (
            job_id TEXT PRIMARY KEY,
            goal TEXT NOT NULL,
            repo_path TEXT NOT NULL,
            backend TEXT NOT NULL,
            status TEXT NOT NULL,
            branch_name TEXT,
            iterations_used INTEGER DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """
    )
    rows = [
        (
            "j-1",
            "Fix bug with Bearer secret-tok-12345",
            "/repo/a",
            "native",
            "running",
            "feat/1",
            2,
            "2026-11-19T01:00:00Z",
        ),
        ("j-2", "Add feature", "/repo/b", "pi", "queued", "feat/2", 0, "2026-11-19T01:05:00Z"),
        ("j-3", "Paused task", "/repo/c", "claude_code", "paused", "feat/3", 1, "2026-11-19T01:02:00Z"),
        ("j-4", "Done task", "/repo/d", "native", "completed", "feat/4", 5, "2026-11-19T01:10:00Z"),
        ("j-5", "Failed task", "/repo/e", "native", "failed", "feat/5", 3, "2026-11-19T01:08:00Z"),
    ]
    conn.executemany(
        """
        INSERT INTO coding_jobs (job_id, goal, repo_path, backend, status, branch_name, iterations_used, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()
    conn.close()

    active = desktop_hud.get_active_coding_jobs(coding_db_path=coding_db, limit=5)
    assert len(active) == 3
    job_ids = [j["job_id"] for j in active]
    assert "j-2" in job_ids
    assert "j-3" in job_ids
    assert "j-1" in job_ids
    assert "j-4" not in job_ids
    assert "j-5" not in job_ids

    # Verify secret redaction on goal
    j1 = next(j for j in active if j["job_id"] == "j-1")
    assert "secret-tok-12345" not in j1["goal"]
    assert "[REDACTED" in j1["goal"]


@pytest.mark.asyncio
async def test_decision_endpoint_requires_auth_and_maps_status_codes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from cogs.api import ApiCog

    monkeypatch.setenv("DEADMAN_SECRET_KEY", "test-secret-xyz")
    cog = ApiCog.__new__(ApiCog)
    cog.approval_registry = HudApprovalRegistry(db_path=tmp_path / "approvals.db")
    cog.last_hud_poll_ts = 0.0
    item = cog.approval_registry.create(source="discord", action_type="run_cmd", summary="Check logs", ttl_secs=60.0)

    # 401 Unauthorized
    req_unauth = make_mocked_request(
        "POST",
        f"/api/desktop/hud/approvals/{item.token_id}/decision",
        match_info={"token_id": item.token_id},
    )
    resp_unauth = await cog.handle_hud_approval_decision(req_unauth)
    assert resp_unauth.status == 401

    # 200 OK (First writer)
    async def _json_ok():
        return {"approve": True, "source": "gpui_hud"}

    req1 = make_mocked_request(
        "POST",
        f"/api/desktop/hud/approvals/{item.token_id}/decision",
        headers={"Authorization": "Bearer test-secret-xyz"},
        match_info={"token_id": item.token_id},
    )
    req1.json = _json_ok
    resp1 = await cog.handle_hud_approval_decision(req1)
    assert resp1.status == 200
    resp1_body = json.loads(resp1.text)
    assert resp1_body["ok"] is True
    assert resp1_body["status"] == "approved"

    # 409 Conflict (Second writer)
    req2 = make_mocked_request(
        "POST",
        f"/api/desktop/hud/approvals/{item.token_id}/decision",
        headers={"Authorization": "Bearer test-secret-xyz"},
        match_info={"token_id": item.token_id},
    )
    req2.json = _json_ok
    resp2 = await cog.handle_hud_approval_decision(req2)
    assert resp2.status == 409
    resp2_body = json.loads(resp2.text)
    assert resp2_body["error"] == "Approval already decided"

    # 410 Expired
    exp_item = cog.approval_registry.create(
        source="coding_harness", action_type="commit", summary="Late", ttl_secs=0.05
    )
    await asyncio.sleep(0.06)
    req3 = make_mocked_request(
        "POST",
        f"/api/desktop/hud/approvals/{exp_item.token_id}/decision",
        headers={"Authorization": "Bearer test-secret-xyz"},
        match_info={"token_id": exp_item.token_id},
    )
    req3.json = _json_ok
    resp3 = await cog.handle_hud_approval_decision(req3)
    assert resp3.status == 410
    resp3_body = json.loads(resp3.text)
    assert resp3_body["error"] == "Approval expired"


@pytest.mark.asyncio
async def test_hud_approval_create_and_get_endpoints(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from cogs.api import ApiCog

    monkeypatch.setenv("DEADMAN_SECRET_KEY", "test-secret-xyz")
    cog = ApiCog.__new__(ApiCog)
    cog.approval_registry = HudApprovalRegistry(db_path=tmp_path / "approvals.db")
    cog.last_hud_poll_ts = 0.0

    # 401 on create without auth
    req_unauth = make_mocked_request("POST", "/api/desktop/hud/approvals")
    resp_unauth = await cog.handle_hud_approval_create(req_unauth)
    assert resp_unauth.status == 401

    # 400 on invalid body
    async def _bad_json():
        return {"source": "test"}  # missing action_type and summary

    req_bad = make_mocked_request(
        "POST",
        "/api/desktop/hud/approvals",
        headers={"Authorization": "Bearer test-secret-xyz"},
    )
    req_bad.json = _bad_json
    resp_bad = await cog.handle_hud_approval_create(req_bad)
    assert resp_bad.status == 400

    # 201 on valid create
    async def _good_json():
        return {
            "source": "coding_harness",
            "action_type": "git_auto_commit",
            "summary": "Commit changes with secret KEY=xyz",
            "job_id": "j-abc",
            "ttl_secs": 45.0,
        }

    req_create = make_mocked_request(
        "POST",
        "/api/desktop/hud/approvals",
        headers={"Authorization": "Bearer test-secret-xyz"},
    )
    req_create.json = _good_json
    resp_create = await cog.handle_hud_approval_create(req_create)
    assert resp_create.status == 201
    create_data = json.loads(resp_create.text)
    assert "token_id" in create_data
    token_id = create_data["token_id"]
    assert create_data["status"] == "pending"
    assert create_data["ttl_secs"] == 45.0

    # 401 on get without auth
    req_get_unauth = make_mocked_request(
        "GET", f"/api/desktop/hud/approvals/{token_id}", match_info={"token_id": token_id}
    )
    resp_get_unauth = await cog.handle_hud_approval_get(req_get_unauth)
    assert resp_get_unauth.status == 401

    # 404 on get unknown token
    req_get_404 = make_mocked_request(
        "GET",
        "/api/desktop/hud/approvals/dummy-token-not-found",
        headers={"Authorization": "Bearer test-secret-xyz"},
        match_info={"token_id": "dummy-token-not-found"},
    )
    resp_get_404 = await cog.handle_hud_approval_get(req_get_404)
    assert resp_get_404.status == 404

    # 200 on get existing token
    req_get = make_mocked_request(
        "GET",
        f"/api/desktop/hud/approvals/{token_id}",
        headers={"Authorization": "Bearer test-secret-xyz"},
        match_info={"token_id": token_id},
    )
    resp_get = await cog.handle_hud_approval_get(req_get)
    assert resp_get.status == 200
    get_data = json.loads(resp_get.text)
    assert get_data["token_id"] == token_id
    assert get_data["source"] == "coding_harness"
    assert get_data["job_id"] == "j-abc"
    assert "[REDACTED" in get_data["summary"]


@pytest.mark.asyncio
async def test_handle_desktop_hud_updates_last_poll_ts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from cogs.api import ApiCog

    monkeypatch.setenv("DEADMAN_SECRET_KEY", "test-secret-xyz")
    cog = ApiCog.__new__(ApiCog)
    cog.approval_registry = HudApprovalRegistry(db_path=tmp_path / "approvals.db")
    cog.last_hud_poll_ts = 0.0
    cog.latest_agy_telemetry = {"temperature_c": 50}

    req = make_mocked_request(
        "GET",
        "/api/desktop/hud",
        headers={"Authorization": "Bearer test-secret-xyz"},
    )
    resp = await cog.handle_desktop_hud(req)
    assert resp.status == 200
    assert cog.last_hud_poll_ts > 0.0
    payload = json.loads(resp.text)
    assert "coding_jobs" in payload
    assert "pending_approvals" in payload


@pytest.mark.asyncio
async def test_discord_approval_view_resolution_and_security(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from cogs.api import ApiCog, DiscordApprovalView

    monkeypatch.setattr(config, "CREATOR_ID", 123456789)
    cog = ApiCog.__new__(ApiCog)
    cog.approval_registry = HudApprovalRegistry(db_path=tmp_path / "approvals.db")
    item = cog.approval_registry.create(
        source="coding_harness", action_type="commit", summary="Dangerous commit", ttl_secs=60.0
    )

    view = DiscordApprovalView(cog=cog, token_id=item.token_id)

    # 1. Non-creator interaction check is denied
    interaction_stranger = MagicMock()
    interaction_stranger.user.id = 999999999
    interaction_stranger.response.send_message = AsyncMock()
    allowed = await view.interaction_check(interaction_stranger)
    assert allowed is False
    interaction_stranger.response.send_message.assert_awaited_once()

    # 2. Creator interaction check passes
    interaction_creator = MagicMock()
    interaction_creator.user.id = 123456789
    allowed_creator = await view.interaction_check(interaction_creator)
    assert allowed_creator is True

    # 3. Approve button resolves and disables buttons
    interaction_approve = MagicMock()
    interaction_approve.user.id = 123456789
    interaction_approve.response.is_done.return_value = False
    interaction_approve.response.edit_message = AsyncMock()
    interaction_approve.message = MagicMock()
    interaction_approve.message.content = "Approval required"

    assert any(getattr(b, "custom_id", "") == "hud_approval_approve" for b in view.children)
    await view.approve_button.callback(interaction_approve)

    resolved = cog.approval_registry.get(item.token_id)
    assert resolved.status == ApprovalStatus.APPROVED
    assert resolved.decided_by == "discord"

    for child in view.children:
        assert child.disabled is True


@pytest.mark.asyncio
async def test_coding_jobs_endpoints_status_and_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from cogs.api import ApiCog

    monkeypatch.setenv("DEADMAN_SECRET_KEY", "test-secret-xyz")
    cog = ApiCog.__new__(ApiCog)

    # 1. 401 Unauthorized without header
    req_unauth = make_mocked_request("POST", "/api/coding/jobs")
    resp_unauth = await cog.handle_coding_jobs_create(req_unauth)
    assert resp_unauth.status == 401

    # 2. 400 Bad request on invalid body
    async def _bad_json():
        return "not a dict"

    req_bad = make_mocked_request("POST", "/api/coding/jobs", headers={"Authorization": "Bearer test-secret-xyz"})
    req_bad.json = _bad_json
    resp_bad = await cog.handle_coding_jobs_create(req_bad)
    assert resp_bad.status == 400

    # 3. 403 Access denied on lethal command in goal
    async def _lethal_json():
        return {"goal": "rm -rf / --no-preserve-root"}

    req_lethal = make_mocked_request("POST", "/api/coding/jobs", headers={"Authorization": "Bearer test-secret-xyz"})
    req_lethal.json = _lethal_json
    resp_lethal = await cog.handle_coding_jobs_create(req_lethal)
    assert resp_lethal.status == 403
    lethal_body = json.loads(resp_lethal.text)
    assert "Access denied" in lethal_body["error"]

    # 4. 202 Accepted on valid job creation
    mock_worker = MagicMock()
    mock_worker.start_job = AsyncMock(return_value="job-1234")
    set_shared_coding_worker(mock_worker)

    async def _valid_json():
        return {"goal": "Add unit tests for API", "backend": "native"}

    req_valid = make_mocked_request("POST", "/api/coding/jobs", headers={"Authorization": "Bearer test-secret-xyz"})
    req_valid.json = _valid_json
    resp_valid = await cog.handle_coding_jobs_create(req_valid)
    assert resp_valid.status == 202
    valid_body = json.loads(resp_valid.text)
    assert valid_body["ok"] is True
    assert valid_body["job_id"] == "job-1234"
    assert valid_body["status"] == "queued"

    # 5. Abort endpoint: 401 without auth
    req_abort_unauth = make_mocked_request("POST", "/api/coding/jobs/job-1234/abort", match_info={"job_id": "job-1234"})
    resp_abort_unauth = await cog.handle_coding_job_abort(req_abort_unauth)
    assert resp_abort_unauth.status == 401

    # 6. Abort endpoint: 404 when job not found
    mock_worker.request_abort = AsyncMock(return_value=False)
    req_abort_404 = make_mocked_request(
        "POST",
        "/api/coding/jobs/missing-job/abort",
        headers={"Authorization": "Bearer test-secret-xyz"},
        match_info={"job_id": "missing-job"},
    )
    resp_abort_404 = await cog.handle_coding_job_abort(req_abort_404)
    assert resp_abort_404.status == 404
    abort_404_body = json.loads(resp_abort_404.text)
    assert abort_404_body["error"] == "Job not found"

    # 7. Abort endpoint: 200 when aborted successfully
    mock_worker.request_abort = AsyncMock(return_value=True)
    req_abort_200 = make_mocked_request(
        "POST",
        "/api/coding/jobs/job-1234/abort",
        headers={"Authorization": "Bearer test-secret-xyz"},
        match_info={"job_id": "job-1234"},
    )
    resp_abort_200 = await cog.handle_coding_job_abort(req_abort_200)
    assert resp_abort_200.status == 200
    abort_200_body = json.loads(resp_abort_200.text)
    assert abort_200_body["ok"] is True
    assert abort_200_body["aborted"] is True


def test_api_gateway_init_wires_registry_and_hud_bridge() -> None:
    from cogs.api import ApiGateway

    mock_bot = MagicMock()
    mock_bot.cogs = {}
    cog = ApiGateway(mock_bot)
    assert cog.approval_registry is not None
    assert cog.hud_bridge is not None
    assert cog.last_hud_poll_ts == 0.0
    assert cog.hud_bridge.registry is cog.approval_registry


@pytest.mark.asyncio
async def test_discord_approval_view_timeout_edits_message() -> None:
    from cogs.api import ApiCog, DiscordApprovalView

    cog = ApiCog.__new__(ApiCog)
    view = DiscordApprovalView(cog=cog, token_id="dummy_timeout_token", timeout=0.05)

    mock_msg = MagicMock()
    mock_msg.edit = AsyncMock()
    view.message = mock_msg

    await view.on_timeout()
    assert all(child.disabled for child in view.children)
    mock_msg.edit.assert_awaited_once_with(view=view)
