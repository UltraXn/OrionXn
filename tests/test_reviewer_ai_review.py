"""Tests para reviewer.ai.review (§3, §5, §6.1, §6.4 de docs/judgment_day_ai_design.md).

Prueba:
1. Coordinación de ReviewPass con ContextBuilder y FakeBackend.
2. Validación de esquema JSON y extracción limpia de bloques markdown ```json.
3. Reintento único ante JSON inválido pasando la lista de errores al modelo.
4. Descarte gracioso si el reintento también falla.
5. Caché incremental en SQLite: acierto en segunda corrida sin invocar LLM e invalidación por cambio de contexto/hunk.
6. Integración de anclaje (§6.1): evidencias con prefijos 'L120 +' y símbolos modificados por AST.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from reviewer.ai.backends import FakeBackend
from reviewer.ai.context import ContextBuilder, ModifiedSymbol
from reviewer.ai.diff import parse_diff
from reviewer.ai.review import (
    ReviewCache,
    ReviewPass,
    _is_deterministic_duplicate,
)
from reviewer.ai.rules import JudgmentRules
from reviewer.ai.schema import ReviewFinding


def _sample_finding_dict(
    finding_id: str = "jd-test-1",
    file: str = "app.py",
    line_start: int = 10,
    line_end: int = 11,
    evidence: str = "total = x + 1",
    severity: str = "major",
    category: str = "bug",
) -> dict:
    return {
        "id": finding_id,
        "file": file,
        "line_start": line_start,
        "line_end": line_end,
        "severity": severity,
        "category": category,
        "title": "Variable no validada",
        "body": "Se realiza operación aritmética sin comprobar tipo.",
        "evidence": evidence,
        "confidence": 0.95,
        "source": "llm",
    }


@pytest.fixture
def sample_file_context(tmp_path: Path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    file_path = "app.py"
    content = 'def compute(x):\n    """Calcula valor."""\n    total = x + 1\n    return total\n'
    (repo_dir / file_path).write_text(content, encoding="utf-8")

    diff_text = (
        "diff --git a/app.py b/app.py\n"
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -1,4 +1,4 @@\n"
        " def compute(x):\n"
        '     """Calcula valor."""\n'
        "-    total = x\n"
        "+    total = x + 1\n"
        "     return total\n"
    )
    file_diff = parse_diff(diff_text)[0]
    builder = ContextBuilder(repo_root=repo_dir, rules=JudgmentRules(language="es"))
    ctx = builder.build_file_context(file_diff=file_diff, post_content=content)
    return ctx, file_diff.hunks, content


@pytest.mark.asyncio
async def test_review_pass_success_and_anchoring(sample_file_context):
    """ReviewPass obtiene respuesta del backend, valida JSON y ancla el hallazgo."""
    ctx, hunks, content = sample_file_context
    finding_data = _sample_finding_dict(line_start=3, line_end=3, evidence="total = x + 1")
    fake = FakeBackend(responses=[json.dumps([finding_data])])

    review_pass = ReviewPass(backend=fake)
    findings = await review_pass.review_file(ctx, hunks=hunks, content=content)

    assert len(findings) == 1
    assert re.fullmatch(r"jd-[0-9a-f]{8}", findings[0].id)  # el id lo asigna el sistema
    assert findings[0].line_start == 3
    assert fake.call_count == 1


@pytest.mark.asyncio
async def test_review_pass_markdown_codeblock_and_dict_wrapper(sample_file_context):
    """Extrae JSON envuelto en bloques markdown ```json o diccionario con clave 'findings'."""
    ctx, hunks, content = sample_file_context
    finding_data = _sample_finding_dict(line_start=3, line_end=3, evidence="total = x + 1")
    wrapped = f'```json\n{{"findings": [{json.dumps(finding_data)}]}}\n```'
    fake = FakeBackend(responses=[wrapped])

    review_pass = ReviewPass(backend=fake)
    findings = await review_pass.review_file(ctx, hunks=hunks, content=content)

    assert len(findings) == 1
    assert re.fullmatch(r"jd-[0-9a-f]{8}", findings[0].id)  # el id lo asigna el sistema


@pytest.mark.asyncio
async def test_review_pass_retry_on_invalid_json(sample_file_context):
    """JSON inválido dispara exactamente 1 reintento con los errores; el reintento exitoso se acepta."""
    ctx, hunks, content = sample_file_context

    # 1. Primera respuesta: JSON malformado o con campos faltantes
    bad_json = '[{"id": "bad", "file": "app.py"}]'
    # 2. Segunda respuesta: JSON corregido
    good_finding = _sample_finding_dict(line_start=3, line_end=3, evidence="total = x + 1")
    good_json = json.dumps([good_finding])

    fake = FakeBackend(responses=[bad_json, good_json])
    review_pass = ReviewPass(backend=fake)

    findings = await review_pass.review_file(ctx, hunks=hunks, content=content)

    assert fake.call_count == 2
    # El prompt del reintento debe mencionar los errores de esquema
    assert "falta el campo" in fake.prompts[1] or "error" in fake.prompts[1].lower()
    assert len(findings) == 1
    assert re.fullmatch(r"jd-[0-9a-f]{8}", findings[0].id)  # el id lo asigna el sistema


@pytest.mark.asyncio
async def test_review_pass_discard_when_retry_also_fails(sample_file_context):
    """Si el reintento también falla, se descartan los hallazgos inválidos sin lanzar excepción."""
    ctx, hunks, content = sample_file_context

    bad_json_1 = "esto no es json"
    bad_json_2 = '{"otro": 123}'

    fake = FakeBackend(responses=[bad_json_1, bad_json_2])
    review_pass = ReviewPass(backend=fake)

    findings = await review_pass.review_file(ctx, hunks=hunks, content=content)

    assert fake.call_count == 2
    assert findings == []


@pytest.mark.asyncio
async def test_review_pass_cache_hit_and_invalidation(tmp_path: Path, sample_file_context):
    """La caché en SQLite acierta en la 2da corrida idéntica e invalida ante cambios de diff."""
    ctx, hunks, content = sample_file_context
    db_cache = tmp_path / "judgment_cache.db"
    cache = ReviewCache(db_path=db_cache)

    finding_data = _sample_finding_dict(line_start=3, line_end=3, evidence="total = x + 1")
    fake = FakeBackend(responses=[json.dumps([finding_data])])

    review_pass = ReviewPass(backend=fake, cache=cache)

    # Corrida 1: llama al backend y guarda en caché
    findings_1 = await review_pass.review_file(ctx, hunks=hunks, content=content)
    assert len(findings_1) == 1
    assert fake.call_count == 1

    # Corrida 2: acierto en caché, NO llama al backend
    findings_2 = await review_pass.review_file(ctx, hunks=hunks, content=content)
    assert len(findings_2) == 1
    assert findings_2[0].id == findings_1[0].id
    assert fake.call_count == 1

    # Corrida 3: con hunks modificados -> clave de caché cambia -> invalida y llama backend
    fake.responses.append(json.dumps([_sample_finding_dict(finding_id="jd-new", line_start=3, line_end=3)]))
    ctx.hunks_text = ctx.hunks_text + "\n# cambio de hunk"
    findings_3 = await review_pass.review_file(ctx, hunks=hunks, content=content)
    assert len(findings_3) == 1
    assert re.fullmatch(r"jd-[0-9a-f]{8}", findings_3[0].id)  # el id lo asigna el sistema
    assert fake.call_count == 2


@pytest.mark.asyncio
async def test_anchoring_cleans_evidence_prefix(sample_file_context):
    """Evidencia con prefijos 'L3 + ' o '+ ' se limpia y ancla exitosamente."""
    ctx, hunks, content = sample_file_context
    # El LLM devolvió la evidencia con prefijo de diff y línea
    finding_data = _sample_finding_dict(line_start=3, line_end=3, evidence="L3 + total = x + 1")
    fake = FakeBackend(responses=[json.dumps([finding_data])])

    review_pass = ReviewPass(backend=fake)
    findings = await review_pass.review_file(ctx, hunks=hunks, content=content)

    assert len(findings) == 1
    assert re.fullmatch(r"jd-[0-9a-f]{8}", findings[0].id)  # el id lo asigna el sistema


@pytest.mark.asyncio
async def test_anchoring_with_modified_symbols(tmp_path: Path):
    """Hallazgo en línea fuera del hunk directo pero dentro de un símbolo modificado se ancla."""
    repo_dir = tmp_path / "repo_sym"
    repo_dir.mkdir()
    file_path = "pkg.py"

    # Archivo con 30 líneas: la función va de línea 10 a 25; el hunk solo toca 20..22
    content_lines = [f"line_{i} = {i}" for i in range(1, 10)]
    content_lines.append("def compute(x):")
    content_lines.extend([f"    step_{i} = {i}" for i in range(11, 25)])
    content_lines.append("    return step_24")
    content = "\n".join(content_lines) + "\n"
    (repo_dir / file_path).write_text(content, encoding="utf-8")

    diff_text = (
        "diff --git a/pkg.py b/pkg.py\n"
        "--- a/pkg.py\n"
        "+++ b/pkg.py\n"
        "@@ -20,3 +20,3 @@\n"
        "     step_19 = 19\n"
        "-    step_20 = 0\n"
        "+    step_20 = 20\n"
        "     step_21 = 21\n"
    )
    file_diff = parse_diff(diff_text)[0]
    builder = ContextBuilder(repo_root=repo_dir, rules=JudgmentRules(language="es"))
    ctx = builder.build_file_context(file_diff=file_diff, post_content=content)

    # Línea 10 ('def compute(x):') no está en el hunk (hunk cubre 20..22), pero pertenece a la función
    finding_data = _sample_finding_dict(
        file=file_path,
        line_start=10,
        line_end=10,
        evidence="def compute(x):",
    )
    fake = FakeBackend(responses=[json.dumps([finding_data])])

    # Sin modified_symbols cae como dropped:outside-hunk
    pass_no_sym = ReviewPass(backend=fake)
    findings_no_sym = await pass_no_sym.review_file(ctx, hunks=file_diff.hunks, content=content, modified_symbols=None)
    assert findings_no_sym == []

    # Con modified_symbols que cubre líneas 10 a 25, se ancla exitosamente
    mod_sym = ModifiedSymbol(
        name="compute",
        kind="function",
        line_start=10,
        line_end=25,
        signature="def compute(x):",
    )
    fake.responses.append(json.dumps([finding_data]))
    pass_with_sym = ReviewPass(backend=fake)
    findings_with_sym = await pass_with_sym.review_file(
        ctx,
        hunks=file_diff.hunks,
        content=content,
        modified_symbols=[mod_sym],
    )
    assert len(findings_with_sym) == 1
    assert findings_with_sym[0].line_start == 10


def test_deterministic_duplicate_missing_or_zero_line_does_not_suppress():
    """Un hallazgo determinista sin línea válida (None o 0) NO debe suprimir el archivo entero."""
    finding = ReviewFinding(
        id="jd-ai-1",
        file="app.py",
        line_start=10,
        line_end=10,
        severity="major",
        category="security",
        title="Posible vulnerabilidad",
        body="Detalle",
        evidence="code",
        confidence=0.9,
        source="llm",
    )

    # 1. line_start is None
    det_none_line = [{"file": "app.py", "line_start": None, "lens": "SecLens"}]
    assert not _is_deterministic_duplicate(finding, det_none_line)

    # 2. line is None
    det_none_line_2 = [{"file": "app.py", "line": None, "lens": "SecLens"}]
    assert not _is_deterministic_duplicate(finding, det_none_line_2)

    # 3. no line field at all
    det_no_line = [{"file": "app.py", "lens": "SecLens"}]
    assert not _is_deterministic_duplicate(finding, det_no_line)

    # 4. line is 0 or line_start is 0
    det_zero_line = [{"file": "app.py", "line": 0, "lens": "SecLens"}]
    assert not _is_deterministic_duplicate(finding, det_zero_line)
    det_zero_line_start = [{"file": "app.py", "line_start": 0, "lens": "SecLens"}]
    assert not _is_deterministic_duplicate(finding, det_zero_line_start)


def test_deterministic_duplicate_incompatible_category():
    """Hallazgo determinista de SecLens en auth.py:20 NO debe suprimir un hallazgo de IA de categoría 'performance' o 'maintainability' en auth.py:20."""
    det_seclens = [{"file": "auth.py", "line": 20, "lens": "SecLens"}]

    f_perf = ReviewFinding(
        id="jd-perf",
        file="auth.py",
        line_start=20,
        line_end=20,
        severity="minor",
        category="performance",
        title="Uso ineficiente",
        body="Detalle",
        evidence="code",
        confidence=0.8,
        source="llm",
    )
    assert not _is_deterministic_duplicate(f_perf, det_seclens)

    f_maint = ReviewFinding(
        id="jd-maint",
        file="auth.py",
        line_start=20,
        line_end=20,
        severity="minor",
        category="maintainability",
        title="Código complejo",
        body="Detalle",
        evidence="code",
        confidence=0.8,
        source="llm",
    )
    assert not _is_deterministic_duplicate(f_maint, det_seclens)


def test_deterministic_duplicate_compatible_category_and_distance():
    """SecLens suprime 'security' a distancia <= 3. HardwareLens suprime 'concurrency'/'performance' a distancia <= 3."""
    det_seclens = [{"file": "auth.py", "line": 20, "lens": "SecLens"}]

    # SecLens: auth.py:20 vs auth.py:22 (distancia 2 <= 3) -> SÍ suprime
    f_sec_close = ReviewFinding(
        id="jd-sec-1",
        file="auth.py",
        line_start=22,
        line_end=22,
        severity="critical",
        category="security",
        title="Inyección",
        body="Detalle",
        evidence="code",
        confidence=0.95,
        source="llm",
    )
    assert _is_deterministic_duplicate(f_sec_close, det_seclens)

    # SecLens: auth.py:20 vs auth.py:24 (distancia 4 > 3) -> NO suprime
    f_sec_far = ReviewFinding(
        id="jd-sec-2",
        file="auth.py",
        line_start=24,
        line_end=24,
        severity="critical",
        category="security",
        title="Inyección",
        body="Detalle",
        evidence="code",
        confidence=0.95,
        source="llm",
    )
    assert not _is_deterministic_duplicate(f_sec_far, det_seclens)

    # SecLens con source="seclens" en lugar de lens
    det_seclens_source = [{"file": "auth.py", "line": 20, "source": "seclens"}]
    assert _is_deterministic_duplicate(f_sec_close, det_seclens_source)

    # HardwareLens: suprime 'concurrency' y 'performance'
    det_hw = [{"file": "db.py", "line": 50, "lens": "HardwareLens"}]

    f_concurrency = ReviewFinding(
        id="jd-conc",
        file="db.py",
        line_start=48,
        line_end=48,
        severity="major",
        category="concurrency",
        title="Condición de carrera",
        body="Detalle",
        evidence="code",
        confidence=0.9,
        source="llm",
    )
    assert _is_deterministic_duplicate(f_concurrency, det_hw)

    f_hw_perf = ReviewFinding(
        id="jd-hw-perf",
        file="db.py",
        line_start=53,
        line_end=53,
        severity="major",
        category="performance",
        title="Lock contention",
        body="Detalle",
        evidence="code",
        confidence=0.9,
        source="llm",
    )
    assert _is_deterministic_duplicate(f_hw_perf, det_hw)

    # HardwareLens NO suprime 'security' ni 'maintainability'
    f_hw_sec = ReviewFinding(
        id="jd-hw-sec",
        file="db.py",
        line_start=50,
        line_end=50,
        severity="critical",
        category="security",
        title="Inyección",
        body="Detalle",
        evidence="code",
        confidence=0.9,
        source="llm",
    )
    assert not _is_deterministic_duplicate(f_hw_sec, det_hw)


@pytest.mark.asyncio
async def test_review_pass_uses_separate_goldfish_verifier(sample_file_context):
    """Con verifier_backend, la verificación escéptica la hace otro backend (otro modelo), no el revisor."""
    ctx, hunks, content = sample_file_context
    finding_data = _sample_finding_dict(line_start=3, line_end=3, evidence="total = x + 1", severity="major")
    reviewer = FakeBackend(responses=[json.dumps([finding_data])])
    goldfish = FakeBackend(responses=[json.dumps({"status": "confirmed", "reason": "real"})])

    review_pass = ReviewPass(backend=reviewer, verify_skeptical=True, verifier_backend=goldfish)
    findings = await review_pass.review_file(ctx, hunks=hunks, content=content)

    assert reviewer.call_count == 1
    assert goldfish.call_count == 1
    assert len(findings) == 1
    assert findings[0].verified is True
