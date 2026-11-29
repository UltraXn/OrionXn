"""Tests para el coordinador de subagentes por módulo (§9.1 y fila F6b del §11 de docs/judgment_day_ai_design.md).

Prueba:
1. Agrupación por módulo cuando el diff excede el presupuesto normal (100 k tokens).
2. Partición de un diff sintético de ~300 k tokens en 3 grupos concurrentes.
3. Deduplicación cruzada de problemas entre distintos grupos de subagentes.
4. Tope duro de máx 6 subagentes (~600 k tokens):
   - Prioriza rutas críticas en `.judgment.yaml` y archivos con más líneas añadidas.
   - Los archivos excedentes se registran en `unreviewed_files` sin pedir confirmación.
5. Unificación en un solo Walkthrough con la lista de archivos no revisados.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from reviewer.ai.backends import FakeBackend
from reviewer.ai.coordinator import (
    ReviewCoordinator,
    estimate_tokens,
    group_files_by_module,
)
from reviewer.ai.diff import parse_diff
from reviewer.ai.rules import JudgmentRules


def _make_fake_file_diff(
    path: str,
    added_lines_count: int = 10,
    content_multiplier: int = 1,
    first_line: str = "line_0 = compute(0)",
) -> str:
    """Genera un fragmento de diff con volumen de caracteres controlado."""
    lines_list = [f"+    {first_line}"]
    lines_list.extend(f"+    line_{i} = compute({i})" for i in range(1, added_lines_count))
    lines = "\n".join(lines_list)
    if content_multiplier > 1:
        extra = "\n".join(f"+    # padding_{j} " + "x" * 200 for j in range(content_multiplier))
        lines = lines + "\n" + extra

    total_lines = added_lines_count + (content_multiplier if content_multiplier > 1 else 0)
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1,1 +1,{total_lines} @@\n{lines}\n"


def test_estimate_tokens_simple():
    """Calcula la estimación de tokens basada en chars // 4."""
    text = "a" * 400
    assert estimate_tokens(text) == 100


def test_group_files_by_module():
    """Agrupa archivos por módulo/paquete de primer nivel."""
    diff_text = (
        _make_fake_file_diff("cogs/deals.py")
        + _make_fake_file_diff("cogs/voice.py")
        + _make_fake_file_diff("navigator/sirius.py")
        + _make_fake_file_diff("memory_engine.py")
    )
    file_diffs = parse_diff(diff_text)
    groups = group_files_by_module(file_diffs)

    # Debe haber 3 grupos: cogs, navigator y root
    assert "cogs" in groups
    assert "navigator" in groups
    assert "root" in groups
    assert len(groups["cogs"]) == 2
    assert len(groups["navigator"]) == 1
    assert len(groups["root"]) == 1


@pytest.mark.asyncio
async def test_coordinator_300k_diff_splits_into_groups(tmp_path: Path):
    """Diff sintético de ~300 k tokens (>100 k) se particiona en 3 grupos independientes."""
    repo_dir = tmp_path / "repo_coord"
    repo_dir.mkdir()

    # Creamos 3 módulos grandes (~100k tokens / 400k caracteres cada uno)
    diff_cogs = _make_fake_file_diff("cogs/voice.py", added_lines_count=20, content_multiplier=600)
    diff_nav = _make_fake_file_diff("navigator/sirius.py", added_lines_count=20, content_multiplier=600)
    diff_careers = _make_fake_file_diff("careers/linkedin.py", added_lines_count=20, content_multiplier=600)

    full_diff = diff_cogs + diff_nav + diff_careers

    for p in ("cogs/voice.py", "navigator/sirius.py", "careers/linkedin.py"):
        f = repo_dir / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("    line_0 = compute(0)\n", encoding="utf-8")

    # FakeBackend que simula respuestas para cada grupo
    finding_cogs = {
        "id": "jd-cogs-1",
        "file": "cogs/voice.py",
        "line_start": 1,
        "line_end": 1,
        "severity": "major",
        "category": "bug",
        "title": "Bug en voice",
        "body": "Detalle voice",
        "evidence": "line_0 = compute(0)",
        "confidence": 0.9,
        "source": "reviewer/ai",
    }
    fake_backend = FakeBackend(
        responses={
            "cogs/voice.py": [
                json.dumps([finding_cogs]),
                json.dumps({"status": "confirmed", "reason": "ok"}),
            ],
            "Walkthrough": json.dumps(
                {"summary": "Revisión multi-módulo", "file_changes": [], "risk": "medio", "estimated_effort": "3/5"}
            ),
        }
    )

    coordinator = ReviewCoordinator(
        repo_root=repo_dir,
        max_tokens_budget=100_000,
        max_subagents=6,
    )

    res = await coordinator.review_diff(full_diff, backend=fake_backend, verify_skeptical=True)

    assert res.walkthrough is not None
    assert len(res.findings) == 1
    assert re.fullmatch(r"jd-[0-9a-f]{8}", res.findings[0].id)  # el id lo asigna el sistema
    assert res.walkthrough.unreviewed_files == []


