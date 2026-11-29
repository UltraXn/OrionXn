"""Mejoras de la revisión de las 10 tareas de Judgment Day AI e iniciativa (2026-11-06).

1. Dedup determinista: usa el rango completo del hallazgo; IntegrityLens ↔ `bug`.
2. `get_local_diff`: rutas no-ASCII de archivos sin seguimiento; con `--base` no mezcla el árbol de trabajo.
3. `sync_oci.is_excluded`: el outbox no atrapa rutas ajenas.
4. Coordinador: tope de presupuesto por subagente; el contexto se arma fuera del event loop.
5. Sueldos: "N years/años" de experiencia no convierte el sueldo en anual.
6. Iniciativa: `heartbeat.evaluate()` corre fuera del event loop.
"""

from __future__ import annotations

import asyncio
import subprocess
import threading
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from reviewer.ai.backends import FakeBackend
from reviewer.ai.diff import parse_diff
from reviewer.ai.review import deduplicate_and_rank_findings
from reviewer.ai.schema import ReviewFinding


def _finding(start, end, category="security", file="m.py"):
    return ReviewFinding(
        id="jd-00000001",
        file=file,
        line_start=start,
        line_end=end,
        severity="major",
        category=category,
        title="t",
        body="b",
        evidence="e",
        confidence=0.9,
        source="llm",
    )


# 1 ---------------------------------------------------------------------------------------------------
def test_dedup_uses_the_whole_finding_range():
    det = [{"lens": "SecLens", "file": "m.py", "line": 20, "message": "secreto"}]
    assert deduplicate_and_rank_findings([_finding(10, 30)], det) == []


def test_dedup_maps_integritylens_to_bug():
    det = [{"lens": "IntegrityLens", "file": "m.py", "line": 5, "message": "SyntaxError"}]
    assert deduplicate_and_rank_findings([_finding(5, 5, category="bug")], det) == []


def test_dedup_edge_incompatible_category_is_kept():
    det = [{"lens": "IntegrityLens", "file": "m.py", "line": 5, "message": "SyntaxError"}]
    assert len(deduplicate_and_rank_findings([_finding(5, 5, category="security")], det)) == 1


# 2 ---------------------------------------------------------------------------------------------------
def _git_repo(tmp_path: Path) -> Path:
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init")
    return tmp_path


def test_local_diff_includes_untracked_non_ascii_names(tmp_path):
    from reviewer.ai.runner import get_local_diff

    repo = _git_repo(tmp_path)
    (repo / "café.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "plain.py").write_text("y = 2\n", encoding="utf-8")
    paths = sorted(f.path for f in parse_diff(get_local_diff(repo_root=repo)))
    assert paths == ["café.py", "plain.py"]


def test_local_diff_with_base_reviews_only_commits(tmp_path):
    from reviewer.ai.runner import get_local_diff

    repo = _git_repo(tmp_path)
    (repo / "untracked.py").write_text("z = 3\n", encoding="utf-8")
    assert parse_diff(get_local_diff(base="HEAD", repo_root=repo)) == []


# 4 ---------------------------------------------------------------------------------------------------
def _module_repo(tmp_path: Path, sizes: dict[str, int]) -> str:
    diff = ""
    for name, n in sizes.items():
        rel = f"pkg/{name}"
        (tmp_path / "pkg").mkdir(exist_ok=True)
        lines = [f"value_{name[0]}_{i} = {i}" for i in range(n)]
        (tmp_path / rel).write_text("\n".join(lines) + "\n", encoding="utf-8")
        diff += f"diff --git a/{rel} b/{rel}\nnew file mode 100644\n--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1,{n} @@\n"
        diff += "".join(f"+{ln}\n" for ln in lines)
    return diff


@pytest.mark.asyncio
async def test_coordinator_enforces_budget_per_subagent(tmp_path):
    from reviewer.ai.coordinator import ReviewCoordinator

    diff = _module_repo(tmp_path, {"a.py": 400, "b.py": 300, "c.py": 200})
    backend = FakeBackend()
    coordinator = ReviewCoordinator(repo_root=tmp_path, max_tokens_budget=1500)
    res = await coordinator.review_diff(diff, backend=backend, verify_skeptical=False)

    # Se revisa primero el archivo con más líneas nuevas; el resto excede el tope del subagente.
    assert sorted(res.unreviewed_files) == ["pkg/b.py", "pkg/c.py"]
    review_prompts = [p for p in backend.prompts if "HUNKS DEL DIFF" in p]
    assert len(review_prompts) == 1 and "pkg/a.py" in review_prompts[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("big", [False, True])
async def test_context_is_built_off_the_event_loop(tmp_path, monkeypatch, big):
    from reviewer.ai import context
    from reviewer.ai.coordinator import ReviewCoordinator

    diff = _module_repo(tmp_path, {"a.py": 50})
    threads = []
    original = context.ContextBuilder.build_file_context

    def spy(self, *args, **kwargs):
        threads.append(threading.current_thread() is threading.main_thread())
        return original(self, *args, **kwargs)

    monkeypatch.setattr(context.ContextBuilder, "build_file_context", spy)
    budget = 10 if big else 100_000  # big=True fuerza el camino de subagentes
    await ReviewCoordinator(repo_root=tmp_path, max_tokens_budget=budget).review_diff(
        diff, backend=FakeBackend(), verify_skeptical=False
    )
    assert threads == [False], "build_file_context bloquearía el event loop"


# 5 ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["10+ years exp, USD 5000", "5 años de experiencia, USD 4,000"])
def test_experience_years_do_not_make_salary_yearly(text):
    from careers.sources import _parse_salary_text

    assert _parse_salary_text(text)[3] != "year"


@pytest.mark.parametrize(
    "text", ["USD 90k-120k/year", "$100,000 per year", "USD 60,000 al año", "USD 70,000 annual", "$80,000 a year"]
)
def test_explicit_yearly_salaries_stay_yearly(text):
    from careers.sources import _parse_salary_text

    assert _parse_salary_text(text)[3] == "year"


# 6 ---------------------------------------------------------------------------------------------------
def test_initiative_runs_heartbeat_off_the_event_loop(tmp_path):
    from initiative.engine import Initiative, Settings
    from initiative.heartbeat import HeartbeatResult
    from initiative.store import InitiativeStore

    seen = []

    def evaluate():
        seen.append(threading.current_thread() is threading.main_thread())
        return HeartbeatResult(status="HEARTBEAT_OK", salience=0)

    hb = MagicMock()
    hb.evaluate.side_effect = evaluate

    async def send(text):
        return True

    ini = Initiative(
        send,
        store=InitiativeStore(tmp_path / "ini.db"),
        creator_id=1,
        settings=Settings(quiet=(23, 8)),
        heartbeat_engine=hb,
        curiosity_worker=MagicMock(),
    )
    asyncio.run(ini.tick(datetime(2026, 11, 6, 15, 0)))
    assert seen == [False], "heartbeat.evaluate() bloquearía el event loop del bot"
