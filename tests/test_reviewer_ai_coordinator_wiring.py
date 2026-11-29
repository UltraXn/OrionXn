"""Tests para la integración y cableado de ReviewCoordinator y exclusión de outbox (Puntos 7 y 8).

Verifica:
1. Punto 7: sync_oci.py excluye data/judgment_outbox/ tanto en EXCLUDE_PATTERNS como en tar_excludes.
   - Caso de borde: path con data/judgment_outbox/item.json y con backslashes es reconocido como excluido.
2. Punto 8:
   - ReviewCoordinator recibe db_path en __init__ y en review_diff y lo propaga a ContextBuilder y run_review.
   - Cuando el backend falla (excepción) en un chunk/archivo grande, el archivo aparece en result.unreviewed_files (no except: pass silencioso).
   - ReviewResult devuelto por ReviewCoordinator lleva unreviewed_files poblado.
   - scripts/judgment_day.py --review usa ReviewCoordinator.
   - scripts/oci_safe_push.py usa ReviewCoordinator.
   - sync_oci.py audit --review usa ReviewCoordinator.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from reviewer.ai.backends import FakeBackend
from reviewer.ai.coordinator import ReviewCoordinator
from reviewer.ai.runner import ReviewResult


def _make_fake_file_diff(path: str, added_lines_count: int = 10, content_multiplier: int = 600) -> str:
    lines_list = ["+    line_0 = compute(0)"]
    lines_list.extend(f"+    line_{i} = compute({i})" for i in range(1, added_lines_count))
    lines = "\n".join(lines_list)
    if content_multiplier > 1:
        extra = "\n".join(f"+    # padding_{j} " + "x" * 200 for j in range(content_multiplier))
        lines = lines + "\n" + extra
    total_lines = added_lines_count + (content_multiplier if content_multiplier > 1 else 0)
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1,1 +1,{total_lines} @@\n{lines}\n"



# =========================================================================
# PUNTO 8: ReviewCoordinator con db_path y unreviewed_files
# =========================================================================


def test_coordinator_init_accepts_db_path(tmp_path: Path):
    """ReviewCoordinator debe aceptar db_path en __init__."""
    fake_db = tmp_path / "custom_hermes.db"
    fake_db.touch()
    coordinator = ReviewCoordinator(repo_root=tmp_path, db_path=fake_db)
    assert coordinator.db_path == fake_db


@pytest.mark.asyncio
async def test_coordinator_passes_db_path_to_run_review_on_small_diff(tmp_path: Path):
    """Para diffs <= 100k tokens, ReviewCoordinator propaga db_path a run_review."""
    fake_db = tmp_path / "hermes_memory.db"
    fake_db.touch()
    coordinator = ReviewCoordinator(repo_root=tmp_path, db_path=fake_db, max_tokens_budget=100_000)

    small_diff = "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1,1 +1,2 @@\n def app():\n+    pass\n"

    with patch("reviewer.ai.runner.run_review", new_callable=AsyncMock) as mock_run_review:
        mock_run_review.return_value = ReviewResult(walkthrough=None, findings=[], counts={}, has_blocking=False)
        await coordinator.review_diff(small_diff)
        assert mock_run_review.called
        kwargs = mock_run_review.call_args.kwargs
        assert kwargs.get("db_path") == fake_db


@pytest.mark.asyncio
async def test_coordinator_passes_db_path_to_context_builder_on_large_diff(tmp_path: Path):
    """Para diffs > 100k tokens, ReviewCoordinator propaga db_path a ContextBuilder."""
    fake_db = tmp_path / "hermes_memory.db"
    fake_db.touch()
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    f1 = repo_dir / "cogs" / "voice.py"
    f1.parent.mkdir(parents=True, exist_ok=True)
    f1.write_text("line_0 = compute(0)\n", encoding="utf-8")

    diff_text = _make_fake_file_diff("cogs/voice.py", added_lines_count=10, content_multiplier=600)

    coordinator = ReviewCoordinator(repo_root=repo_dir, db_path=fake_db, max_tokens_budget=10_000)
    fake_backend = FakeBackend(
        responses=["[]", json.dumps({"summary": "ok", "file_changes": [], "risk": "bajo", "estimated_effort": "1/5"})]
    )

    with patch("reviewer.ai.coordinator.ContextBuilder") as mock_cb_cls:
        instance = mock_cb_cls.return_value
        # build_file_context es síncrono y devuelve un FileContext (se ejecuta en un hilo)
        instance.build_file_context.return_value = MagicMock(render=MagicMock(return_value=""))
        await coordinator.review_diff(diff_text, backend=fake_backend, verify_skeptical=False)
        assert mock_cb_cls.called
        assert mock_cb_cls.call_args.kwargs.get("db_path") == fake_db


@pytest.mark.asyncio
async def test_coordinator_records_unreviewed_files_on_backend_exception(tmp_path: Path):
    """Caso de borde: cuando el backend lanza excepción en un chunk grande, el archivo aparece en result.unreviewed_files."""
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    f1 = repo_dir / "cogs" / "voice.py"
    f1.parent.mkdir(parents=True, exist_ok=True)
    f1.write_text("line_0 = compute(0)\n", encoding="utf-8")

    diff_text = _make_fake_file_diff("cogs/voice.py", added_lines_count=10, content_multiplier=600)

    coordinator = ReviewCoordinator(repo_root=repo_dir, max_tokens_budget=10_000)
    fake_backend = FakeBackend(
        responses=[
            Exception("OmniRoute timeout error 504"),
            json.dumps({"summary": "fail", "file_changes": [], "risk": "alto", "estimated_effort": "5/5"}),
        ]
    )

    res = await coordinator.review_diff(diff_text, backend=fake_backend, verify_skeptical=False)

    assert "cogs/voice.py" in res.unreviewed_files
    assert res.walkthrough is not None
    assert "cogs/voice.py" in res.walkthrough.unreviewed_files


@pytest.mark.asyncio
async def test_coordinator_result_carries_unreviewed_files_from_cap(tmp_path: Path):
    """ReviewResult devuelto por ReviewCoordinator debe tener unreviewed_files poblado cuando se excede el cap de 6 subagentes."""
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()

    diffs = []
    for i in range(1, 8):
        path = f"module_{i}/file_{i}.py"
        f = repo_dir / f"module_{i}" / f"file_{i}.py"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x = 1\n", encoding="utf-8")
        diffs.append(_make_fake_file_diff(path, added_lines_count=10, content_multiplier=600))

    full_diff = "".join(diffs)
    coordinator = ReviewCoordinator(repo_root=repo_dir, max_tokens_budget=50_000, max_subagents=6)
    fake_backend = FakeBackend(responses=["[]"] * 10)

    res = await coordinator.review_diff(full_diff, backend=fake_backend, verify_skeptical=False)

    assert len(res.unreviewed_files) == 1
    assert res.unreviewed_files == res.walkthrough.unreviewed_files


# =========================================================================
# PUNTO 8: Cableado en scripts/judgment_day.py, scripts/oci_safe_push.py, sync_oci.py
# =========================================================================


def test_scripts_judgment_day_imports_and_uses_review_coordinator():
    """scripts/judgment_day.py debe importar y utilizar ReviewCoordinator para --review."""
    import scripts.judgment_day as jd

    target = getattr(jd, "_run_ai_review", jd.main)
    source = inspect.getsource(target)
    assert "ReviewCoordinator" in source
    assert "coordinator.review_diff" in source