@pytest.mark.asyncio
async def test_coordinator_cross_group_deduplication(tmp_path: Path):
    """Deduplica hallazgos cruzados emitidos por distintos grupos sobre el mismo problema."""
    repo_dir = tmp_path / "repo_dedup"
    repo_dir.mkdir()

    f1 = repo_dir / "cogs" / "voice.py"
    f1.parent.mkdir(parents=True, exist_ok=True)
    f1.write_text("    token = 123\n", encoding="utf-8")

    f2 = repo_dir / "navigator" / "bridge.py"
    f2.parent.mkdir(parents=True, exist_ok=True)
    f2.write_text("    token = 123\n", encoding="utf-8")

    diff_text = _make_fake_file_diff("cogs/voice.py", 5, 500, first_line="token = 123") + _make_fake_file_diff(
        "navigator/bridge.py", 5, 500, first_line="token = 123"
    )

    finding1 = {
        "id": "jd-shared-1",
        "file": "cogs/voice.py",
        "line_start": 1,
        "line_end": 1,
        "severity": "major",
        "category": "contract",
        "title": "Ruptura de contrato en bridge",
        "body": "Ambos módulos rompen contrato",
        "evidence": "token = 123",
        "confidence": 0.95,
        "source": "reviewer/ai",
    }
    # Mismo id o hallazgo cruzado idéntico sobre el segundo módulo
    finding2 = dict(finding1)
    finding2["file"] = "navigator/bridge.py"

    fake_backend = FakeBackend(
        responses={
            "cogs/voice.py": [
                json.dumps([finding1]),
                json.dumps({"status": "confirmed", "reason": "ok"}),
            ],
            "navigator/bridge.py": [
                json.dumps([finding2]),
                json.dumps({"status": "confirmed", "reason": "ok"}),
            ],
            "Walkthrough": json.dumps(
                {"summary": "Contrato", "file_changes": [], "risk": "medio", "estimated_effort": "2/5"}
            ),
        }
    )

    coordinator = ReviewCoordinator(repo_root=repo_dir, max_tokens_budget=50_000)
    res = await coordinator.review_diff(diff_text, backend=fake_backend, verify_skeptical=True)

    # Debe quedar deduplicado a 1 solo hallazgo
    assert len(res.findings) == 1
    assert re.fullmatch(r"jd-[0-9a-f]{8}", res.findings[0].id)  # el id lo asigna el sistema


@pytest.mark.asyncio
async def test_coordinator_hard_cap_6_subagents_and_unreviewed_list(tmp_path: Path):
    """Con >6 módulos (~600 k tokens), aplica tope duro de 6 y lista archivos no revisados."""
    repo_dir = tmp_path / "repo_cap"
    repo_dir.mkdir()

    rules = JudgmentRules(
        path_instructions=[{"path": "critical_module/**", "instructions": "Modulo crítico prioritario"}]
    )

    # Crear 8 módulos con alto volumen
    diffs = []
    for i in range(1, 9):
        mod_name = "critical_module" if i == 1 else f"module_{i}"
        path = f"{mod_name}/file_{i}.py"
        f = repo_dir / mod_name / f"file_{i}.py"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x = 1\n", encoding="utf-8")
        # El módulo 1 tiene ruta crítica, el módulo 2 tiene 50 líneas, los demás 10
        lines_count = 50 if i == 2 else 10
        diffs.append(_make_fake_file_diff(path, added_lines_count=lines_count, content_multiplier=600))

    full_diff = "".join(diffs)

    fake_backend = FakeBackend(responses=["[]"] * 10)

    coordinator = ReviewCoordinator(
        repo_root=repo_dir,
        rules=rules,
        max_tokens_budget=50_000,
        max_subagents=6,
    )

    res = await coordinator.review_diff(full_diff, backend=fake_backend, verify_skeptical=False)

    # Máximo 6 subagentes revisados; 2 módulos deben quedar en unreviewed_files
    assert len(res.walkthrough.unreviewed_files) == 2
    # El módulo crítico NO debe estar en unreviewed_files (se prioriza)
    assert not any("critical_module" in u for u in res.walkthrough.unreviewed_files)
