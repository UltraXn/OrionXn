"""Tests para la migración de GitHub Audit al núcleo reviewer/ai (Fase F7 de docs/judgment_day_ai_design.md).

Prueba:
1. Contrato compatible de respuesta en audit_github_payload (status, global_verdict, comments, walkthrough).
2. Generación de comentarios estructurados con suggestions por línea para reviews de PR.
3. Generación de fixed_comment_markdown con marcador identificador '<!-- orion-audit-fixed-comment -->' para edición.
4. Check de CI determinista:
   - Secreto nuevo no registrado en baseline -> global_verdict = 'FAIL'.
   - Secreto registrado en baseline -> global_verdict = 'PASS' o 'WARN' (no bloquea CI).
5. Hallazgos del LLM aconsejan pero nunca hacen fallar el CI (global_verdict permanece PASS si no hay bloqueantes deterministas).
"""

from __future__ import annotations

import json

import pytest

from reviewer.ai.backends import FakeBackend
from reviewer.ai.github import audit_github_payload


@pytest.mark.asyncio
async def test_audit_github_payload_contract_and_suggestions():
    """Verifica que audit_github_payload devuelva el contrato esperado con suggestions por línea."""
    diff_text = (
        "diff --git a/src/App.tsx b/src/App.tsx\n"
        "--- a/src/App.tsx\n"
        "+++ b/src/App.tsx\n"
        "@@ -3,2 +3,3 @@\n"
        "+    const bad = 1;\n"
        "+    const user_data = null;\n"
    )

    finding = {
        "id": "jd-gh-1",
        "file": "src/App.tsx",
        "line_start": 3,
        "line_end": 3,
        "severity": "major",
        "category": "bug",
        "title": "Variable no utilizada o nula",
        "body": "Evitar definir variables nulas sin uso.",
        "evidence": "const bad = 1;",
        "confidence": 0.9,
        "source": "reviewer/ai",
        "suggestion": "const bad = computeSafe();",
    }

    fake_backend = FakeBackend(
        responses=[
            json.dumps([finding]),
            json.dumps({"status": "confirmed", "reason": "ok"}),
            json.dumps({"summary": "Resumen PR", "file_changes": [], "risk": "medio", "estimated_effort": "2/5"}),
        ]
    )

    payload = {
        "repo": "UltraXn/veticlinic-pro",
        "commit_sha": "abc1234567890",
        "branch": "feat/payment",
        "author": "Nero",
        "pr_number": 42,
        "pr_url": "https://github.com/UltraXn/veticlinic-pro/pull/42",
        "diff": diff_text,
        "files": {
            "src/App.tsx": "import React from 'react';\n//...\n    const bad = 1;\n    const user_data = null;\n",
        },
    }

    res = await audit_github_payload(payload, backend=fake_backend)

    assert res["status"] == "success"
    assert res["repo"] == "UltraXn/veticlinic-pro"
    assert res["pr_number"] == 42
    assert "comments" in res
    assert len(res["comments"]) == 1

    comment = res["comments"][0]
    assert comment["file"] == "src/App.tsx"
    assert comment["line"] == 3
    assert comment["suggestion"] == "const bad = computeSafe();"
    assert "```suggestion" in comment["body"]

    # Comentario fijo para walkthrough
    assert "fixed_comment_markdown" in res
    assert "<!-- orion-audit-fixed-comment -->" in res["fixed_comment_markdown"]
    assert "## 📋 Walkthrough" in res["fixed_comment_markdown"]


@pytest.mark.asyncio
async def test_audit_github_deterministic_ci_gate_new_secret_fails():
    """Un secreto nuevo en el diff hace fallar el check de CI (FAIL)."""
    fake_secret = "gh" + "p_999999999999999999999999999999999999"
    diff_with_secret = (
        "diff --git a/src/config.ts b/src/config.ts\n"
        "--- a/src/config.ts\n"
        "+++ b/src/config.ts\n"
        "@@ -1,1 +1,2 @@\n"
        f"+export const GITHUB_TOKEN = '{fake_secret}';\n"
    )

    payload = {
        "repo": "UltraXn/veticlinic-pro",
        "commit_sha": "def456",
        "diff": diff_with_secret,
        "baseline": [],  # Sin baseline registrado para este secreto
    }

    fake_backend = FakeBackend(responses=["[]"])
    res = await audit_github_payload(payload, backend=fake_backend)

    # Debe fallar el veredicto global determinista
    assert res["global_verdict"] == "FAIL"
    assert res["deterministic_check"]["passed"] is False
    assert any("seclens/hardcoded-secret" in f["rule"] for f in res["deterministic_check"]["findings"])


