"""Tests para el generador de Walkthrough (§7 de docs/judgment_day_ai_design.md).

Prueba:
1. Generación de Walkthrough con ReviewBackend (resumen del cambio, tabla por archivo, riesgo, esfuerzo).
2. Fallback determinista cuando el backend falla o no está disponible.
3. Conteo correcto de líneas añadidas/borradas y archivos no revisados (§9.1).
4. Casos de borde: diffs vacíos, archivos binarios y sin comentarios.
"""

from __future__ import annotations

import json

import pytest

from reviewer.ai.backends import FakeBackend
from reviewer.ai.diff import parse_diff
from reviewer.ai.schema import ReviewFinding
from reviewer.ai.walkthrough import Walkthrough, generate_walkthrough


def _sample_diff() -> str:
    return (
        "diff --git a/cogs/deals.py b/cogs/deals.py\n"
        "--- a/cogs/deals.py\n"
        "+++ b/cogs/deals.py\n"
        "@@ -10,3 +10,4 @@\n"
        "-def old_calc(): pass\n"
        "+def new_calc():\n"
        "+    return 42\n"
        "diff --git a/deals/specs.py b/deals/specs.py\n"
        "--- a/deals/specs.py\n"
        "+++ b/deals/specs.py\n"
        "@@ -1,2 +1,3 @@\n"
        "+# comment\n"
    )


def _sample_finding(fid: str, file: str, severity: str = "major") -> ReviewFinding:
    return ReviewFinding(
        id=fid,
        file=file,
        line_start=11,
        line_end=12,
        severity=severity,
        category="bug",
        title=f"Bug en {file}",
        body="Detalle del bug",
        evidence="def new_calc():",
        confidence=0.9,
        source="llm",
    )


@pytest.mark.asyncio
async def test_generate_walkthrough_with_backend():
    """El backend devuelve el resumen estructurado en JSON y se parsea correctamente."""
    file_diffs = parse_diff(_sample_diff())
    findings = [_sample_finding("jd-1", "cogs/deals.py", severity="major")]

    backend_resp = {
        "summary": "Separa el escáner de arbitraje y añade soporte para nuevas especificaciones.",
        "file_changes": [
            {"file": "cogs/deals.py", "change": "Separa el cálculo en new_calc"},
            {"file": "deals/specs.py", "change": "Añade documentación de especificaciones"},
        ],
        "risk": "medio (cambia la lógica de deals)",
        "estimated_effort": "2/5 (~15 min)",
    }
    fake_backend = FakeBackend(responses=[json.dumps(backend_resp)])

    wt = await generate_walkthrough(file_diffs, findings, backend=fake_backend)

    assert isinstance(wt, Walkthrough)
    assert wt.summary == "Separa el escáner de arbitraje y añade soporte para nuevas especificaciones."
    assert len(wt.file_changes) == 2
    assert wt.file_changes[0].file == "cogs/deals.py"
    assert "2 archivos" in wt.title
    assert "+3 / −1" in wt.title
    assert "medio" in wt.risk
    assert wt.estimated_effort == "2/5 (~15 min)"
    assert fake_backend.call_count == 1


@pytest.mark.asyncio
async def test_generate_walkthrough_fallback_when_backend_fails():
    """Si el backend retorna JSON corrupto o excepción, el fallback genera un resumen determinista."""
    file_diffs = parse_diff(_sample_diff())
    findings = [
        _sample_finding("jd-1", "cogs/deals.py", severity="critical"),
        _sample_finding("jd-2", "deals/specs.py", severity="nit"),
    ]

    fake_backend = FakeBackend(responses=["esto no es json"])
    wt = await generate_walkthrough(file_diffs, findings, backend=fake_backend)

    assert isinstance(wt, Walkthrough)
    assert "2 archivos" in wt.title
    assert "+3 / −1" in wt.title
    assert len(wt.file_changes) == 2
    # El riesgo debe ser alto porque hay un critical
    assert "alto" in wt.risk.lower()
    assert wt.summary != ""


@pytest.mark.asyncio
async def test_generate_walkthrough_offline_without_backend():
    """Sin backend, genera walkthrough determinista con estimación de riesgo y esfuerzo."""
    file_diffs = parse_diff(_sample_diff())
    findings = [_sample_finding("jd-1", "cogs/deals.py", severity="minor")]

    wt = await generate_walkthrough(file_diffs, findings, backend=None)

    assert isinstance(wt, Walkthrough)
    assert "2 archivos" in wt.title
    assert "bajo" in wt.risk.lower() or "medio" in wt.risk.lower()


@pytest.mark.asyncio
async def test_generate_walkthrough_unreviewed_files():
    """Registra archivos no revisados cuando se excedió el presupuesto."""
    file_diffs = parse_diff(_sample_diff())
    unreviewed = ["large_data.json", "generated.py"]

    wt = await generate_walkthrough(
        file_diffs,
        findings=[],
        backend=None,
        unreviewed_files=unreviewed,
    )

    assert wt.unreviewed_files == unreviewed
    assert len(wt.unreviewed_files) == 2


@pytest.mark.asyncio
async def test_generate_walkthrough_empty_diff():
    """Manejo de diff vacío sin lanzar excepción."""
    wt = await generate_walkthrough([], findings=[], backend=None)
    assert "0 archivos" in wt.title
    assert wt.file_changes == []
