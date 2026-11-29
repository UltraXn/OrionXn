"""Módulo de integración con GitHub Actions (§10.2 y Fase F7 de docs/judgment_day_ai_design.md).

Proporciona:
- `audit_github_payload`: Endpoint central para revisar PRs y commits de repos cliente (ej. veticlinic-pro).
- Chequeo determinista de CI:
  - Falla (global_verdict = 'FAIL') SOLO si existen secretos o CVEs críticos nuevos no registrados en el baseline.
  - Los secretos ya presentes en el baseline se ignoran para el veto de CI.
- Revisión estructurada de IA:
  - Generación de comentarios para review de PR con bloques ```suggestion por línea.
  - Generación de comentario fijo editable (identificado por <!-- orion-audit-fixed-comment -->).
  - Los comentarios del LLM nunca hacen fallar el CI determinista.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

import yaml

from .backends import OmniRouteBackend, ReviewBackend
from .diff import FileDiff, is_unified_diff, parse_diff
from .rules import JudgmentRules
from .runner import run_review
from .schema import ReviewFinding

# Patrones de secretos (sincronizados con SecLens de scripts/judgment_day.py)
SECRET_PATTERNS = [
    (re.compile(r"""(?P<v>(?:ghp|gho|ghu|ghs|ghr)_[a-zA-Z0-9]{30,}|github_pat_[a-zA-Z0-9_]{40,})"""), "GitHub Token"),
    (re.compile(r"""(?P<v>sk-ant-[a-zA-Z0-9_\-]{30,})"""), "Anthropic API Key"),
    (re.compile(r"""(?P<v>sk-(?:proj-|svcacct-|admin-)?[a-zA-Z0-9_\-]{30,})"""), "OpenAI / Cloud Secret Key"),
    (re.compile(r"""(?P<v>\b(?:AKIA|ASIA)[0-9A-Z]{16}\b)"""), "AWS Access Key"),
    (re.compile(r"""(?P<v>\bAIza[0-9A-Za-z_\-]{35})"""), "Google API Key"),
    (re.compile(r"""(?P<v>\bxox[abposr]-[0-9A-Za-z\-]{20,})"""), "Slack Token"),
    (
        re.compile(r"""(?P<v>\b[MNO][A-Za-z0-9_\-]{23,27}\.[A-Za-z0-9_\-]{6}\.[A-Za-z0-9_\-]{27,})"""),
        "Discord Bot Token",
    ),
    (re.compile(r"""(?P<v>-----BEGIN\s+(?:RSA|OPENSSH|EC|DSA)?\s*PRIVATE\s+KEY-----)"""), "Llave Privada SSH/RSA"),
    (
        re.compile(
            r"""(?i)\b[\w.-]*(?:token|secret|api_?key|password|passwd|private_?key)[\w.-]*["']?\s*[:=]\s*["'](?P<v>[^"'\s]{16,})["']"""
        ),
        "Secreto asignado en texto plano",
    ),
]

_PLACEHOLDER_VALUE = re.compile(
    r"(?i)^(?:https?://|wss?://|/)|example|dummy|placeholder|changeme|your[_-]|xxxx|<|>|\$\{|\{\{|%\(|redacted|fake|sample|invalid|bogus"
)