@pytest.mark.asyncio
async def test_audit_github_deterministic_ci_gate_baseline_secret_passes():
    """Un secreto existente en el baseline de ese repo NO bloquea el CI."""
    fake_secret = "gh" + "p_999999999999999999999999999999999999"
    import hashlib

    fp = hashlib.sha256(fake_secret.encode("utf-8")).hexdigest()[:16]

    diff_with_secret = (
        "diff --git a/src/config.ts b/src/config.ts\n"
        "--- a/src/config.ts\n"
        "+++ b/src/config.ts\n"
        "@@ -1,1 +1,2 @@\n"
        f"+export const GITHUB_TOKEN = '{fake_secret}';\n"
    )

    payload = {
        "repo": "UltraXn/veticlinic-pro",
        "commit_sha": "def456",
        "diff": diff_with_secret,
        "baseline": [{"file": "src/config.ts", "fingerprint": fp, "rule": "seclens/hardcoded-secret"}],
    }

    fake_backend = FakeBackend(responses=["[]"])
    res = await audit_github_payload(payload, backend=fake_backend)

    # El veredicto no es FAIL porque el secreto está aceptado en baseline
    assert res["global_verdict"] != "FAIL"
    assert res["deterministic_check"]["passed"] is True


@pytest.mark.asyncio
async def test_audit_github_llm_findings_never_fail_ci():
    """Los comentarios del LLM no deben vetar el CI determinista."""
    diff_text = (
        "diff --git a/src/utils.ts b/src/utils.ts\n"
        "--- a/src/utils.ts\n"
        "+++ b/src/utils.ts\n"
        "@@ -1,1 +1,2 @@\n"
        "+    return a + b;\n"
    )

    crit_finding = {
        "id": "jd-crit-llm-1",
        "file": "src/utils.ts",
        "line_start": 1,
        "line_end": 1,
        "severity": "critical",
        "category": "bug",
        "title": "Posible overflow según LLM",
        "body": "Comentario crítico de IA.",
        "evidence": "return a + b;",
        "confidence": 0.95,
        "source": "reviewer/ai",
    }

    fake_backend = FakeBackend(
        responses=[
            json.dumps([crit_finding]),
            json.dumps({"status": "confirmed", "reason": "ok"}),
            json.dumps({"summary": "Audit", "file_changes": [], "risk": "alto", "estimated_effort": "4/5"}),
        ]
    )

    payload = {
        "repo": "UltraXn/veticlinic-pro",
        "commit_sha": "abc999",
        "diff": diff_text,
        "files": {"src/utils.ts": "    return a + b;\n"},
    }

    res = await audit_github_payload(payload, backend=fake_backend)

    # El CI check determinista aprueba porque no hay fallos deterministas
    assert res["deterministic_check"]["passed"] is True
    # global_verdict para CI no es FAIL
    assert res["global_verdict"] in ("PASS", "WARN")
    # Los comentarios de IA están incluidos para la review
    assert len(res["comments"]) == 1


@pytest.mark.asyncio
async def test_audit_github_never_writes_outside_workspace(tmp_path):
    """Las rutas de `files` vienen del payload: absolutas o con `..` no pueden escribir fuera del workspace."""
    import tempfile
    import uuid
    from pathlib import Path

    name = f"jd_escape_{uuid.uuid4().hex}.txt"
    outside_abs = tmp_path / name
    outside_tmp = Path(tempfile.gettempdir()) / name  # el workspace temporal vive dentro de gettempdir()
    hostile = [str(outside_abs), f"../{name}", f"src/../../{name}"]

    files = {rel: "pwned" for rel in hostile}
    files["src/a.ts"] = "const a = 1;\n"
    diff_text = "diff --git a/src/a.ts b/src/a.ts\n--- a/src/a.ts\n+++ b/src/a.ts\n@@ -0,0 +1 @@\n+const a = 1;\n"

    try:
        res = await audit_github_payload({"repo": "x/y", "diff": diff_text, "files": files}, backend=FakeBackend())
        assert not outside_abs.exists(), "escribió en una ruta absoluta fuera del workspace"
        assert not outside_tmp.exists(), "escribió fuera del workspace con '..'"
        assert sorted(res["rejected_files"]) == sorted(hostile)
    finally:
        outside_abs.unlink(missing_ok=True)
        outside_tmp.unlink(missing_ok=True)
