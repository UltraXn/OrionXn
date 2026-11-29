"""
reviewer/sonar_client.py — Cliente Asíncrono de SonarQube para Orion Reviewer
=============================================================================
Conecta de forma no bloqueante a la API REST de SonarQube para extraer:
- Estado de Quality Gate
- Métricas de calidad y deuda técnica
- Issues activos clasificados (Code Smells, Vulnerabilidades, Hotspots, Bugs)
"""

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

try:
    import aiohttp
except ImportError:
    aiohttp = None

import json
import urllib.request

logger = logging.getLogger("orionXn.reviewer.sonar")

SONAR_DEFAULT_URL = "http://127.0.0.1:9000"

# Mapeo canónico de repositorios conocidos a claves de proyecto en SonarQube
PROJECT_KEY_MAP = {
    "veticlinic-pro": "mvdiegosilva",
    "ultraxn/veticlinic-pro": "mvdiegosilva",
    "nacho/veticlinic-pro": "mvdiegosilva",
    "orionxn": "orionxn",
    "ultraxn/orionxn": "orionxn",
}


def get_sonar_config() -> Tuple[str, Optional[str]]:
    """Obtiene la URL base y el token de SonarQube desde variables de entorno."""
    url = os.getenv("SONARQUBE_HOST", os.getenv("SONARQUBE_CLI_SERVER", SONAR_DEFAULT_URL)).rstrip("/")
    token = os.getenv("SONARQUBE_TOKEN", os.getenv("SONARQUBE_CLI_TOKEN", "")).strip() or None
    return url, token


def map_repo_to_project_key(repo: str) -> str:
    """Resuelve la clave de proyecto en SonarQube a partir del nombre o path del repositorio."""
    if not repo:
        return "mvdiegosilva"
    clean_repo = repo.strip().lower()
    if clean_repo.endswith(".git"):
        clean_repo = clean_repo[:-4]
    if "github.com/" in clean_repo:
        clean_repo = clean_repo.split("github.com/")[-1]

    if clean_repo in PROJECT_KEY_MAP:
        return PROJECT_KEY_MAP[clean_repo]
    base_name = clean_repo.split("/")[-1]
    return PROJECT_KEY_MAP.get(base_name, base_name)


DEFAULT_REQUEST_TIMEOUT_SECONDS = 5


async def _get_json_aiohttp(url: str, token: Optional[str]) -> Optional[Dict[str, Any]]:
    """Realiza una petición GET asíncrona usando aiohttp con timeout interno configurado."""
    auth = aiohttp.BasicAuth(token, "") if token else aiohttp.BasicAuth("admin", "admin")
    client_timeout = aiohttp.ClientTimeout(total=DEFAULT_REQUEST_TIMEOUT_SECONDS)
    async with (
        aiohttp.ClientSession(timeout=client_timeout) as session,
        session.get(url, auth=auth, headers={"Accept": "application/json"}) as resp,
    ):
        if resp.status == 200:
            return await resp.json()
        logger.debug(f"SonarQube HTTP {resp.status} en {url}")
        return None


def _get_json_urllib(url: str, token: Optional[str]) -> Optional[Dict[str, Any]]:
    """Fallback con urllib sincrónico envuelto en asyncio.to_thread."""
    import base64

    req = urllib.request.Request(url, headers={"Accept": "application/json"})  # noqa: S310 (host de SONARQUBE_HOST)
    auth_str = f"{token}:" if token else "admin:admin"
    encoded = base64.b64encode(auth_str.encode("utf-8")).decode("ascii")
    req.add_header("Authorization", f"Basic {encoded}")
    try:
        with urllib.request.urlopen(req, timeout=DEFAULT_REQUEST_TIMEOUT_SECONDS) as resp:  # noqa: S310
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        logger.debug(f"Error consultando SonarQube ({url}): {e}")
    return None


async def _fetch_sonar_endpoint(endpoint: str) -> Optional[Dict[str, Any]]:
    """Consulta un endpoint específico de SonarQube."""
    base_url, token = get_sonar_config()
    full_url = f"{base_url}{endpoint}"
    try:
        if aiohttp:
            return await _get_json_aiohttp(full_url, token)
        return await asyncio.to_thread(_get_json_urllib, full_url, token)
    except Exception as e:
        logger.debug(f"No se pudo consultar SonarQube en {full_url}: {e}")
        return None


def _parse_quality_gate(qg_data: Optional[Dict[str, Any]]) -> Tuple[str, bool, List[Dict[str, Any]]]:
    """Extrae el estado, resultado booleano y condiciones del Quality Gate."""
    if not qg_data or not isinstance(qg_data, dict):
        return "UNKNOWN", True, []
    ps = qg_data.get("projectStatus", {})
    status = ps.get("status", "UNKNOWN")
    conditions = [
        {
            "metric": c.get("metricKey", ""),
            "status": c.get("status", ""),
            "passed": c.get("status") == "OK",
            "actual": c.get("actualValue", "N/A"),
            "threshold": c.get("errorThreshold", "N/A"),
        }
        for c in ps.get("conditions", [])
    ]
    return status, status == "OK", conditions


