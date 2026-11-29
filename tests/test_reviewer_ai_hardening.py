"""Correcciones de la revisión del 2026-11-06 a Judgment Day AI (reviewer/ai).

Cada test reproduce un fallo encontrado en la revisión:
1. OmniRouteBackend llamaba a `chat_completion` con un parámetro que no existe (`model`).
2. El prompt no le daba el esquema al modelo y el reintento iba sin el contexto del archivo.
3. Una respuesta inválida (o un fallo del backend) quedaba en caché como "sin hallazgos".
4. Los ids los inventaba el LLM: colisionaban entre revisiones y pisaban el estado del feedback.
5. Un fallo del backend se veía como "limpio": la verificación descartaba critical/major y la terminal
   decía "Aprobado para despliegue" sin listar los archivos que no se revisaron.
6. Una clase completa contaba como "símbolo modificado": cualquier línea de un cog quedaba anclada.
7. Las lecciones de fallos (FTS5) nunca llegaban al prompt.
8. `get_oci_diff` abría una conexión SSH por archivo y tomaba un error de lectura como "archivo nuevo".
9. En GitHub, el `suggestion` (diff unificado) se pegaba tal cual dentro de un bloque ```suggestion.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from reviewer.ai.anchor import ANCHORED, DROPPED_OUTSIDE_HUNK, anchor_finding
from reviewer.ai.backends import FakeBackend, OmniRouteBackend
from reviewer.ai.context import FileContext, find_modified_symbols
from reviewer.ai.diff import parse_diff
from reviewer.ai.feedback import FeedbackDB
from reviewer.ai.render import render_terminal
from reviewer.ai.review import ReviewCache, ReviewPass, verify_skeptical
from reviewer.ai.runner import run_review
from reviewer.ai.schema import ReviewFinding

CONTENT = "def f():\n    val = compute()\n    return val\n"
DIFF = "diff --git a/m.py b/m.py\n--- a/m.py\n+++ b/m.py\n@@ -1,2 +1,3 @@\n def f():\n+    val = compute()\n     return val\n"
HUNKS = parse_diff(DIFF)[0].hunks


def _llm_finding(**over):
    data = {
        "file": "m.py",
        "line_start": 2,
        "line_end": 2,
        "severity": "minor",
        "category": "bug",
        "title": "compute() puede devolver None",
        "body": "No se valida el retorno.",
        "evidence": "val = compute()",
        "confidence": 0.8,
    }
    data.update(over)
    return data


def _ctx():
    return FileContext(
        file_path="m.py",
        hunks_text="=== HUNKS DEL DIFF (m.py) ===\nL2 + val = compute()",
        file_content_full="=== ARCHIVO POST-CAMBIO COMPLETO (m.py) ===\nL2: val = compute()",
        file_content_windowed="",
        symbols_text="",
        rules_text="",
        reflections_text="",
        learnings_text="",
        findings_text="",
    )


# 1 ---------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_omniroute_backend_call_matches_real_chat_completion_signature(monkeypatch):
    import inference

    real_sig = inspect.signature(inference.HybridInferenceEngine.chat_completion)

    async def fake_chat_completion(**kwargs):
        real_sig.bind(None, **kwargs)  # TypeError si OmniRouteBackend pasa algo que el motor real no acepta
        return {"choices": [{"message": {"content": "[]"}}]}

    monkeypatch.setattr(inference.engine, "chat_completion", fake_chat_completion)
    assert await OmniRouteBackend().generate_review("hola") == "[]"


# 2 ---------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_prompt_carries_schema_and_retry_carries_context():
    backend = FakeBackend(responses=["esto no es json", "[]"])
    await ReviewPass(backend=backend).review_file(_ctx(), HUNKS, CONTENT)

    first, retry = backend.prompts
    for field in ("line_start", "line_end", "severity", "category", "evidence", "confidence"):
        assert f'"{field}"' in first, f"el prompt no describe el campo {field}"
    assert "L2: val = compute()" in retry, "el reintento debe incluir el contexto del archivo"
    assert "JSONDecodeError" in retry


@pytest.mark.asyncio
async def test_missing_id_and_source_are_filled_by_us():
    backend = FakeBackend(responses=[json.dumps([_llm_finding()])])
    (finding,) = await ReviewPass(backend=backend).review_file(_ctx(), HUNKS, CONTENT)
    assert finding.source == "llm"
    assert finding.id.startswith("jd-") and len(finding.id) == 11


# 3 ---------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_invalid_response_is_not_cached_as_clean():
    cache = ReviewCache(":memory:")
    await ReviewPass(backend=FakeBackend(responses=["basura", "basura"]), cache=cache).review_file(
        _ctx(), HUNKS, CONTENT
    )

    second = FakeBackend(responses=[json.dumps([_llm_finding()])])
    findings = await ReviewPass(backend=second, cache=cache).review_file(_ctx(), HUNKS, CONTENT)
    assert len(findings) == 1, "la corrida fallida no debe quedar en caché como 'sin hallazgos'"


# 4 ---------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_ids_are_ours_and_do_not_collide_between_different_findings():
    a = _llm_finding(id="jd-1")
    b = _llm_finding(id="jd-1", title="Otro problema distinto", category="performance")
    findings = await ReviewPass(backend=FakeBackend(responses=[json.dumps([a, b])])).review_file(_ctx(), HUNKS, CONTENT)
    ids = {f.id for f in findings}
    assert len(ids) == 2 and "jd-1" not in ids


def test_reingest_keeps_feedback_state():
    db = FeedbackDB(":memory:")
    comment = {"id": "jd-abcdef12", **_llm_finding()}
    db.record_review({"id": "rev-1"}, [comment])
    db.record_feedback("jd-abcdef12", "rejected", "falso positivo")
    db.record_review({"id": "rev-2"}, [comment])
    assert db.get_comment("jd-abcdef12")["state"] == "rejected"


# 5 ---------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_backend_failure_during_verification_keeps_finding_unverified():
    finding = ReviewFinding(
        id="jd-00000001",
        file="m.py",
        line_start=2,
        line_end=2,
        severity="critical",
        category="bug",
        title="t",
        body="b",
        evidence="val = compute()",
        confidence=0.9,
        source="llm",
    )
    backend = FakeBackend(responses=[RuntimeError("OmniRoute caído")])
    assert await verify_skeptical(finding, CONTENT, backend) is True
    assert finding.verified is False


@pytest.mark.asyncio
async def test_unreviewed_files_are_reported_and_never_called_approved(tmp_path):
    (tmp_path / "m.py").write_text(CONTENT, encoding="utf-8")
    backend = FakeBackend(responses=[RuntimeError("OmniRoute caído")], default_response="no-json")
    result = await run_review(tmp_path, DIFF, backend=backend, verify_skeptical=False)

    assert result.unreviewed_files == ["m.py"]
    out = render_terminal(
        result.walkthrough, result.findings, use_color=False, unreviewed_files=result.unreviewed_files
    )
    assert "m.py" in out and "sin revisar" in out.lower()
    assert "aprobado" not in out.lower()


# 6 ---------------------------------------------------------------------------------------------------
def test_whole_class_does_not_anchor_far_lines():
    src = "class Cog:\n" + "".join(f"    def m{i}(self):\n        return {i}\n" for i in range(250))
    hunks = parse_diff("--- a/c.py\n+++ b/c.py\n@@ -3,1 +3,1 @@\n-        return 0\n+        return 0\n")[0].hunks
    syms = find_modified_symbols(src, hunks)
    far = ReviewFinding(
        id="x",
        file="c.py",
        line_start=400,
        line_end=400,
        severity="major",
        category="bug",
        title="t",
        body="b",
        evidence="return 199",
        confidence=0.9,
        source="llm",
    )
    assert anchor_finding(far, src, hunks, syms) == DROPPED_OUTSIDE_HUNK


def test_modified_function_still_anchors_inside_its_body():
    src = "def big():\n" + "".join(f"    x{i} = {i}\n" for i in range(40))
    hunks = parse_diff("--- a/b.py\n+++ b/b.py\n@@ -2,1 +2,1 @@\n-    x0 = 0\n+    x0 = 0\n")[0].hunks
    syms = find_modified_symbols(src, hunks)
    inside = ReviewFinding(
        id="x",
        file="b.py",
        line_start=30,
        line_end=30,
        severity="major",
        category="bug",
        title="t",
        body="b",
        evidence="x28 = 28",
        confidence=0.9,
        source="llm",
    )
    assert anchor_finding(inside, src, hunks, syms) == ANCHORED


# 7 ---------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_failure_lessons_reach_the_prompt(tmp_path):
    (tmp_path / "m.py").write_text(CONTENT, encoding="utf-8")
    conn = sqlite3.connect(tmp_path / "hermes_memory.db", timeout=30.0)
    conn.executescript(
        "CREATE TABLE agent_reflections (reflection_id TEXT, category TEXT, context_intent TEXT, failed_action TEXT,"
        " error_signature TEXT, root_cause TEXT, corrective_fix TEXT);"
        "CREATE VIRTUAL TABLE agent_reflections_fts USING fts5(reflection_id, category, context_intent, failed_action,"
        " error_signature, root_cause, corrective_fix);"
    )
    row = ("r1", "code", "editar m.py", "compute sin validar", "TypeError", "None en m.py", "LECCION_UNICA_42")
    conn.execute("INSERT INTO agent_reflections VALUES (?, ?, ?, ?, ?, ?, ?)", row)
    conn.execute("INSERT INTO agent_reflections_fts VALUES (?, ?, ?, ?, ?, ?, ?)", row)
    conn.commit()
    conn.close()

    backend = FakeBackend(responses=["[]"])
    await run_review(tmp_path, DIFF, backend=backend, verify_skeptical=False)
    assert "LECCION_UNICA_42" in backend.prompts[0]


# 8 ---------------------------------------------------------------------------------------------------
def _md5(text: str) -> str:
    return hashlib.md5(text.replace("\r", "").encode(), usedforsecurity=False).hexdigest()



# 9 ---------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_github_suggestion_is_replacement_code_not_a_diff():
    from reviewer.ai.github import audit_github_payload

    diff_text = (
        "diff --git a/src/App.tsx b/src/App.tsx\n--- a/src/App.tsx\n+++ b/src/App.tsx\n"
        "@@ -2,1 +2,2 @@\n const a = 0;\n+    const bad = 1;\n"
    )
    suggestion = (
        "--- a/src/App.tsx\n+++ b/src/App.tsx\n@@ -3 +3 @@\n-    const bad = 1;\n+    const bad = computeSafe();\n"
    )
    finding = _llm_finding(
        file="src/App.tsx", line_start=3, line_end=3, severity="major", evidence="const bad = 1;", suggestion=suggestion
    )
    backend = FakeBackend(responses=[json.dumps([finding]), json.dumps({"status": "confirmed", "reason": "ok"})])
    res = await audit_github_payload(
        {"repo": "x/y", "diff": diff_text, "files": {"src/App.tsx": "const a = 0;\n    const bad = 1;\n"}},
        backend=backend,
    )
    (comment,) = res["comments"]
    assert "```suggestion\n    const bad = computeSafe();\n```" in comment["body"]
    assert "@@" not in comment["body"]
    assert comment["line"] == 3
