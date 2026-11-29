import asyncio
from pathlib import Path

import pytest

from hud_approvals import ApprovalStatus, HudApprovalRegistry


def test_create_redacts_secrets_and_enforces_ttl_bounds(tmp_path: Path) -> None:
    reg = HudApprovalRegistry(db_path=tmp_path / "approvals.db")
    item = reg.create(
        source="coding_harness",
        action_type="git_auto_commit",
        summary="Commit with Bearer sk-live-secret999 and DEADMAN_SECRET_KEY=abc123",
        job_id="job-01",
        ttl_secs=120.0,
        now=1000.0,
    )
    assert len(item.token_id) == 36
    assert item.ttl_secs == 60.0
    assert item.expires_at == 1060.0
    assert "sk-live-secret999" not in item.summary
    assert "abc123" not in item.summary
    assert item.status == ApprovalStatus.PENDING
    d = item.to_dict()
    assert d["status"] == "pending"
    assert d["token_id"] == item.token_id
    assert d["job_id"] == "job-01"
    assert d["source"] == "coding_harness"
    assert d["action_type"] == "git_auto_commit"
    assert d["decided_by"] is None
    assert d["decided_at"] is None


def test_first_writer_wins_and_expired_fails_closed(tmp_path: Path) -> None:
    reg = HudApprovalRegistry(db_path=tmp_path / "approvals.db")
    item = reg.create(source="discord", action_type="run_cmd", summary="Restart worker", now=1000.0)

    outcome1, rec1 = reg.resolve(item.token_id, approve=True, decided_by="discord", now=1010.0)
    assert outcome1 == "ok"
    assert rec1 is not None and rec1.status == ApprovalStatus.APPROVED
    assert rec1.decided_by == "discord"
    assert rec1.decided_at == 1010.0

    outcome2, rec2 = reg.resolve(item.token_id, approve=False, decided_by="gpui_hud", now=1010.2)
    assert outcome2 == "conflict"
    assert rec2 is not None and rec2.status == ApprovalStatus.APPROVED
    assert rec2.decided_by == "discord"

    exp_item = reg.create(source="coding_harness", action_type="commit", summary="Late", now=1000.0)
    outcome3, rec3 = reg.resolve(exp_item.token_id, approve=True, decided_by="gpui_hud", now=1060.1)
    assert outcome3 == "expired"
    assert rec3 is not None and rec3.status == ApprovalStatus.EXPIRED


@pytest.mark.asyncio
async def test_wait_for_decision_unblocks_on_resolve_and_expires_fail_closed(tmp_path: Path) -> None:
    reg = HudApprovalRegistry(db_path=tmp_path / "approvals.db", default_ttl_secs=0.25)
    item = reg.create(source="coding_harness", action_type="commit", summary="Fast approve")

    async def _approve_soon() -> None:
        await asyncio.sleep(0.05)
        reg.resolve(item.token_id, approve=True, decided_by="gpui_hud")

    approve_task = asyncio.create_task(_approve_soon())
    status = await reg.wait_for_decision(item.token_id, poll_interval_secs=0.02)
    await approve_task
    assert status == ApprovalStatus.APPROVED

    timeout_item = reg.create(source="coding_harness", action_type="commit", summary="No reply", ttl_secs=0.15)
    expired_status = await reg.wait_for_decision(timeout_item.token_id, poll_interval_secs=0.02)
    assert expired_status == ApprovalStatus.EXPIRED


def test_list_pending_orders_by_created_at_and_filters_expired(tmp_path: Path) -> None:
    reg = HudApprovalRegistry(db_path=tmp_path / "approvals.db")
    item1 = reg.create(source="harness", action_type="commit", summary="Item 1", now=1000.0, ttl_secs=30.0)
    item2 = reg.create(source="harness", action_type="commit", summary="Item 2", now=1005.0, ttl_secs=50.0)
    item3 = reg.create(source="harness", action_type="commit", summary="Item 3", now=1010.0, ttl_secs=10.0)

    # At now=1015.0, item3 (created 1010 + ttl 10 = 1020) is still valid, item1 (1000 + 30 = 1030) is valid, item2 (1005 + 50 = 1055) is valid
    pending = reg.list_pending(now=1015.0)
    assert [p.token_id for p in pending] == [item1.token_id, item2.token_id, item3.token_id]

    # At now=1035.0, item1 and item3 are expired, only item2 remains
    pending_later = reg.list_pending(now=1035.0)
    assert [p.token_id for p in pending_later] == [item2.token_id]


def test_get_marks_expired_on_read(tmp_path: Path) -> None:
    reg = HudApprovalRegistry(db_path=tmp_path / "approvals.db")
    item = reg.create(source="harness", action_type="commit", summary="Expiring", now=1000.0, ttl_secs=10.0)

    active = reg.get(item.token_id, now=1005.0)
    assert active is not None
    assert active.status == ApprovalStatus.PENDING

    expired = reg.get(item.token_id, now=1011.0)
    assert expired is not None
    assert expired.status == ApprovalStatus.EXPIRED

    # Re-reading should reflect expired status in DB
    reread = reg.get(item.token_id, now=1012.0)
    assert reread is not None
    assert reread.status == ApprovalStatus.EXPIRED


def test_resolve_denied(tmp_path: Path) -> None:
    reg = HudApprovalRegistry(db_path=tmp_path / "approvals.db")
    item = reg.create(source="harness", action_type="commit", summary="Reject me", now=1000.0)
    outcome, rec = reg.resolve(item.token_id, approve=False, decided_by="nero", now=1005.0)
    assert outcome == "ok"
    assert rec is not None
    assert rec.status == ApprovalStatus.DENIED
    assert rec.decided_by == "nero"


def test_resolve_and_get_unknown_token(tmp_path: Path) -> None:
    reg = HudApprovalRegistry(db_path=tmp_path / "approvals.db")
    outcome, rec = reg.resolve("nonexistent-token", approve=True, decided_by="nero")
    assert outcome == "not_found"
    assert rec is None

    assert reg.get("nonexistent-token") is None


def test_ttl_lower_bound_clamped(tmp_path: Path) -> None:
    reg = HudApprovalRegistry(db_path=tmp_path / "approvals.db")
    item = reg.create(source="harness", action_type="commit", summary="Tiny TTL", ttl_secs=0.001)
    assert item.ttl_secs == 0.05
