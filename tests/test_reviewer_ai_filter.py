"""Tests para verificación escéptica, deduplicación, ranking y topes (§6.2 y §6.3 de docs/judgment_day_ai_design.md).

Prueba:
1. Verificación escéptica (§6.2): hallazgos critical/major pasan por segunda llamada; 'refuted' se descarta y 'confirmed' se marca verified=True.
2. Los hallazgos minor y nit no pagan verificación escéptica (se confirman automáticamente).
3. Deduplicación contra lentes deterministas (§6.3): no repetir lo que ya reportó una lente.
4. Fusión/descarte de hallazgos solapados en el mismo archivo con la misma categoría.
5. Ranking ponderado (severidad * confianza) y topes: máx 6 por archivo y 25 por revisión.
"""

from __future__ import annotations

import json

import pytest

from reviewer.ai.backends import FakeBackend
from reviewer.ai.review import (
    deduplicate_and_rank_findings,
    verify_skeptical,
)
from reviewer.ai.schema import ReviewFinding


def _make_finding(
    fid: str = "jd-1",
    file: str = "main.py",
    start: int = 10,
    end: int = 12,
    severity: str = "major",
    category: str = "bug",
    confidence: float = 0.9,
    evidence: str = "val = compute()",
) -> ReviewFinding:
    return ReviewFinding(
        id=fid,
        file=file,
        line_start=start,
        line_end=end,
        severity=severity,
        category=category,
        title=f"Bug en {fid}",
        body=f"Descripción para {fid}",
        evidence=evidence,
        confidence=confidence,
        source="llm",
        verified=False,
    )


@pytest.mark.asyncio
async def test_skeptical_verification_confirmed():
    """Hallazgo major recibe 'confirmed': se publica con verified=True."""
    finding = _make_finding(severity="major")
    backend = FakeBackend(responses=[json.dumps({"status": "confirmed", "reason": "Bug real verificado"})])

    result = await verify_skeptical(finding, content="val = compute()\n", backend=backend)
    assert result is True
    assert finding.verified is True
    assert backend.call_count == 1


@pytest.mark.asyncio
async def test_skeptical_verification_refuted():
    """Hallazgo critical recibe 'refuted': se descarta (retorna False)."""
    finding = _make_finding(severity="critical")
    backend = FakeBackend(
        responses=[json.dumps({"status": "refuted", "reason": "El caso ya está cubierto en el handler superior"})]
    )

    result = await verify_skeptical(finding, content="val = compute()\n", backend=backend)
    assert result is False
    assert finding.verified is False
    assert backend.call_count == 1


@pytest.mark.asyncio
async def test_skeptical_verification_skipped_for_minor_and_nit():
    """Hallazgos minor y nit no llaman al backend escéptico (se confirman automáticamente)."""
    finding_minor = _make_finding(severity="minor")
    finding_nit = _make_finding(severity="nit")
    backend = FakeBackend(responses=[])

    res_minor = await verify_skeptical(finding_minor, content="val = compute()\n", backend=backend)
    res_nit = await verify_skeptical(finding_nit, content="val = compute()\n", backend=backend)

    assert res_minor is True
    assert res_nit is True
    assert backend.call_count == 0


def test_deduplication_against_deterministic_findings():
    """No repetir hallazgos en la misma línea/archivo ya descubiertos por lentes deterministas."""
    f_ai = _make_finding(file="cogs/voice.py", start=15, end=15, category="security")
    det_findings = [{"file": "cogs/voice.py", "line": 15, "lens": "SecLens", "message": "SQL Injection"}]

    clean = deduplicate_and_rank_findings([f_ai], deterministic_findings=det_findings)
    assert clean == []


def test_deduplication_of_overlapping_same_category_findings():
    """Dos comentarios solapados en el mismo archivo con la misma categoría se fusionan o descarta el menor."""
    f1 = _make_finding(fid="jd-1", start=10, end=14, severity="major", confidence=0.8, category="bug")
    f2 = _make_finding(fid="jd-2", start=12, end=16, severity="major", confidence=0.95, category="bug")

    clean = deduplicate_and_rank_findings([f1, f2])
    assert len(clean) == 1
    # Debe conservar el de mayor confianza/score
    assert clean[0].id == "jd-2"


