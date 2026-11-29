#!/usr/bin/env python3
"""
Custom Skill: sonarqube_suite
Integración de SonarQube para OrionXn:
Permite a Orion consultar estado del servidor, Quality Gates, métricas y problemas de código en proyectos.
"""

import logging
import os
from typing import Any, Dict, Optional, Tuple

import requests

logger = logging.getLogger("orionXn.skills.sonarqube")

SONAR_URL = os.getenv("SONARQUBE_HOST", os.getenv("SONARQUBE_CLI_SERVER", "http://127.0.0.1:9000")).rstrip("/")
SONAR_TOKEN = os.getenv("SONARQUBE_TOKEN") or os.getenv("SONARQUBE_CLI_TOKEN", "")

SEVERITY_EMOJI_MAP: Dict[str, str] = {
    "BLOCKER": "🔴",
    "CRITICAL": "🔴",
    "MAJOR": "🟡",
    "MINOR": "⚪",
    "INFO": "⚪",
}


def _get_auth() -> Tuple[str, str]:
    if SONAR_TOKEN:
        return (SONAR_TOKEN, "")
    user = os.getenv("SONARQUBE_USER", "admin")
    password = os.getenv("SONARQUBE_PASSWORD", "admin")
    return (user, password)


def _handle_server_status(sonar_url: str, auth: Tuple[str, str], headers: Dict[str, str], timeout: int) -> str:
    url = f"{sonar_url}/api/system/status"
    resp = requests.get(url, auth=auth, headers=headers, timeout=timeout)
    if resp.status_code != 200:
        return f"❌ [SonarQube] Error HTTP {resp.status_code} al consultar estado: {resp.text}"
    data = resp.json()
    status = data.get("status", "UNKNOWN")
    version = data.get("version", "N/A")
    server_id = data.get("id", "N/A")
    emoji = "🟢" if status == "UP" else "🟡"
    return (
        f"{emoji} **SonarQube Server Status**\n"
        f"• **Estado:** `{status}`\n"
        f"• **Versión:** `{version}`\n"
        f"• **Server ID:** `{server_id}`\n"
        f"• **Endpoint:** `{sonar_url}`"
    )


def _handle_quality_gate(
    sonar_url: str, project_key: str, auth: Tuple[str, str], headers: Dict[str, str], timeout: int
) -> str:
    url = f"{sonar_url}/api/qualitygates/project_status?projectKey={project_key}"
    resp = requests.get(url, auth=auth, headers=headers, timeout=timeout)
    if resp.status_code != 200:
        return f"❌ [SonarQube] Error al consultar Quality Gate para '{project_key}': HTTP {resp.status_code}"
    data = resp.json()
    qg = data.get("projectStatus", {})
    status = qg.get("status", "UNKNOWN")
    emoji = "🟢 PASÓ" if status == "OK" else "🔴 FALLÓ"

    conditions = qg.get("conditions", [])
    cond_lines = []
    for c in conditions:
        c_status = "✅" if c.get("status") == "OK" else "❌"
        metric = c.get("metricKey", "")
        actual = c.get("actualValue", "N/A")
        error_thresh = c.get("errorThreshold", "N/A")
        cond_lines.append(f"  {c_status} `{metric}`: {actual} (umbral error: {error_thresh})")

    details = "\n".join(cond_lines) if cond_lines else "  *(Sin condiciones específicas reportadas)*"
    return (
        f"🛡️ **Quality Gate — Proyecto `{project_key}`**\n"
        f"• **Resultado Global:** {emoji} (`{status}`)\n"
        f"• **Condiciones:**\n{details}\n"
        f"🔗 **Dashboard:** <{sonar_url}/dashboard?id={project_key}>"
    )