def _safe_workspace_path(root: Path, rel_path: Any) -> Path | None:
    """Destino de `rel_path` dentro de `root`, o None si es absoluto, sale con `..` o no es texto."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        return None
    dest = (root / rel_path).resolve()
    if not dest.is_relative_to(root.resolve()):
        return None
    return dest


def _suggestion_replacement(suggestion: str) -> tuple[int, int, str] | None:
    """Un `suggestion` en diff unificado de un solo hunk -> (primera línea, última línea, código de reemplazo).

    Un bloque ```suggestion de GitHub reemplaza las líneas comentadas por su contenido, así que necesita el código
    final, no el diff. Devuelve None si el diff no se puede expresar así (varios hunks o archivos, inserción pura).
    """
    if not is_unified_diff(suggestion):
        return None
    files = parse_diff(suggestion)
    if len(files) != 1 or len(files[0].hunks) != 1:
        return None
    hunk = files[0].hunks[0]
    if hunk.old_count == 0:
        return None
    code = "\n".join(ln.text for ln in hunk.lines if ln.kind in (" ", "+"))
    return hunk.old_start, hunk.old_start + hunk.old_count - 1, code


def secret_fingerprint(value: str) -> str:
    """Calcula la huella no reversible del secreto (16 hex de sha256)."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _scan_diff_for_secrets(
    file_diffs: list[FileDiff],
    baseline: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Escanea las líneas añadidas de los hunks en busca de secretos."""
    findings: list[dict[str, Any]] = []
    baseline_keys: set[tuple[str, str]] = set()

    if baseline:
        for b in baseline:
            b_file = str(b.get("file", "")).replace("\\", "/").lower()
            b_fp = str(b.get("fingerprint", ""))
            if b_file and b_fp:
                baseline_keys.add((b_file, b_fp))

    for fd in file_diffs:
        norm_path = fd.path.replace("\\", "/").lower()
        if norm_path.startswith(".env") or norm_path.endswith((".key", ".pem", ".pub", ".cert")):
            continue

        for hunk in fd.hunks:
            for line in hunk.lines:
                if line.kind != "+":
                    continue

                line_text = line.text
                for pattern, desc in SECRET_PATTERNS:
                    match = pattern.search(line_text)
                    if not match:
                        continue

                    val = match.group("v")
                    if _PLACEHOLDER_VALUE.search(val):
                        continue

                    fp = secret_fingerprint(val)
                    is_in_baseline = (norm_path, fp) in baseline_keys

                    severity = "BASELINE" if is_in_baseline else "CRITICAL"
                    findings.append(
                        {
                            "lens": "SecLens",
                            "severity": severity,
                            "file": fd.path,
                            "line": line.new_no or hunk.new_start,
                            "rule": "seclens/hardcoded-secret",
                            "message": f"Fuga de secreto: {desc} (huella {fp})",
                            "fingerprint": fp,
                            "in_baseline": is_in_baseline,
                        }
                    )
                    break

    return findings


async def audit_github_payload(
    payload: dict[str, Any],
    backend: ReviewBackend | None = None,
) -> dict[str, Any]:
    """Ejecuta la auditoría unificada de Judgment Day AI para un evento de GitHub Actions (§10.2)."""
    t0 = time.time()

    repo = str(payload.get("repo", "unknown/repo")).strip()
    commit_sha = str(payload.get("commit_sha", "")).strip()
    branch = str(payload.get("branch", "main")).strip()
    author = str(payload.get("author", "Developer")).strip()
    pr_number = payload.get("pr_number")
    pr_url = str(payload.get("pr_url", "")).strip()
    diff_text = str(payload.get("diff", "")).strip()
    files_dict = payload.get("files", {}) or {}
    baseline_list = payload.get("baseline", []) or []

    if not diff_text:
        return {
            "status": "error",
            "message": "diff vacío",
            "global_verdict": "PASS",
        }

    backend_instance = backend or OmniRouteBackend()
    # Elephant (revisor con todo el contexto) vs Goldfish (verificador en sala limpia con otro proveedor).
    # Con un backend inyectado (tests) ambos son el mismo, para que sea determinista.
    verifier_instance = (
        backend
        if backend is not None
        else OmniRouteBackend(forced_provider=os.getenv("REVIEW_GOLDFISH_PROVIDER", "claude"))
    )
    file_diffs = parse_diff(diff_text)

    # 1. Chequeo determinista de CI (SecLens sobre diff + baseline)
    sec_findings = _scan_diff_for_secrets(file_diffs, baseline=baseline_list)
    critical_new = [f for f in sec_findings if f["severity"] == "CRITICAL"]

    deterministic_passed = len(critical_new) == 0

    if not deterministic_passed:
        global_verdict = "FAIL"
        badge = "🔴 RECHAZADO (CRITICAL DETECTADO EN CI)"
    elif sec_findings:
        global_verdict = "WARN"
        badge = "⚠️ ADVERTENCIA (DEUDA EN BASELINE)"
    else:
        global_verdict = "PASS"
        badge = "🟢 APROBADO (LENTES DETERMINISTAS LIMPIAS)"

    # 2. Reglas por repo (.judgment.yaml si se proporciona o perfil predeterminado)
    judgment_yaml_input = payload.get("judgment_yaml")
    if isinstance(judgment_yaml_input, str) and judgment_yaml_input.strip():
        try:
            parsed_y = yaml.safe_load(judgment_yaml_input) or {}
            rules = JudgmentRules(
                language=parsed_y.get("language", "auto"),
                path_instructions=parsed_y.get("path_instructions", []),
                ignore=parsed_y.get("ignore", []),
            )
        except Exception:
            rules = JudgmentRules()
    elif isinstance(judgment_yaml_input, dict):
        rules = JudgmentRules(
            language=judgment_yaml_input.get("language", "auto"),
            path_instructions=judgment_yaml_input.get("path_instructions", []),
            ignore=judgment_yaml_input.get("ignore", []),
        )
    else:
        # Perfil por stack
        is_ts_react = any(p.endswith((".tsx", ".jsx", ".ts")) for p in files_dict)
        if is_ts_react:
            rules = JudgmentRules(
                language="typescript",
                path_instructions=[
                    {
                        "path": "src/components/**",
                        "instructions": "Componentes de UI: accesibilidad, hooks y no props excesivas",
                    },
                    {
                        "path": "src/api/**",
                        "instructions": "Endpoints y clientes de red: control estricto de errores y tipos",
                    },
                ],
            )
        else:
            rules = JudgmentRules()

    # 3. Ejecutar revisión del diff con ReviewPass / run_review en un workspace temporal
    rejected_files: list[str] = []
    with tempfile.TemporaryDirectory(prefix="orion_gh_audit_") as temp_dir:
        temp_root = Path(temp_dir)
        for rel_f, content_f in files_dict.items():
            dest = _safe_workspace_path(temp_root, rel_f)
            if dest is None or not isinstance(content_f, str):
                rejected_files.append(str(rel_f))
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content_f, encoding="utf-8")

        review_res = await run_review(
            repo_root=temp_root,
            diff_text=diff_text,
            backend=backend_instance,
            rules=rules,
            deterministic_findings=sec_findings,
            verify_skeptical=True,
            verifier_backend=verifier_instance,
        )

    findings = review_res.findings
    walkthrough = review_res.walkthrough

    # 4. Generar comentarios estructurados para GitHub Pull Request Review
    comments: list[dict[str, Any]] = []
    nits: list[ReviewFinding] = []

    for f in findings:
        if f.severity.lower() == "nit":
            nits.append(f)
            continue

        body_parts = [f"**[{f.severity.upper()}]** {f.title}\n\n{f.body}"]
        line, start_line = f.line_start, None
        if f.suggestion:
            replacement = _suggestion_replacement(f.suggestion)
            if replacement is not None:
                first, last, code = replacement
                body_parts.append(f"\n\n```suggestion\n{code}\n```")
                line, start_line = last, (first if first != last else None)
            elif is_unified_diff(f.suggestion):
                body_parts.append(f"\n\n```diff\n{f.suggestion.strip()}\n```")
            else:
                body_parts.append(f"\n\n```suggestion\n{f.suggestion}\n```")

        comments.append(
            {
                "id": f.id,
                "file": f.file,
                "line": line,
                "start_line": start_line,
                "side": "RIGHT",
                "severity": f.severity,
                "category": f.category,
                "title": f.title,
                "body": "".join(body_parts),
                "suggestion": f.suggestion,
            }
        )

    # 5. Generar comentario fijo editable (con marcador <!-- orion-audit-fixed-comment -->)
    wt_summary = walkthrough.summary if walkthrough else "Revisión completada sin resumen detallado."
    wt_risk = walkthrough.risk if walkthrough else "bajo"
    wt_effort = walkthrough.estimated_effort if walkthrough else "1/5"

    changes_rows = []
    if walkthrough and walkthrough.file_changes:
        changes_rows.extend(f"| `{fc.file}` | {fc.change} |" for fc in walkthrough.file_changes)
    changes_table = "\n".join(changes_rows)
    if changes_table:
        changes_table = "\n### Archivos Modificados\n| Archivo | Resumen |\n|---|---|\n" + changes_table

    nits_section = ""
    if nits:
        nit_lines = [f"- **{n.file}:{n.line_start}** — *{n.title}*: {n.body}" for n in nits]
        nits_section = (
            "\n\n<details><summary>🔍 Comentarios Menores (Nits)</summary>\n\n"
            + "\n".join(nit_lines)
            + "\n\n</details>"
        )

    target_ref = f"PR #{pr_number}" if pr_number else f"Commit `{commit_sha[:7]}`"
    fixed_comment_markdown = (
        f"<!-- orion-audit-fixed-comment -->\n"
        f"## 📋 Walkthrough — Orion Judgment Day AI\n\n"
        f"**Objetivo:** {target_ref} | **Veredicto CI:** {badge}\n"
        f"**Riesgo:** `{wt_risk}` | **Esfuerzo de revisión:** `{wt_effort}`\n\n"
        f"{wt_summary}"
        f"{changes_table}"
        f"{nits_section}\n\n"
        f"---\n"
        f"*Comentario fijo de revisión automática emitido por Orion Judgment Day AI.*"
    )

    elapsed = round(time.time() - t0, 2)

    return {
        "status": "success",
        "global_verdict": global_verdict,
        "badge": badge,
        "repo": repo,
        "commit_sha": commit_sha,
        "branch": branch,
        "author": author,
        "pr_number": pr_number,
        "pr_url": pr_url,
        "elapsed_seconds": elapsed,
        "deterministic_check": {
            "passed": deterministic_passed,
            "findings": sec_findings,
        },
        "comments": comments,
        "rejected_files": rejected_files,
        "walkthrough": walkthrough.to_dict() if walkthrough else None,
        "fixed_comment_markdown": fixed_comment_markdown,
        "markdown_report": fixed_comment_markdown,
    }