def _parse_measures(meas_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Normaliza y extrae las métricas numéricas y deuda técnica de SonarQube."""
    if not meas_data or not isinstance(meas_data, dict):
        return {}
    comp = meas_data.get("component", {})
    raw_measures = {m.get("metric"): m.get("value") for m in comp.get("measures", [])}
    debt_mins = int(raw_measures.get("sqale_index", 0) or 0)
    return {
        "ncloc": raw_measures.get("ncloc", "0"),
        "bugs": raw_measures.get("bugs", "0"),
        "vulnerabilities": raw_measures.get("vulnerabilities", "0"),
        "code_smells": raw_measures.get("code_smells", "0"),
        "security_hotspots": raw_measures.get("security_hotspots", "0"),
        "duplicated_lines_density": raw_measures.get("duplicated_lines_density", "0"),
        "cognitive_complexity": raw_measures.get("cognitive_complexity", "0"),
        "technical_debt_hours": round(debt_mins / 60, 1),
    }


def _classify_issues(
    issues_data: Optional[Dict[str, Any]], project_key: str
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Clasifica los issues reportados en Code Smells, Vulnerabilidades, Hotspots y Bugs."""
    code_smells: List[Dict[str, Any]] = []
    vulnerabilities: List[Dict[str, Any]] = []
    security_hotspots: List[Dict[str, Any]] = []
    bugs: List[Dict[str, Any]] = []

    if not issues_data or not isinstance(issues_data, dict):
        return code_smells, vulnerabilities, security_hotspots, bugs

    category_map = {
        "CODE_SMELL": code_smells,
        "VULNERABILITY": vulnerabilities,
        "SECURITY_HOTSPOT": security_hotspots,
        "BUG": bugs,
    }

    for iss in issues_data.get("issues", []):
        itype = iss.get("type", "").upper()
        item = {
            "key": iss.get("key"),
            "rule": iss.get("rule", ""),
            "severity": iss.get("severity", ""),
            "component": iss.get("component", "").replace(f"{project_key}:", ""),
            "line": iss.get("line"),
            "message": iss.get("message", ""),
            "debt": iss.get("debt", ""),
        }
        target_list = category_map.get(itype)
        if target_list is not None:
            target_list.append(item)

    return code_smells, vulnerabilities, security_hotspots, bugs


def format_sonar_issues(issues: Optional[List[Dict[str, Any]]], limit: int = 15) -> str:
    """Formatea issues de SonarQube como lista Markdown (para prompts y reportes)."""
    return "\n".join(
        f"- 📊 [{i.get('severity', '')}] `{i.get('component', '')}:{i.get('line') or '?'}`: "
        f"{i.get('message', '')} (regla: `{i.get('rule', '')}`)"
        for i in (issues or [])[:limit]
    )


async def fetch_sonar_summary(project_key: str) -> Optional[Dict[str, Any]]:
    """
    Obtiene un resumen atómico y estructurado del estado de un proyecto en SonarQube.
    Incluye: Quality Gate, Métricas clave y problemas abiertos clasificados.
    """
    base_url, _ = get_sonar_config()
    if not project_key:
        return None

    metrics_str = (
        "bugs,vulnerabilities,code_smells,security_hotspots,"
        "duplicated_lines_density,ncloc,cognitive_complexity,sqale_index"
    )
    qg_task = _fetch_sonar_endpoint(f"/api/qualitygates/project_status?projectKey={project_key}")
    meas_task = _fetch_sonar_endpoint(f"/api/measures/component?component={project_key}&metricKeys={metrics_str}")
    issues_task = _fetch_sonar_endpoint(f"/api/issues/search?componentKeys={project_key}&resolved=false&ps=50")

    qg_data, meas_data, issues_data = await asyncio.gather(qg_task, meas_task, issues_task, return_exceptions=True)

    qg_dict = qg_data if isinstance(qg_data, dict) else None
    meas_dict = meas_data if isinstance(meas_data, dict) else None
    issues_dict = issues_data if isinstance(issues_data, dict) else None

    if not qg_dict and not meas_dict and not issues_dict:
        return None

    qg_status, qg_passed, qg_conditions = _parse_quality_gate(qg_dict)
    measures = _parse_measures(meas_dict)
    code_smells, vulnerabilities, security_hotspots, bugs = _classify_issues(issues_dict, project_key)

    return {
        "project_key": project_key,
        "sonar_url": base_url,
        "dashboard_url": f"{base_url}/dashboard?id={project_key}",
        "quality_gate": {
            "status": qg_status,
            "passed": qg_passed,
            "conditions": qg_conditions,
        },
        "measures": measures,
        "code_smells": code_smells,
        "vulnerabilities": vulnerabilities,
        "security_hotspots": security_hotspots,
        "bugs": bugs,
        "total_issues": len(code_smells) + len(vulnerabilities) + len(security_hotspots) + len(bugs),
    }
