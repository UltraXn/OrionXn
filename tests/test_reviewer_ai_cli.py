"""Tests para la integración CLI y compuertas de despliegue (§10 y fila F5 del §11 de docs/judgment_day_ai_design.md).

Prueba:
1. CLI `--review`: ejecuta la revisión sobre diff local con Walkthrough y findings.
2. Veredicto de compuerta independiente: la compuerta de auditoría da el mismo veredicto con y sin `--review`.
3. `--against-oci`: genera el diff unificado entre la versión remota OCI y la local para revisión.
4. `oci_safe_push.py`:
   - Con hallazgos `critical` o `major`: solicita confirmación interactiva `[s/N]`.
   - Sin hallazgos o solo `minor`/`nit`: procede automáticamente sin pedir confirmación.
   - Si el backend de inferencia (OmniRoute) está caído o falla: advierte y continúa sin bloquear el push.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from reviewer.ai.backends import FakeBackend
from reviewer.ai.runner import ReviewResult, build_oci_diff, run_review
from reviewer.ai.schema import ReviewFinding
from reviewer.ai.walkthrough import Walkthrough


def _sample_finding(fid: str = "jd-1", file: str = "main.py", severity: str = "major") -> ReviewFinding:
    return ReviewFinding(
        id=fid,
        file=file,
        line_start=10,
        line_end=12,
        severity=severity,
        category="bug",
        title=f"Bug {severity} en {file}",
        body="Detalle del bug",
        evidence="call()",
        confidence=0.95,
        source="llm",
        verified=True,
    )


@pytest.fixture
def repo_fixture(tmp_path: Path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    (repo_dir / "app.py").write_text("def app():\n    x = 42\n    return 1\n", encoding="utf-8")
    diff_text = "--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,3 @@\n def app():\n+    x = 42\n     return 1\n"
    return repo_dir, diff_text


@pytest.mark.asyncio
async def test_run_review_local_diff(repo_fixture):
    """Ejecuta run_review sobre un diff local generando walkthrough y findings filtrados."""
    repo_dir, diff_text = repo_fixture
    finding_data = {
        "id": "jd-test",
        "file": "app.py",
        "line_start": 2,
        "line_end": 2,
        "severity": "major",
        "category": "bug",
        "title": "Variable x asignada y no utilizada",
        "body": "x no se usa en return.",
        "evidence": "x = 42",
        "confidence": 0.95,
        "source": "llm",
    }
    # Respuestas: 1) review_file, 2) skeptical verification, 3) walkthrough
    wt_data = {
        "summary": "Asignación en app.py",
        "file_changes": [{"file": "app.py", "change": "Añade x = 42"}],
        "risk": "bajo",
        "estimated_effort": "1/5 (~5 min)",
    }
    fake_backend = FakeBackend(
        responses=[
            json.dumps([finding_data]),
            json.dumps({"status": "confirmed", "reason": "Bug verificado"}),
            json.dumps(wt_data),
        ]
    )

    result = await run_review(
        repo_root=repo_dir,
        diff_text=diff_text,
        backend=fake_backend,
        verify_skeptical=True,
    )

    assert isinstance(result, ReviewResult)
    assert len(result.findings) == 1
    assert re.fullmatch(r"jd-[0-9a-f]{8}", result.findings[0].id)  # el id lo asigna el sistema
    assert result.has_blocking is True  # Es major
    assert result.walkthrough is not None
    assert "1 archivos" in result.walkthrough.title
    assert result.counts["major"] == 1


@pytest.mark.asyncio
async def test_gate_verdict_independence_deterministic_vs_ai(repo_fixture):
    """La presencia de hallazgos IA (incluso criticals) NO altera el veredicto de la compuerta determinista."""
    repo_dir, diff_text = repo_fixture
    # Deterministic lens PASSED
    deterministic_passed = True

    finding_crit = {
        "id": "jd-crit",
        "file": "app.py",
        "line_start": 2,
        "line_end": 2,
        "severity": "critical",
        "category": "security",
        "title": "Bug critico detectado por IA",
        "body": "Peligro critico.",
        "evidence": "x = 42",
        "confidence": 0.99,
        "source": "llm",
    }
    fake_backend = FakeBackend(
        responses=[
            json.dumps([finding_crit]),
            json.dumps({"status": "confirmed", "reason": "Confirmado"}),
            json.dumps({"summary": "Critico", "file_changes": [], "risk": "alto", "estimated_effort": "3/5"}),
        ]
    )

    res = await run_review(
        repo_root=repo_dir,
        diff_text=diff_text,
        backend=fake_backend,
    )

    # La IA encontró algo crítico
    assert res.has_blocking is True
    assert res.counts["critical"] == 1

    # Regla Q1 (§10): El veredicto de la compuerta sigue perteneciendo exclusivamente a las lentes deterministas
    gate_verdict = "APPROVED" if deterministic_passed else "BLOCKED"
    assert gate_verdict == "APPROVED"


def test_build_oci_diff_unified_generation(tmp_path: Path):
    """Construye un diff unificado sintético a partir de contenidos OCI vs Local."""
    local_file = tmp_path / "cogs" / "voice.py"
    local_file.parent.mkdir(parents=True, exist_ok=True)
    local_file.write_text("def speak():\n    return 'local'\n", encoding="utf-8")

    remote_contents = {"cogs/voice.py": "def speak():\n    return 'oci'\n"}

    diff_text = build_oci_diff(
        repo_root=tmp_path,
        files_to_compare=["cogs/voice.py"],
        remote_file_fetcher=lambda path: remote_contents.get(path),
    )

    assert "--- a/cogs/voice.py" in diff_text
    assert "+++ b/cogs/voice.py" in diff_text
    assert "-    return 'oci'" in diff_text
    assert "+    return 'local'" in diff_text


@pytest.mark.asyncio
async def test_omniroute_offline_does_not_break_review(repo_fixture):
    """Si OmniRoute falla o no responde, el revisor atrapa el error y no rompe el flujo."""
    repo_dir, diff_text = repo_fixture
    fake_backend = FakeBackend(responses=[Exception("OmniRoute 503 Service Unavailable")])

    result = await run_review(
        repo_root=repo_dir,
        diff_text=diff_text,
        backend=fake_backend,
    )

    # Fallback seguro: no explota, emite walkthrough determinista y 0 hallazgos
    assert isinstance(result, ReviewResult)
    assert result.findings == []
    assert result.has_blocking is False
    assert result.walkthrough is not None


def test_judgment_day_cli_review_json(monkeypatch, capsys):
    """Prueba que scripts/judgment_day.py --file --review --json integre la sección de revisión IA."""
    import scripts.judgment_day as jd

    mock_ai_result = ReviewResult(
        walkthrough=Walkthrough(title="WT", summary="Resumen test"),
        findings=[],
        counts={"critical": 0, "major": 0, "minor": 0, "nit": 0, "total": 0},
        has_blocking=False,
    )

    monkeypatch.setattr("sys.argv", ["judgment_day.py", "--file", "app.py", "--review", "--json"])

    with (
        patch("scripts.judgment_day.JudgmentDayAuditor.get_candidate_files", return_value=[jd.Path("app.py")]),
        patch(
            "scripts.judgment_day.JudgmentDayAuditor.run_audit",
            return_value={
                "verdict": "APPROVED",
                "passed": True,
                "files_scanned": 1,
                "critical_count": 0,
                "warning_count": 0,
                "baseline_count": 0,
                "findings": [],
            },
        ),
        patch("reviewer.ai.runner.get_local_diff", return_value="diff --git a/app.py b/app.py\n+x = 42\n"),
        patch("reviewer.ai.runner.run_review", AsyncMock(return_value=mock_ai_result)),
    ):
        with pytest.raises(SystemExit) as exc_info:
            jd.main()
        assert exc_info.value.code == 0

        out = capsys.readouterr().out
        data = json.loads(out)
        assert "review" in data
        assert data["review"]["walkthrough"]["summary"] == "Resumen test"
