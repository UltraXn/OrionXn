"""Formateadores de salida local (§7 y §11 de docs/judgment_day_ai_design.md).

Proporciona tres salidas estructuradas:
- render_markdown: formato completo para Discord, GitHub PRs y reportes en docs/.
- render_json: serialización estructurada con conteos por severidad para CI y CLI.
- render_terminal: visualización CLI coloreada o monocromática con ANSI.
"""

from __future__ import annotations

import json
from typing import Any

from .diff import is_unified_diff
from .schema import ReviewFinding
from .walkthrough import Walkthrough


def _count_by_severity(findings: list[ReviewFinding]) -> dict[str, int]:
    counts = {"critical": 0, "major": 0, "minor": 0, "nit": 0}
    for f in findings:
        sev = f.severity.lower()
        if sev in counts:
            counts[sev] += 1
        else:
            counts[sev] = 1
    counts["total"] = len(findings)
    return counts


def _render_walkthrough_markdown(walkthrough: Walkthrough) -> list[str]:
    lines = [walkthrough.title, "", walkthrough.summary, ""]
    if walkthrough.file_changes:
        lines.append("| Archivo | Cambio |")
        lines.append("|---|---|")
        lines.extend(f"| {fc.file} | {fc.change} |" for fc in walkthrough.file_changes)
        lines.append("")
    lines.append(f"**Riesgo:** {walkthrough.risk}")
    lines.append(f"**Esfuerzo de revisión estimado:** {walkthrough.estimated_effort}")
    return lines


def _render_actionable_findings(actionable: list[ReviewFinding]) -> list[str]:
    lines = ["### ⚠️ Comentarios de Revisión", ""]
    for f in actionable:
        lines.append(f"#### `{f.file}` (L{f.line_start}-{f.line_end}) · `{f.severity}` · `{f.category}`")
        lines.append(f"> **{f.title}**")
        lines.append(f"{f.body}")
        lines.append("")
        lines.append(f"- **Evidencia:** `{f.evidence}`")
        if f.suggestion:
            lines.append("")
            lines.append("```diff" if is_unified_diff(f.suggestion) else "```suggestion")
            lines.append(f.suggestion.strip())
            lines.append("```")
        lines.append("")
    return lines


def render_markdown(
    walkthrough: Walkthrough | None,
    findings: list[ReviewFinding],
    unreviewed_files: list[str] | None = None,
) -> str:
    """Renderiza el reporte completo en formato Markdown según §7."""
    lines: list[str] = []
    counts = _count_by_severity(findings)

    # 1. Cabecera y Walkthrough
    if walkthrough is not None:
        lines.extend(_render_walkthrough_markdown(walkthrough))

    # 2. Resumen de comentarios
    comment_parts: list[str] = []
    if counts["critical"] > 0:
        comment_parts.append(f"{counts['critical']} critical")
    if counts["major"] > 0:
        comment_parts.append(f"{counts['major']} major")
    if counts["minor"] > 0:
        comment_parts.append(f"{counts['minor']} minor")
    if counts["nit"] > 0:
        comment_parts.append(f"{counts['nit']} nit (plegados)")

    if comment_parts:
        summary_str = " · ".join(comment_parts)
        lines.append(f"**Comentarios:** {summary_str}.")
    else:
        lines.append("**Comentarios:** 0 comentarios (Limpio ✅).")
    lines.append("")

    # 3. Archivos no revisados si aplica
    unrev = list(unreviewed_files or (walkthrough.unreviewed_files if walkthrough else []))
    if unrev:
        lines.append("> ⚠️ **Archivos no revisados por límite de presupuesto:**")
        lines.extend(f"> - `{u}`" for u in unrev)
        lines.append("")

    # 4. Comentarios detallados (critical, major, minor)
    actionable = [f for f in findings if f.severity.lower() != "nit"]
    if actionable:
        lines.extend(_render_actionable_findings(actionable))

    # 5. Comentarios nit plegados en <details>
    nits = [f for f in findings if f.severity.lower() == "nit"]
    if nits:
        lines.append("<details>")
        lines.append(f"<summary>🔍 <strong>Comentarios Nit ({len(nits)} plegados)</strong></summary>")
        lines.append("")
        lines.extend(f"- **{n.file}:{n.line_start}** [{n.category}]: {n.title} — {n.body}" for n in nits)
        lines.append("")
        lines.append("</details>")
        lines.append("")

    return "\n".join(lines).strip()


