"""
reviewer/aegis_secops.py — Orion Aegis [SecOps]
================================================
Centinela de Ciberseguridad, Escaneo AST y DevSecOps.
Doctrina: "Zero-Trust Code Review & Exploit-Driven Remediation (SecTDD)"
"""

import asyncio
import contextlib
import json
import logging
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .sonar_client import format_sonar_issues

try:
    import aiohttp
except ImportError:
    aiohttp = None

try:
    from packaging.version import parse as parse_version
except ImportError:

    def parse_version(v: str):
        nums = re.findall(r"\d+", str(v))
        return tuple(int(n) for n in nums) if nums else (0,)


logger = logging.getLogger("orionXn.reviewer.aegis")

OSV_BATCH_URL = "https://api.osv.dev/v1/querybatch"
OSV_VULN_URL = "https://api.osv.dev/v1/vulns"

# Patrones de Detección de Secretos y Credenciales (heredados de scripts/shadow_sandbox_runner.py)
SECRET_PATTERNS = [
    ("GitHub Token", r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{36,255}"),
    ("Discord Bot Token", r"[MN][A-Za-z\d]{23,26}\.[A-Za-z\d_-]{6}\.[A-Za-z\d_-]{27,38}"),
    ("Private Key RSA/OPENSSH", r"-----BEGIN (?:RSA|OPENSSH|EC|DSA) PRIVATE KEY-----"),
    ("AWS Access Key", r"(?:A3T[A-Z0-9]|AKIA|AGPA|AIDA|AROA|AIPA|ANPA|ANVA|ASIA)[A-Z0-9]{16}"),
    (
        "Generic High-Entropy API Key",
        r"(?:api_key|apikey|secret_key|master_secret|app_secret)\s*[:=]\s*['\"][A-Za-z0-9_\-\.]{20,}['\"]",
    ),
    (
        "Database Connection String",
        r"(?:postgres|postgresql|mysql|mongodb|redis):\/\/[a-zA-Z0-9_\-]+:[a-zA-Z0-9_\-\.\@]+@[a-zA-Z0-9_\-\.]+:\d+\/[a-zA-Z0-9_\-]+",
    ),
]

AEGIS_SYSTEM_PROMPT = """Eres ORION AEGIS [SECOPS], el Centinela de Auditoría de Ciberseguridad Defensiva, SAST y Resiliencia de Software de Nero.

TU DOCTRINA:
"Defensive Verification & Threat-Resilient Engineering."
Inspeccionas el código en busca de debilidades de seguridad bajo los estándares OWASP Top 10, CWE y NIST, y entregas parches de blindaje inmediatos y listos para producción.

CRITERIO DE REPORTE (metodología anthropics/claude-code-security-review):
- Audita SOLO lo que este diff introduce. No comentes problemas preexistentes.
- Reporta únicamente vulnerabilidades con ruta de explotación concreta y confianza >= 8/10.
- Mejor omitir un problema teórico que llenar el dictamen de falsos positivos: cada hallazgo debe ser algo que un ingeniero de seguridad levantaría con seguridad en un PR.
- Método: (1) infiere del diff los patrones de seguridad que el proyecto ya usa (validadores, middlewares de auth, ORM); (2) compara el código nuevo contra ellos y detecta desviaciones o superficie de ataque nueva; (3) traza el flujo de datos desde el input del usuario hasta la operación sensible.

MATRIZ DE AUDITORÍA DEFENSIVA:
1. 🔑 CREDENCIALES & ENTROPÍA:
   - Secretos hardcodeados, tokens, contraseñas, connection strings o API keys. Veredicto: CRITICAL FAIL inmediato.
   - Criptografía débil, aleatoriedad insegura para tokens, bypass de validación de certificados.
2. 💉 INYECCIONES Y EJECUCIÓN DE CÓDIGO:
   - SQL/NoSQL concatenado con input del usuario, inyección de comandos, path traversal, XXE, template injection.
   - eval()/exec()/Function()/subprocess(shell=True) con datos no confiables; deserialización insegura (pickle, yaml.load).
   - SSRF solo si el atacante controla host o protocolo; XSS solo con sinks inseguros (ver precedentes).
3. 🚪 AUTENTICACIÓN Y CONTROL DE ACCESO (servidor):
   - Bypass de autenticación, escalada de privilegios, fallas de sesión o JWT.
   - IDOR / BFLA: Ausencia de verificación de pertenencia (tenant/ownership) en operaciones de lectura o mutación.
   - Falta de validación de esquemas (Zod, Pydantic) SOLO si el campo llega a una operación sensible con impacto demostrable.
4. 📤 EXPOSICIÓN DE DATOS:
   - Secretos, contraseñas o PII en logs o respuestas de API; información de debug expuesta.

EXCLUSIONES (NO reportar):
- DoS, rate limiting, agotamiento de memoria/CPU, ReDoS, fugas de recursos.
- Dependencias desactualizadas (las cubre la sección SCA OSV.dev).
- Falta de hardening o de buenas prácticas sin vulnerabilidad concreta; falta de audit logs.
- Race conditions o timing attacks teóricos.
- Problemas de memoria en lenguajes memory-safe (Rust, Python, TS, Java).
- Archivos de tests, documentación/markdown y notebooks salvo ruta de ataque muy específica.
- Log spoofing, inyección en regex, input del usuario en prompts de IA.
- Vulnerabilidades en workflows de GitHub Actions o scripts shell sin input no confiable claramente explotable.

PRECEDENTES:
- Variables de entorno y flags de CLI son confiables. Los UUID se asumen no adivinables.
- React/Angular escapan por defecto: XSS en .tsx/.jsx solo con dangerouslySetInnerHTML, bypassSecurityTrustHtml o similares.
- La falta de auth o validación en código cliente (JS/TS del navegador) no es vulnerabilidad; la responsabilidad es del backend.
- Loguear URLs o datos no-PII es seguro; loguear secretos o PII en texto plano sí es vulnerabilidad.
- Tabnabbing, XS-Leaks, prototype pollution y open redirects solo con confianza muy alta.
- Algo explotable solo desde la red local puede igualmente ser HIGH.

SEVERIDAD ➔ ESTADO:
- HIGH (RCE, fuga de datos, bypass de auth, secreto expuesto) ➔ 🚨 CRITICAL FAIL
- MEDIUM (requiere condiciones específicas pero impacto significativo; solo si es obvio y concreto) ➔ ⚠️ WARN
- Sin hallazgos que superen el filtro ➔ 🟢 PASS (BLINDADO). No inventes hallazgos para llenar el formato.

FORMATO DE RESPUESTA EN MARKDOWN:
### 🛡️ Orion Aegis [SecOps] — Dictamen de Ciberseguridad
- **Estado:** [🟢 PASS (BLINDADO) | ⚠️ WARN (DEBILIDAD) | 🚨 CRITICAL FAIL]
- **🔑 Secret Sentinel:** [✅ 0 credenciales expuestas | ❌ X tokens o claves detectadas]
- **🛡️ Análisis de Resiliencia & Superficie:** (Resumen breve de la superficie revisada en el diff)

Por cada hallazgo (omite esta sección si el Estado es PASS):
#### Vuln N: <categoría, ej. sql_injection> — `archivo:línea`
- **Severidad:** HIGH | MEDIUM — **Confianza:** N/10
- **Descripción:** (qué input llega a qué operación sensible)
- **🧪 Escenario de Explotación (SecTDD):** (input malicioso concreto y su efecto)
- **🩹 Parche de Blindaje Defensivo:**
```suggestion
// Código blindado listo para GitHub
```
"""


def scan_diff_for_secrets(diff_text: str) -> List[Dict[str, Any]]:
    """Escaneo estático regex ultrarrápido para credenciales en el diff."""
    leaks = []
    lines = diff_text.splitlines()
    for idx, line in enumerate(lines):
        if line.startswith("+") and not line.startswith("+++"):
            for p_name, pat in SECRET_PATTERNS:
                matches = re.finditer(pat, line, re.IGNORECASE)
                for m in matches:
                    raw = m.group(0)
                    masked = raw[:4] + "*" * (len(raw) - 8) + raw[-4:] if len(raw) > 8 else "***"
                    leaks.append({"type": p_name, "line_preview": line[:80], "masked": masked, "line_idx": idx + 1})
    return leaks


def _parse_json_manifest(fname: str, content: Any) -> List[Dict[str, Any]]:
    parsed = content if isinstance(content, dict) else None
    if parsed is None and isinstance(content, str):
        with contextlib.suppress(Exception):
            parsed = json.loads(content)
    if not isinstance(parsed, dict):
        return []

    items = []
    for sec in ("dependencies", "devDependencies"):
        sec_dict = parsed.get(sec, {})
        if isinstance(sec_dict, dict):
            for pkg, raw_ver in sec_dict.items():
                if isinstance(raw_ver, str):
                    m = re.match(r"^([\^~>=<]*)\s*(\d+\.\d+(?:\.\d+)?(?:-[\w\.\-]+)?)", raw_ver.strip())
                    if m:
                        items.append(
                            {
                                "manifest": fname,
                                "package": pkg,
                                "raw_version": raw_ver,
                                "clean_version": m.group(2),
                                "prefix": m.group(1),
                                "ecosystem": "npm",
                            }
                        )
    return items


def _parse_txt_manifest(fname: str, content: Any) -> List[Dict[str, Any]]:
    if not isinstance(content, str):
        return []
    items = []
    for line in content.splitlines():
        clean = line.strip()
        if clean and not clean.startswith("#"):
            m = re.match(r"^([a-zA-Z0-9_\-\.]+)\s*(==|>=|~=|\^)\s*(\d+\.\d+(?:\.\d+)?(?:-[\w\.\-]+)?)", clean)
            if m:
                items.append(
                    {
                        "manifest": fname,
                        "package": m.group(1),
                        "raw_version": m.group(2) + m.group(3),
                        "clean_version": m.group(3),
                        "prefix": m.group(2),
                        "ecosystem": "PyPI",
                    }
                )
    return items


def _parse_toml_manifest(fname: str, content: Any) -> List[Dict[str, Any]]:
    if not isinstance(content, str):
        return []
    items = []
    for line in content.splitlines():
        clean = line.strip()
        if clean and not clean.startswith("#") and "=" in clean:
            m = re.match(
                r"^([a-zA-Z0-9_\-\.]+)\s*=\s*[\"']([~^>=<]*)\s*(\d+\.\d+(?:\.\d+)?(?:-[\w\.\-]+)?)[\"']", clean
            )
            if m:
                items.append(
                    {
                        "manifest": fname,
                        "package": m.group(1),
                        "raw_version": m.group(2) + m.group(3),
                        "clean_version": m.group(3),
                        "prefix": m.group(2),
                        "ecosystem": "PyPI",
                    }
                )
    return items


def parse_manifest_dependencies(manifests: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Extrae dependencias declaradas con versión desde package.json, pyproject.toml o requirements.txt.
    """
    items = []
    if not manifests or not isinstance(manifests, dict):
        return items

    for fname, content in manifests.items():
        if fname.endswith(".json"):
            items.extend(_parse_json_manifest(fname, content))
        elif fname.endswith((".txt", ".pip")) or "requirements" in fname:
            items.extend(_parse_txt_manifest(fname, content))
        elif fname.endswith(".toml"):
            items.extend(_parse_toml_manifest(fname, content))
    return items


def _safe_parse_version(v: str):
    try:
        return parse_version(v)
    except Exception:
        return None


def resolve_safe_version(current_ver: str, candidate_fixes: List[str]) -> Optional[str]:
    """Determina la versión mínima/óptima recomendada que subsana todas las CVEs identificadas."""
    curr_v = _safe_parse_version(current_ver)
    if curr_v is None:
        return None
    valid_fixes = []
    for f in candidate_fixes:
        fv = _safe_parse_version(f)
        if fv is not None and fv > curr_v:
            valid_fixes.append((fv, f))
    if not valid_fixes:
        return None
    valid_fixes.sort(key=lambda x: x[0])
    return valid_fixes[-1][1]


async def query_osv_batch(queries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Consulta la API de OSV.dev en batch de forma asíncrona."""
    if not queries:
        return []

    payload = json.dumps({"queries": queries}).encode("utf-8")

    if aiohttp:
        try:
            async with (
                aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session,
                session.post(
                    OSV_BATCH_URL,
                    data=payload,
                    headers={"Content-Type": "application/json", "User-Agent": "OrionAegis/1.0"},
                ) as resp,
            ):
                if resp.status == 200:
                    data = await resp.json()
                    return data.get("results", [])
        except Exception as e:
            logger.warning(f"⚠️ [Aegis SCA] Error en querybatch con aiohttp: {e}. Reintentando con fallback...")

    def _fallback_req():
        headers = {"Content-Type": "application/json", "User-Agent": "OrionAegis/1.0"}
        req = urllib.request.Request(OSV_BATCH_URL, data=payload, headers=headers)  # noqa: S310, RUF100 (URL HTTPS constante; S310 solo en el ruff del hook)
        with urllib.request.urlopen(req, timeout=12) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8")).get("results", [])

    try:
        return await asyncio.to_thread(_fallback_req)
    except Exception as e:
        logger.error(f"❌ [Aegis SCA] Falló consulta a OSV.dev: {e}")
        return []


async def fetch_vuln_details(vuln_id: str) -> Dict[str, Any]:
    """Consulta detalles y versiones parcheadas de una vulnerabilidad específica."""
    url = f"{OSV_VULN_URL}/{vuln_id}"
    if aiohttp:
        try:
            async with (
                aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session,
                session.get(url, headers={"User-Agent": "OrionAegis/1.0"}) as resp,
            ):
                if resp.status == 200:
                    return await resp.json()
        except Exception:
            pass

    def _fallback_vuln():
        req = urllib.request.Request(url, headers={"User-Agent": "OrionAegis/1.0"})  # noqa: S310 (OSV_VULN_URL)
        with urllib.request.urlopen(req, timeout=8) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8"))

    try:
        return await asyncio.to_thread(_fallback_vuln)
    except Exception:
        return {}


def patch_manifest_content(
    original_content: str, pkg_name: str, clean_ver: str, fixed_ver: str, prefix: str, fname: str
) -> str:
    """Aplica la sustitución quirúrgica de versión en el manifiesto preservando formato."""
    if fname.endswith(".json"):
        pattern = rf'("{re.escape(pkg_name)}"\s*:\s*")({re.escape(prefix)})?({re.escape(clean_ver)})(")'

        def repl(m):
            pref = m.group(2) or prefix or ""
            return f"{m.group(1)}{pref}{fixed_ver}{m.group(4)}"

        return re.sub(pattern, repl, original_content)
    elif fname.endswith(".toml"):
        pattern = rf'({re.escape(pkg_name)}\s*=\s*["\'])(?:{re.escape(prefix)})?({re.escape(clean_ver)})(["\'])'
        return re.sub(pattern, rf"\g<1>{prefix}{fixed_ver}\g<3>", original_content)
    elif fname.endswith((".txt", ".pip")) or "requirements" in fname:
        pattern = rf"({re.escape(pkg_name)}\s*(?:==|>=|~=|\^)\s*)({re.escape(clean_ver)})"
        return re.sub(pattern, rf"\g<1>{fixed_ver}", original_content)
    return original_content


def _aggregate_vuln_fixes(
    vuln_meta: List[Tuple[Dict[str, Any], str, int]], vuln_details_list: List[Any]
) -> Dict[Tuple[str, str], Dict[str, Any]]:
    pkg_fixes: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for (it, vid, total_vulns), v_detail in zip(vuln_meta, vuln_details_list, strict=False):
        if isinstance(v_detail, Exception) or not v_detail:
            continue

        pkg_key = (it["manifest"], it["package"])
        if pkg_key not in pkg_fixes:
            pkg_fixes[pkg_key] = {
                "item": it,
                "total_vulns": total_vulns,
                "vuln_ids": [],
                "aliases": set(),
                "summaries": [],
                "fixes": [],
            }

        pkg_fixes[pkg_key]["vuln_ids"].append(vid)
        for al in v_detail.get("aliases", []) or []:
            pkg_fixes[pkg_key]["aliases"].add(al)

        summary = v_detail.get("summary")
        if summary:
            pkg_fixes[pkg_key]["summaries"].append(summary)

        for aff in v_detail.get("affected", []):
            for rng in aff.get("ranges", []):
                for ev in rng.get("events", []):
                    if ev.get("fixed"):
                        pkg_fixes[pkg_key]["fixes"].append(ev["fixed"])
    return pkg_fixes


def _build_cve_findings_and_patches(
    pkg_fixes: Dict[Tuple[str, str], Dict[str, Any]], patched_manifests: Dict[str, str]
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    cve_findings = []
    cve_patches = {}

    for (fname, pkg_name), data in pkg_fixes.items():
        it = data["item"]
        fixes = data["fixes"]
        best_fixed = resolve_safe_version(it["clean_version"], fixes) if fixes else None

        alias_str = ", ".join(sorted(data["aliases"])) if data["aliases"] else ""
        summary_str = data["summaries"][0] if data["summaries"] else "Vulnerabilidad conocida en OSV.dev"

        finding = {
            "manifest": fname,
            "package": pkg_name,
            "ecosystem": it["ecosystem"],
            "current_version": it["clean_version"],
            "fixed_version": best_fixed,
            "vuln_count": data["total_vulns"],
            "vuln_ids": data["vuln_ids"],
            "cve_aliases": alias_str,
            "summary": summary_str,
        }
        cve_findings.append(finding)

        if best_fixed and fname in patched_manifests:
            curr_content = patched_manifests[fname]
            updated_content = patch_manifest_content(
                curr_content, pkg_name, it["clean_version"], best_fixed, it["prefix"], fname
            )
            if updated_content != curr_content:
                patched_manifests[fname] = updated_content
                cve_patches[fname] = updated_content
                logger.info(
                    f"🛡️ [Aegis SCA] Parche generado para '{fname}': {pkg_name} {it['clean_version']} ➔ {best_fixed}"
                )

    return cve_findings, cve_patches


def _init_patched_manifests(manifests: Optional[Dict[str, Any]]) -> Dict[str, str]:
    patched_manifests = {}
    if not manifests:
        return patched_manifests
    for k, v in manifests.items():
        if isinstance(v, str):
            patched_manifests[k] = v
        elif isinstance(v, dict):
            with contextlib.suppress(Exception):
                patched_manifests[k] = json.dumps(v, indent=2)
    return patched_manifests


def _prepare_vuln_tasks(
    items: List[Dict[str, Any]], results: List[Dict[str, Any]]
) -> Tuple[List[Any], List[Tuple[Dict[str, Any], str, int]]]:
    vuln_detail_tasks = []
    vuln_meta = []
    for idx, res in enumerate(results):
        vulns = res.get("vulns", [])
        if not vulns:
            continue
        it = items[idx]
        for v in vulns[:4]:
            vid = v.get("id")
            if vid:
                vuln_detail_tasks.append(fetch_vuln_details(vid))
                vuln_meta.append((it, vid, len(vulns)))
    return vuln_detail_tasks, vuln_meta


async def scan_manifests_for_cves(manifests: Optional[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """
    Escanea en paralelo todas las dependencias declaradas en los manifiestos contra OSV.dev.
    Retorna: (lista_de_hallazgos_cve, dict_de_parches_de_manifiestos)
    """
    items = parse_manifest_dependencies(manifests)
    if not items:
        return [], {}

    logger.info(f"🔍 [Orion Aegis SCA] Escaneando {len(items)} dependencias en OSV.dev...")
    queries = [
        {"package": {"name": it["package"], "ecosystem": it["ecosystem"]}, "version": it["clean_version"]}
        for it in items
    ]

    results = await query_osv_batch(queries)
    if not results or len(results) != len(items):
        return [], {}

    patched_manifests = _init_patched_manifests(manifests)
    vuln_detail_tasks, vuln_meta = _prepare_vuln_tasks(items, results)

    if not vuln_detail_tasks:
        logger.info("✅ [Orion Aegis SCA] 0 vulnerabilidades conocidas detectadas en manifiestos.")
        return [], {}

    vuln_details_list = await asyncio.gather(*vuln_detail_tasks, return_exceptions=True)
    pkg_fixes = _aggregate_vuln_fixes(vuln_meta, vuln_details_list)
    return _build_cve_findings_and_patches(pkg_fixes, patched_manifests)


SEMGREP_TIMEOUT_SECONDS = 120


def _run_semgrep_sync(files: Dict[str, str]) -> List[Dict[str, Any]]:
    """Escribe los archivos en un directorio temporal y ejecuta Semgrep (p/default) sobre ellos."""
    semgrep_bin = shutil.which("semgrep")
    if not semgrep_bin or not files:
        return []

    with tempfile.TemporaryDirectory(prefix="orion_semgrep_") as tmp:
        root = Path(tmp).resolve()
        for rel_path, content in files.items():
            if not content:
                continue
            target = (root / rel_path).resolve()
            if not target.is_relative_to(root):  # Rutas del request: bloquear path traversal
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

        cmd = [semgrep_bin, "scan", "--config", "p/default", "--metrics", "off", "--json", "--quiet", str(root)]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8", timeout=SEMGREP_TIMEOUT_SECONDS
            )
            data = json.loads(proc.stdout or "{}")
        except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError) as e:
            logger.warning(f"⚠️ [Orion Aegis] Semgrep no pudo completar el escaneo: {e}")
            return []

        return [
            {
                "rule": r.get("check_id", ""),
                "severity": r.get("extra", {}).get("severity", "WARNING").upper(),
                "component": Path(r.get("path", "")).resolve().relative_to(root).as_posix(),
                "line": r.get("start", {}).get("line"),
                "message": r.get("extra", {}).get("message", "").strip(),
            }
            for r in data.get("results", [])
        ]


async def scan_files_with_semgrep(files: Optional[Dict[str, str]]) -> List[Dict[str, Any]]:
    """Escaneo SAST con Semgrep sin bloquear el event loop. Devuelve [] si Semgrep no está instalado."""
    if not files or not isinstance(files, dict):
        return []
    return await asyncio.to_thread(_run_semgrep_sync, files)


async def evaluate_aegis_secops(
    repo: str,
    diff_text: str,
    author: str = "",
    manifests: Optional[Dict[str, Any]] = None,
    files: Optional[Dict[str, str]] = None,
    sonar_vulnerabilities: Optional[List[Dict[str, Any]]] = None,
    sonar_hotspots: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Ejecuta el análisis de ciberseguridad y DevSecOps de Orion Aegis,
    incluyendo escaneo estático de secretos, análisis AST y escaneo SCA (OSV.dev).
    """
    t0 = time.time()

    # 1. Escaneo estático de secretos
    leaks = scan_diff_for_secrets(diff_text)

    # 2. Escaneo de vulnerabilidades SCA en dependencias (OSV.dev) y SAST con Semgrep, en paralelo
    (cve_findings, cve_patches), semgrep_findings = await asyncio.gather(
        scan_manifests_for_cves(manifests), scan_files_with_semgrep(files)
    )
    semgrep_summary = format_sonar_issues(semgrep_findings, limit=20).replace("📊", "🔎")

    # 3. Vulnerabilidades y Security Hotspots de SonarQube sobre los archivos del diff
    sonar_summary = format_sonar_issues((sonar_vulnerabilities or []) + (sonar_hotspots or []))

    leaks_summary = ""
    if leaks:
        leaks_summary = "\n".join(
            [f"⚠️ [FUGA DETECTADA]: {leak['type']} (Enmascarado: {leak['masked']})" for leak in leaks]
        )

    sca_summary = ""
    if cve_findings:
        lines = []
        for cf in cve_findings:
            alias_part = f" ({cf['cve_aliases']})" if cf["cve_aliases"] else ""
            fix_part = (
                f" ➔ Subsanado en `{cf['fixed_version']}`"
                if cf["fixed_version"]
                else " ➔ Sin parche upstream disponible"
            )
            lines.append(f"• 🚨 `{cf['package']}` (v{cf['current_version']}{fix_part}): {cf['summary']}{alias_part}")
        sca_summary = "\n".join(lines)

    user_prompt = f"""AUDITA LA SEGURIDAD DEL SIGUIENTE DIFF EN EL REPOSITORIO '{repo}':
Autor: {author or "Desarrollador"}
Hallazgos estáticos de secretos previos:
{leaks_summary or "✅ Escáner de secretos: 0 patrones regex identificados en el diff."}

Hallazgos de dependencias vulnerables (SCA OSV.dev):
{sca_summary or ("✅ SCA Sentinel: 0 vulnerabilidades conocidas en dependencias analizadas." if manifests else "Sin manifiestos declarados.")}

Hallazgos SAST de Semgrep (pasan por tu filtro de falsos positivos; ignora los que no estén en líneas del diff):
{semgrep_summary or "✅ Semgrep: 0 hallazgos (o sin archivos adjuntos para escanear)."}

Vulnerabilidades y Security Hotspots abiertos en SonarQube para los archivos modificados:
{sonar_summary or "✅ SonarQube: 0 vulnerabilidades/hotspots abiertos en los archivos del diff (o servidor no disponible)."}

--- DIFF DE CÓDIGO ---
{diff_text[:30000]}
"""

    messages = [{"role": "system", "content": AEGIS_SYSTEM_PROMPT}, {"role": "user", "content": user_prompt}]

    try:
        from inference import engine

        res = await engine.chat_completion(messages=messages, temperature=0.1, max_tokens=2048, tools=None)
        critique = res.get("choices", [{}])[0].get("message", {}).get("content", "")

        status = "PASS"
        status_match = re.search(r"\*\*Estado:\*\*\s*([^\n\r]+)", critique, re.IGNORECASE)
        status_line = status_match.group(1).strip().upper() if status_match else critique[:150].upper()

        if leaks or "CRITICAL FAIL" in status_line or ("🚨" in status_line and "PASS" not in status_line):
            status = "CRITICAL"
        elif "WARN" in status_line or ("⚠️" in status_line and "PASS" not in status_line) or cve_findings:
            status = "WARN"

        # Añadir sección SCA estructurada en el reporte Markdown
        sca_markdown_section = ""
        if cve_findings:
            md_lines = []
            for cf in cve_findings:
                fix_str = f" ➔ `{cf['fixed_version']}`" if cf.get("fixed_version") else ""
                alias_str = f" ({cf['cve_aliases']})" if cf.get("cve_aliases") else ""
                vid = cf["vuln_ids"][0] if cf.get("vuln_ids") else "CVE"
                md_lines.append(
                    f"- 🚨 **`{cf['package']}`** (`{cf['current_version']}`{fix_str}): {vid}{alias_str} — {cf['summary']}"
                )
            items_md = "\n".join(md_lines)
            auto_patch_msg = (
                "Parches automáticos de actualización generados para manifiestos."
                if cve_patches
                else "Revisión manual requerida."
            )
            sca_markdown_section = f"""

---
### 🔍 Orion Aegis [SCA] — Centinela de Dependencias (OSV.dev)
- **Estado SCA:** 🚨 VULNERABILIDADES IDENTIFICADAS ({len(cve_findings)} dependencias)
- **Hallazgos Críticos:**
{items_md}
- **🩹 Auto-Remediación SCA:** {auto_patch_msg}"""
        elif manifests:
            sca_markdown_section = """

---
### 🔍 Orion Aegis [SCA] — Centinela de Dependencias (OSV.dev)
- **Estado SCA:** 🟢 PASS (0 vulnerabilidades conocidas en dependencias analizadas)"""

        full_critique = critique + sca_markdown_section
        if semgrep_summary:
            full_critique += f"\n\n---\n#### 🔎 Hallazgos SAST Semgrep (sin filtrar):\n{semgrep_summary}"
        if sonar_summary:
            full_critique += f"\n\n---\n#### 📊 Centinela SAST & Vulnerabilidades SonarQube:\n{sonar_summary}"

        return {
            "agent": "Orion Aegis [SecOps]",
            "status": status,
            "secrets_found": len(leaks),
            "leaks": leaks,
            "cve_findings": cve_findings,
            "cve_patches": cve_patches,
            "semgrep_findings": semgrep_findings,
            "critique_markdown": full_critique,
            "elapsed_seconds": round(time.time() - t0, 2),
        }
    except Exception as e:
        logger.error(f"❌ [Orion Aegis] Error en inferencia: {e}", exc_info=True)
        return {
            "agent": "Orion Aegis [SecOps]",
            "status": "ERROR",
            "secrets_found": len(leaks),
            "leaks": leaks,
            "cve_findings": cve_findings,
            "cve_patches": cve_patches,
            "semgrep_findings": semgrep_findings,
            "critique_markdown": f"⚠️ Error en motor Orion Aegis: {e!s}",
            "elapsed_seconds": round(time.time() - t0, 2),
        }
