"""
reviewer/engine.py — Orquestador Unificado de Auditoría
========================================================
Ejecuta la pinza de juicio (Orion Blade + Orion Aegis) en paralelo,
consulta la memoria de fallos y genera el reporte consolidado para GitHub y Discord.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

try:
    import discord
except ImportError:
    discord = None  # type: ignore[assignment]
import config

from .aegis_secops import evaluate_aegis_secops
from .blade_architect import evaluate_blade_architect
from .sonar_client import fetch_sonar_summary, map_repo_to_project_key

logger = logging.getLogger("orionXn.reviewer.engine")


def get_failure_lessons_context() -> str:
    """Consulta lecciones preventivas relevantes desde failure_memory.db."""
    try:
        data_dir = getattr(config, "DATA_DIR", "data")
        db_path = Path(data_dir) / "failure_memory.db"
        if not db_path.exists():
            # Buscar en directorio actual
            db_path = Path("failure_memory.db")

        if db_path.exists():
            with sqlite3.connect(db_path, timeout=30.0) as conn:
                cur = conn.cursor()
                cur.execute("SELECT error_signature, prevention_rule FROM failure_memory ORDER BY id DESC LIMIT 5")
                rows = cur.fetchall()
                if rows:
                    return "\n".join([f"• ⚠️ **[{r[0]}]**: {r[1]}" for r in rows])
    except Exception as e:
        logger.debug(f"No se pudo consultar failure_memory: {e}")
    return ""


def extract_declared_dependencies(manifests: Optional[Dict[str, Any]]) -> Set[str]:
    """Extrae nombres de dependencias declaradas desde package.json, pyproject.toml, etc."""
    deps: Set[str] = set()
    if not manifests or not isinstance(manifests, dict):
        return deps

    for fname, content in manifests.items():
        if fname.endswith(".json"):
            parsed = content if isinstance(content, dict) else None
            if parsed is None and isinstance(content, str):
                with contextlib.suppress(Exception):
                    parsed = json.loads(content)
            if isinstance(parsed, dict):
                for sec in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
                    sec_dict = parsed.get(sec, {})
                    if isinstance(sec_dict, dict):
                        deps.update(sec_dict.keys())
        elif isinstance(content, str):
            for line in content.splitlines():
                clean_line = line.strip()
                if clean_line and not clean_line.startswith("#"):
                    m = re.match(r"^([a-zA-Z0-9_\-\.]+)", clean_line)
                    if m:
                        deps.add(m.group(1).lower())
    return deps


def extract_diff_paths(diff_text: str) -> Set[str]:
    """Rutas de archivos modificados según las cabeceras '+++ b/<ruta>' del diff."""
    return {m.group(1).strip() for m in re.finditer(r"^\+\+\+ b/(.+)$", diff_text, re.MULTILINE)}


def filter_sonar_issues(issues: List[Dict[str, Any]], paths: Set[str]) -> List[Dict[str, Any]]:
    """Conserva solo los issues de SonarQube que pertenecen a archivos tocados por el diff."""
    return [i for i in issues if i.get("component") in paths]


def build_sonar_section(sonar: Optional[Dict[str, Any]]) -> str:
    """Sección Markdown con el Quality Gate y métricas del proyecto en SonarQube."""
    if not sonar:
        return ""
    qg = sonar.get("quality_gate", {})
    m = sonar.get("measures", {})
    icon = "🟢" if qg.get("passed") else "🔴"
    return f"""