def render_json(
    walkthrough: Walkthrough | None,
    findings: list[ReviewFinding],
    stats: dict[str, Any] | None = None,
) -> str:
    """Serializa la revisión estructurada en JSON válido."""
    counts = _count_by_severity(findings)
    payload = {
        "walkthrough": walkthrough.to_dict() if walkthrough is not None else None,
        "counts": counts,
        "findings": [f.to_dict() for f in findings],
        "stats": stats or {},
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def render_terminal(
    walkthrough: Walkthrough | None,
    findings: list[ReviewFinding],
    use_color: bool = True,
    unreviewed_files: list[str] | None = None,
) -> str:
    """Renderiza el resultado para salida CLI en terminal con o sin colores ANSI.

    La IA aconseja y nunca aprueba un despliegue (Q1): eso lo decide la compuerta determinista.
    """
    # Códigos ANSI
    cyan = "\033[36m" if use_color else ""
    green = "\033[32m" if use_color else ""
    yellow = "\033[33m" if use_color else ""
    red = "\033[31m" if use_color else ""
    magenta = "\033[35m" if use_color else ""
    bold = "\033[1m" if use_color else ""
    dim = "\033[2m" if use_color else ""
    reset = "\033[0m" if use_color else ""

    lines: list[str] = []
    lines.append(f"{bold}{magenta}==========================================================================={reset}")
    lines.append(f"   {bold}⚖️  JUDGMENT DAY — REVISIÓN DE CÓDIGO IA{reset}")
    lines.append(f"{bold}{magenta}==========================================================================={reset}")

    if walkthrough is not None:
        lines.append("")
        lines.append(f"{bold}{cyan}{walkthrough.title.replace('## ', '')}{reset}")
        lines.append(f"{dim}{walkthrough.summary}{reset}")
        lines.append("")

        if walkthrough.file_changes:
            lines.append(f"{bold}Archivos modificados:{reset}")
            lines.extend(f"  • {bold}{fc.file}{reset}: {fc.change}" for fc in walkthrough.file_changes)
            lines.append("")

        lines.append(f"  {bold}Riesgo:{reset} {walkthrough.risk}")
        lines.append(f"  {bold}Esfuerzo:{reset} {walkthrough.estimated_effort}")

    counts = _count_by_severity(findings)
    lines.append("")
    lines.append(
        f"{bold}Resumen de Comentarios:{reset} "
        f"{red}{counts['critical']} críticos{reset} · "
        f"{yellow}{counts['major']} mayores{reset} · "
        f"{cyan}{counts['minor']} menores{reset} · "
        f"{dim}{counts['nit']} nit{reset}"
    )

    unrev = list(
        unreviewed_files if unreviewed_files is not None else (walkthrough.unreviewed_files if walkthrough else [])
    )
    if unrev:
        lines.append("")
        lines.append(
            f"{yellow}{bold}⚠️ {len(unrev)} archivo(s) sin revisar (el backend falló o se excedió el presupuesto):{reset}"
        )
        lines.extend(f"   - {u}" for u in unrev)

    if not findings:
        lines.append("")
        if unrev:
            lines.append(
                f"{yellow}Sin comentarios de la IA en lo revisado (0 comentarios); falta revisar lo de arriba.{reset}"
            )
        else:
            lines.append(f"{green}✅ Sin comentarios de la IA (0 comentarios).{reset}")
    else:
        lines.append("")
        lines.append(f"{bold}--- DETALLE DE COMENTARIOS ---{reset}")
        for f in findings:
            sev = f.severity.upper()
            if sev == "CRITICAL":
                badge = f"{red}{bold}[CRITICAL]{reset}"
            elif sev == "MAJOR":
                badge = f"{yellow}{bold}[MAJOR]{reset}"
            elif sev == "MINOR":
                badge = f"{cyan}[MINOR]{reset}"
            else:
                badge = f"{dim}[NIT]{reset}"

            lines.append(f"{badge} {bold}{f.file}:{f.line_start}-{f.line_end}{reset} ({f.category})")
            lines.append(f"   {bold}{f.title}{reset}")
            lines.append(f"   {dim}{f.body}{reset}")
            lines.append(f"   Evidencia: {dim}`{f.evidence}`{reset}")
            lines.append("")

    lines.append(f"{bold}{magenta}==========================================================================={reset}")
    return "\n".join(lines)