def test_ranking_and_file_caps():
    """Ordena por severidad * confianza y aplica tope de máx 6 por archivo."""
    findings = [
        _make_finding(fid=f"jd-{i}", start=i * 2, end=i * 2 + 1, severity="minor", confidence=0.5) for i in range(1, 10)
    ]
    # Inyectar un critical de alta prioridad al final
    findings.append(_make_finding(fid="jd-critical", start=25, end=26, severity="critical", confidence=0.99))

    clean = deduplicate_and_rank_findings(findings, max_per_file=6)
    assert len(clean) == 6
    # El critical debe quedar en la posición 1
    assert clean[0].id == "jd-critical"
    assert clean[0].severity == "critical"


def test_global_review_cap():
    """Aplica tope global de 25 hallazgos por revisión completa."""
    all_findings = [
        _make_finding(
            fid=f"f{file_idx}-{i}",
            file=f"file_{file_idx}.py",
            start=i * 5,
            end=i * 5 + 1,
            severity="minor",
            confidence=0.7,
        )
        for file_idx in range(1, 6)
        for i in range(1, 8)
    ]

    clean = deduplicate_and_rank_findings(all_findings, max_per_file=6, max_per_review=25)
    assert len(clean) <= 25


@pytest.mark.asyncio
async def test_skeptical_verification_edge_cases():
    """Casos de borde para verificación escéptica: markdown wrapping y JSON inválido."""
    finding = _make_finding(severity="critical")

    # 1. Markdown codeblock wrapping
    backend_md = FakeBackend(responses=['```json\n{"status": "confirmed", "reason": "Válido"}\n```'])
    res_md = await verify_skeptical(finding, content="val = compute()\n", backend=backend_md)
    assert res_md is True
    assert finding.verified is True

    # 2. JSON malformado -> no es una refutación: se conserva, marcado como no verificado
    finding_bad = _make_finding(severity="major")
    backend_bad = FakeBackend(responses=["esto no es json"])
    res_bad = await verify_skeptical(finding_bad, content="val = compute()\n", backend=backend_bad)
    assert res_bad is True
    assert finding_bad.verified is False


def test_deduplication_edge_cases():
    """Casos de borde para deduplicación: distintas categorías y tolerancias deterministas."""
    # 1. Distintas categorías en mismas líneas se preservan ambas
    f_sec = _make_finding(fid="sec-1", start=10, end=12, category="security", severity="critical")
    f_bug = _make_finding(fid="bug-1", start=10, end=12, category="bug", severity="major")
    clean = deduplicate_and_rank_findings([f_sec, f_bug])
    assert len(clean) == 2

    # 2. Lente determinista con clave 'path', categoría compatible y tolerancia ±3 líneas
    f_det = _make_finding(file="src/utils.py", start=50, end=52, category="concurrency")
    det_findings = [{"path": "src/utils.py", "line": 53, "lens": "HardwareLens"}]
    clean_det = deduplicate_and_rank_findings([f_det], deterministic_findings=det_findings)
    assert clean_det == []

    # 3. Lista vacía
    assert deduplicate_and_rank_findings([]) == []


# --- Goldfish: el verificador juzga en sala limpia (sin el razonamiento del revisor) ---


@pytest.mark.asyncio
async def test_goldfish_prompt_excludes_reviewer_reasoning():
    """El verificador ve la afirmación y el código, no el body ni la evidence del revisor (evita anclaje)."""
    finding = _make_finding(severity="major", evidence="EVIDENCIA_DEL_REVISOR")
    finding.body = "RAZONAMIENTO_DEL_REVISOR"
    backend = FakeBackend(responses=[json.dumps({"status": "confirmed", "reason": "ok"})])

    await verify_skeptical(finding, content="val = compute()\n", backend=backend)

    prompt = backend.prompts[0]
    assert "RAZONAMIENTO_DEL_REVISOR" not in prompt
    assert "EVIDENCIA_DEL_REVISOR" not in prompt
    assert finding.title in prompt
    assert "val = compute()" in prompt


@pytest.mark.asyncio
async def test_goldfish_without_code_does_not_judge_blind():
    """Sin código post-cambio no hay veredicto: no se llama al modelo y queda como no verificado."""
    finding = _make_finding(severity="critical")
    backend = FakeBackend(responses=[json.dumps({"status": "confirmed", "reason": "a ciegas"})])

    result = await verify_skeptical(finding, content="", backend=backend)

    assert result is True
    assert finding.verified is False
    assert backend.call_count == 0