---
### 📊 SonarQube Quality Gate: {icon} {qg.get("status", "UNKNOWN")}
- **Bugs:** `{m.get("bugs", "0")}` | **Vulnerabilidades:** `{m.get("vulnerabilities", "0")}` | **Hotspots:** `{m.get("security_hotspots", "0")}` | **Code Smells:** `{m.get("code_smells", "0")}`
- **Deuda técnica:** `{m.get("technical_debt_hours", 0)}h` | **Duplicación:** `{m.get("duplicated_lines_density", "0")}%`
- [Ver dashboard]({sonar.get("dashboard_url", "")})"""


async def run_unified_audit(
    repo: str,
    commit_sha: str = "",
    branch: str = "",
    author: str = "",
    diff_text: str = "",
    files: Optional[Dict[str, str]] = None,
    findings: Optional[Dict[str, Any]] = None,
    oxlint_diagnostics: Optional[List[Dict[str, Any]]] = None,
    pr_number: Optional[int] = None,
    pr_url: str = "",
    manifests: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Ejecuta en paralelo la auditoría de Orion Blade y Orion Aegis,
    y genera parches de remediación (De-Slop & Auto-Hardening) con OmniRoute si se adjuntan archivos.
    Apalancado en Oxlint, Context7 y tgrep para análisis estático y blindaje anti-alucinaciones.
    """
    t0 = time.time()
    logger.info(f"🚀 [Orion Reviewer] Iniciando auditoría unificada en '{repo}' (Commit: {commit_sha[:7]})")

    declared_dependencies = extract_declared_dependencies(manifests)
    if declared_dependencies:
        logger.info(
            f"📦 [Orion Reviewer] Identificadas {len(declared_dependencies)} dependencias declaradas en manifiestos del proyecto."
        )

    # 0. Si no se recibieron diagnósticos de Oxlint desde el CI, Orion los ejecuta directamente con su binario nativo
    if not oxlint_diagnostics and files and isinstance(files, dict):
        try:
            from .remediator import run_oxlint_diagnostics

            local_diags = []
            for f_path, content in list(files.items())[:6]:
                if content and f_path.endswith((".ts", ".tsx", ".js", ".jsx")):
                    diags = run_oxlint_diagnostics(content, f_path)
                    for d in diags:
                        d["file"] = f_path
                        local_diags.append(d)
            if local_diags:
                oxlint_diagnostics = local_diags
                logger.info(
                    f"⚡ [Orion Engine] Oxlint ejecutado autónomamente: {len(oxlint_diagnostics)} diagnósticos identificados."
                )
        except Exception as ox_err:
            logger.debug(f"No se pudo ejecutar Oxlint localmente: {ox_err}")

    # 1. Issues abiertos de SonarQube (solo los de archivos del diff). None si el servidor no responde.
    sonar = await fetch_sonar_summary(map_repo_to_project_key(repo))
    diff_paths = extract_diff_paths(diff_text)
    sonar_issues = {
        k: filter_sonar_issues(sonar.get(k, []), diff_paths) if sonar else []
        for k in ("code_smells", "vulnerabilities", "security_hotspots")
    }

    # 2. Ejecución concurrente de Blade y Aegis (Oxlint, SonarQube, Semgrep y Manifiestos SCA integrados)
    blade_task = asyncio.create_task(
        evaluate_blade_architect(
            repo,
            diff_text,
            author,
            oxlint_diagnostics=oxlint_diagnostics,
            sonar_code_smells=sonar_issues["code_smells"],
            sonar_measures=sonar.get("measures") if sonar else None,
        )
    )
    aegis_task = asyncio.create_task(
        evaluate_aegis_secops(
            repo,
            diff_text,
            author,
            manifests=manifests,
            files=files,
            sonar_vulnerabilities=sonar_issues["vulnerabilities"],
            sonar_hotspots=sonar_issues["security_hotspots"],
        )
    )

    blade_res, aegis_res = await asyncio.gather(blade_task, aegis_task)

    # 2. Remediación quirúrgica en archivos (Blade De-Slop & Aegis Hardening vía OmniRoute)
    patches: Dict[str, str] = {}
    if files and isinstance(files, dict):
        from .remediator import remediate_with_omniroute

        remediation_tasks = []
        target_paths = []

        for f_path, content in list(files.items())[:6]:  # Límite seguro de 6 archivos concurrentes
            if not content or not f_path.endswith((".ts", ".tsx", ".js", ".jsx", ".py")):
                continue
            # Combinar hallazgos precalculados (tgrep/git grep) o heurísticos
            file_findings = []
            if findings and isinstance(findings, dict) and f_path in findings:
                file_findings.extend(findings[f_path])

            if not file_findings:
                if "SOBRE-INGENIERÍA" in blade_res.get("critique_markdown", "") or "any" in content:
                    file_findings.append(
                        {
                            "category": "WEAK_TYPING",
                            "message": "Tipado laxo 'any' detectado. Sustituir por interfaces o genéricos estrictos.",
                        }
                    )
                if "catch" in content or "except" in content:
                    file_findings.append(
                        {"category": "HARDENING", "message": "Asegurar manejo de excepciones robusto sin swallow."}
                    )

            target_paths.append((f_path, content))
            remediation_tasks.append(
                remediate_with_omniroute(f_path, content, file_findings, declared_dependencies=declared_dependencies)
            )

        if remediation_tasks:
            remediated_results = await asyncio.gather(*remediation_tasks, return_exceptions=True)
            for (f_path, orig_content), cleaned in zip(target_paths, remediated_results, strict=False):
                if isinstance(cleaned, str) and cleaned.strip() and cleaned.strip() != orig_content.strip():
                    from .remediator import validate_code_integrity

                    is_valid, reason = validate_code_integrity(
                        orig_content, cleaned, f_path, declared_dependencies=declared_dependencies
                    )
                    if is_valid:
                        patches[f_path] = cleaned
                        logger.info(f"✨ [Blade & Aegis] Parche de remediación validado para: {f_path}")
                    else:
                        logger.warning(f"🛡️ [Blade & Aegis] Parche para '{f_path}' descartado por integridad: {reason}")

    # 2b. Incorporar parches de dependencias vulnerables (Aegis SCA OSV.dev)
    cve_patches = aegis_res.get("cve_patches", {})
    if cve_patches and isinstance(cve_patches, dict):
        for m_path, m_content in cve_patches.items():
            if m_content:
                patches[m_path] = m_content
                logger.info(f"🛡️ [Aegis SCA] Parche de actualización CVE incorporado para manifiesto: {m_path}")

    # 3. Evaluación de veredicto global
    is_critical = blade_res.get("status") == "CRITICAL" or aegis_res.get("status") == "CRITICAL"
    has_warn = blade_res.get("status") == "WARN" or aegis_res.get("status") == "WARN"

    if is_critical:
        global_verdict = "FAIL"
        badge = "🔴 RECHAZADO (CRITICAL)"
    elif has_warn:
        global_verdict = "WARN"
        badge = "⚠️ ADVERTENCIA (REVISIÓN REQUERIDA)"
    else:
        global_verdict = "PASS"
        badge = "🟢 APROBADO (ÓPTIMO Y BLINDADO)"

    # Memoria de fallos
    failure_lessons = get_failure_lessons_context()
    lessons_section = ""
    if failure_lessons:
        lessons_section = f"\n\n---\n### 🧠 Memoria de Fallos Histórica del Proyecto\n{failure_lessons}"

    # Sección de Remediaciones Aplicadas
    patches_section = ""
    if patches:
        patches_list = "\n".join([f"- 🛠️ `{p}` *(Saneado por OmniRoute Gemini Flash High)*" for p in patches])
        patches_section = f"""

---
### 🛡️ Remediaciones Quirúrgicas de Blade & Aegis (Listas para PR):
{patches_list}
*Estos cambios fueron aplicados directamente en el código de los archivos.*"""

    # Construir Markdown unificado para GitHub
    target_ref = f"PR #{pr_number}" if pr_number else f"Commit `{commit_sha[:7]}`"
    markdown_report = f"""# 🛰️ Orion Audit Report • {target_ref}
**Veredicto Global:** {badge}
**Repositorio:** `{repo}` | **Rama:** `{branch or "default"}` | **Autor:** `{author or "Desarrollador"}`

---

{blade_res.get("critique_markdown", "")}

---

{aegis_res.get("critique_markdown", "")}{build_sonar_section(sonar)}{patches_section}
{lessons_section}

---
*Dictamen emitido por el Núcleo Autónomo Orion (Blade & Aegis) • Protocolo Judgment Day con OmniRoute.*
"""

    elapsed = round(time.time() - t0, 2)

    return {
        "status": "success",
        "global_verdict": global_verdict,
        "badge": badge,
        "repo": repo,
        "commit_sha": commit_sha,
        "branch": branch,
        "author": author,
        "elapsed_seconds": elapsed,
        "blade": blade_res,
        "aegis": aegis_res,
        "sonar": sonar,
        "patches": patches,
        "markdown_report": markdown_report,
    }