def _handle_project_measures(
    sonar_url: str, project_key: str, auth: Tuple[str, str], headers: Dict[str, str], timeout: int
) -> str:
    metrics = (
        "bugs,vulnerabilities,code_smells,security_hotspots,"
        "duplicated_lines_density,ncloc,cognitive_complexity,sqale_index"
    )
    url = f"{sonar_url}/api/measures/component?component={project_key}&metricKeys={metrics}"
    resp = requests.get(url, auth=auth, headers=headers, timeout=timeout)
    if resp.status_code != 200:
        return f"❌ [SonarQube] Error consultando métricas de '{project_key}': HTTP {resp.status_code}"

    data = resp.json()
    comp = data.get("component", {})
    measures = {m.get("metric"): m.get("value") for m in comp.get("measures", [])}

    ncloc = measures.get("ncloc", "0")
    bugs = measures.get("bugs", "0")
    vulns = measures.get("vulnerabilities", "0")
    smells = measures.get("code_smells", "0")
    hotspots = measures.get("security_hotspots", "0")
    duplication = measures.get("duplicated_lines_density", "0")
    complexity = measures.get("cognitive_complexity", "0")
    debt_mins = int(measures.get("sqale_index", 0))
    debt_hours = round(debt_mins / 60, 1)

    vulns_badge = f"🟢 {vulns}" if vulns == "0" else f"🔴 {vulns}"
    hotspots_badge = f"🟢 {hotspots}" if hotspots == "0" else f"🟡 {hotspots}"
    bugs_badge = "🟢 0" if bugs == "0" else f"🟡 {bugs}"

    return (
        f"📊 **Métricas de Código — `{comp.get('name', project_key)}`**\n"
        f"• **Líneas de Código (NCLOC):** `{ncloc}`\n"
        f"• **Vulnerabilidades:** `{vulns_badge}`\n"
        f"• **Security Hotspots:** `{hotspots_badge}`\n"
        f"• **Bugs Detectados:** `{bugs_badge}`\n"
        f"• **Code Smells:** `{smells}`\n"
        f"• **Complejidad Cognitiva:** `{complexity}`\n"
        f"• **Líneas Duplicadas:** `{duplication}%`\n"
        f"• **Deuda Técnica Acumulada:** `{debt_hours} horas` (~{round(debt_hours/8, 1)} días laborables)\n"
        f"🔗 **Ver en SonarQube:** <{sonar_url}/dashboard?id={project_key}>"
    )


def _build_issue_line(index: int, iss: Dict[str, Any], project_key: str) -> str:
    rule = iss.get("rule", "")
    sev = iss.get("severity", "")
    comp = iss.get("component", "").replace(f"{project_key}:", "")
    line = iss.get("line", "?")
    msg = iss.get("message", "")
    emoji = SEVERITY_EMOJI_MAP.get(sev, "⚪")
    return f"{index}. {emoji} **[{sev}]** `{comp}:{line}`\n   ↳ *{msg}* (`{rule}`)"


def _handle_list_issues(
    sonar_url: str,
    project_key: str,
    issue_type: Optional[str],
    severity: Optional[str],
    limit: int,
    auth: Tuple[str, str],
    headers: Dict[str, str],
    timeout: int,
) -> str:
    clamped_limit = max(1, min(limit, 50))
    params = [
        f"componentKeys={project_key}",
        f"ps={clamped_limit}",
        "resolved=false",
    ]
    if issue_type:
        params.append(f"types={issue_type.upper()}")
    if severity:
        params.append(f"severities={severity.upper()}")

    url = f"{sonar_url}/api/issues/search?{'&'.join(params)}"
    resp = requests.get(url, auth=auth, headers=headers, timeout=timeout)
    if resp.status_code != 200:
        return f"❌ [SonarQube] Error buscando issues de '{project_key}': HTTP {resp.status_code}"

    data = resp.json()
    total = data.get("total", 0)
    issues = data.get("issues", [])

    if not issues:
        return f"✨ No se encontraron problemas abiertos con los filtros indicados para `{project_key}`."

    lines = [f"🔍 **Problemas Abiertos en `{project_key}`** (Mostrando {len(issues)} de {total}):\n"]
    for i, iss in enumerate(issues, 1):
        lines.append(_build_issue_line(i, iss, project_key))

    return "\n".join(lines)


def execute(
    action: str,
    project_key: str = "mvdiegosilva",
    issue_type: Optional[str] = None,
    severity: Optional[str] = None,
    limit: int = 10,
    **kwargs,
) -> str:
    """
    Punto de entrada de ejecución del custom skill sonarqube_suite para OrionXn.
    """
    act = (action or "").strip().lower()
    auth = _get_auth()
    headers = {"Accept": "application/json"}
    timeout = 10

    handlers = {
        "server_status": lambda: _handle_server_status(SONAR_URL, auth, headers, timeout),
        "quality_gate": lambda: _handle_quality_gate(SONAR_URL, project_key, auth, headers, timeout),
        "project_measures": lambda: _handle_project_measures(SONAR_URL, project_key, auth, headers, timeout),
        "list_issues": lambda: _handle_list_issues(
            SONAR_URL, project_key, issue_type, severity, limit, auth, headers, timeout
        ),
    }

    handler = handlers.get(act)
    if not handler:
        return (
            f"❌ Acción '{action}' desconocida.\n"
            "Opciones válidas: `server_status`, `quality_gate`, `project_measures`, `list_issues`."
        )

    try:
        return handler()
    except requests.exceptions.ConnectionError:
        return f"🔌 [SonarQube] No se pudo conectar al servidor en `{SONAR_URL}`. Verifica que el contenedor Docker esté activo."
    except Exception as e:
        logger.exception("Error ejecutando sonarqube_suite: %s", e)
        return f"❌ Error ejecutando sonarqube_suite: {str(e)}"