def build_discord_embed(audit_result: Dict[str, Any], pr_url: str = "") -> discord.Embed:
    """Construye un Embed elegante y técnico de Discord con el resultado de la auditoría."""
    verdict = audit_result.get("global_verdict", "WARN")
    repo = audit_result.get("repo", "Repositorio")
    commit_sha = audit_result.get("commit_sha", "")[:7]
    author = audit_result.get("author", "Nero")
    elapsed = audit_result.get("elapsed_seconds", 0)

    if verdict == "PASS":
        color = discord.Color.green()
    elif verdict == "WARN":
        color = discord.Color.gold()
    else:
        color = discord.Color.red()

    title = f"🔬 [Orion Audit] {repo} • {commit_sha or 'Push'}"
    embed = discord.Embed(
        title=title,
        url=pr_url or None,
        description=f"**Veredicto:** `{audit_result.get('badge', verdict)}`\n**Autor:** `{author}` | **Tiempo:** `{elapsed}s`",
        color=color,
    )

    blade = audit_result.get("blade", {})
    aegis = audit_result.get("aegis", {})

    embed.add_field(
        name="🗡️ Orion Blade [Architect]",
        value=f"**Estado:** `{blade.get('status', 'N/A')}`\nLíneas analizadas: `+{blade.get('added_lines', 0)}`",
        inline=True,
    )

    cve_count = len(aegis.get("cve_findings", []))
    cve_info = f"\nVulnerabilidades CVE: `{cve_count}`" if cve_count else ""
    semgrep_count = len(aegis.get("semgrep_findings", []))
    cve_info += f"\nHallazgos Semgrep: `{semgrep_count}`" if semgrep_count else ""
    embed.add_field(
        name="🛡️ Orion Aegis [SecOps]",
        value=f"**Estado:** `{aegis.get('status', 'N/A')}`\nFugas de secretos: `{aegis.get('secrets_found', 0)}`{cve_info}",
        inline=True,
    )

    # Extracto breve
    blade_extract = blade.get("critique_markdown", "").splitlines()
    summary_blade = next((line for line in blade_extract if "Ratio de Esbeltez" in line), "Análisis completado.")
    embed.add_field(name="📉 Resumen de Esbeltez", value=summary_blade[:200], inline=False)

    embed.set_footer(text="Orion Mesh • Blade & Aegis Dual Evaluator")
    return embed
