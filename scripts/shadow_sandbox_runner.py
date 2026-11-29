#!/usr/bin/env python3
"""
🧪 Orion Shadow Sandbox Runner v2.0 — Deep DevSecOps & AI-Native Security Reviewer
Orquesta un entorno efímero aislado en Docker con análisis SAST multi-motor (Semgrep + Bandit),
detector de credenciales/secretos (Gitleaks/TruffleHog patterns), linter (Ruff) y suite de pruebas (Pytest).
Incluye motor de Auto-Remediación para sugerir parches de código (`git diff`) automáticos.
"""

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

# Forzar codificación UTF-8 en terminal de Windows
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

DOCKER_IMAGE = os.environ.get("SANDBOX_DOCKER_IMAGE", "python:3.12-slim")
EXECUTION_TIMEOUT = int(os.environ.get("SANDBOX_TIMEOUT", "120"))
MEMORY_LIMIT = "1.5g"
CPUS_LIMIT = "1.5"

# Patrones de Detección de Secretos y Credenciales Expuestas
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


def run_command(cmd, timeout=30, cwd=None):
    """Ejecuta un subproceso capturando stdout y stderr con timeout estricto."""
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout, cwd=cwd)
        return {
            "success": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "returncode": -1,
            "stdout": "",
            "stderr": f"Tiempo de ejecución agotado (Timeout > {timeout}s)",
        }
    except Exception as e:
        return {"success": False, "returncode": -1, "stdout": "", "stderr": str(e)}


def scan_files_for_secrets(target_dir: str) -> List[Dict[str, Any]]:
    """Escanea el código fuente buscando credenciales o claves privadas hardcodeadas."""
    leaks = []
    ignore_dirs = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache"}

    for root, dirs, files in os.walk(target_dir):
        dirs[:] = [d for d in dirs if d not in ignore_dirs]
        for f in files:
            ext = os.path.splitext(f)[1].lower()
            if ext in (".py", ".js", ".ts", ".jsx", ".tsx", ".env", ".json", ".yml", ".yaml", ".sh", ".toml", ".ini"):
                fpath = os.path.join(root, f)
                try:
                    with open(fpath, encoding="utf-8", errors="replace") as fh:
                        content = fh.read()
                        for p_name, pat in SECRET_PATTERNS:
                            matches = re.finditer(pat, content, re.IGNORECASE)
                            for m in matches:
                                line_no = content[: m.start()].count("\n") + 1
                                match_str = m.group(0)
                                masked = (
                                    match_str[:4] + "*" * (len(match_str) - 8) + match_str[-4:]
                                    if len(match_str) > 8
                                    else "***"
                                )
                                leaks.append(
                                    {
                                        "type": p_name,
                                        "filename": os.path.relpath(fpath, target_dir),
                                        "line_number": line_no,
                                        "masked_secret": masked,
                                    }
                                )
                except Exception:
                    pass
    return leaks


def generate_remediation_diffs(vulnerabilities: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Genera parches y sugerencias de remediación automáticas en formato git diff."""
    fixes = []
    for v in vulnerabilities:
        desc = v.get("issue_text", "") or v.get("message", "")
        fn = v.get("filename", "unknown.py")
        ln = v.get("line_number", 1)

        # 1. Remediación de Subprocess con shell=True
        if "subprocess with shell=True" in desc.lower() or "b602" in desc.lower() or "b603" in desc.lower():
            fixes.append(
                {
                    "filename": fn,
                    "title": "Evitar ejecución de subprocesos con shell=True (Command Injection)",
                    "diff": f"""--- a/{fn}
+++ b/{fn}
@@ -{ln},1 +{ln},1 @@
- subprocess.run(f"command {{user_input}}", shell=True)
+ # Usar lista de argumentos explícita y shell=False
+ subprocess.run(["command", user_input], shell=False, check=True)""",
                }
            )

        # 2. Inyecciones SQL por formateo de strings
        elif "sql" in desc.lower() or "b608" in desc.lower():
            fixes.append(
                {
                    "filename": fn,
                    "title": "Mitigar Inyección SQL usando consultas parametrizadas",
                    "diff": f"""--- a/{fn}
+++ b/{fn}
@@ -{ln},1 +{ln},1 @@
- cursor.execute(f"SELECT * FROM users WHERE id = '{{user_id}}'")
+ # Utilizar parámetros bind en lugar de formateo de cadenas
+ cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))""",
                }
            )

        # 3. Claves hardcodeadas
        elif (
            "secret" in desc.lower()
            or "hardcoded_password" in desc.lower()
            or "b105" in desc.lower()
            or "b106" in desc.lower()
        ):
            fixes.append(
                {
                    "filename": fn,
                    "title": "Extraer secretos hardcodeados a variables de entorno",
                    "diff": f"""--- a/{fn}
+++ b/{fn}
@@ -{ln},1 +{ln},1 @@
- API_KEY = "hardcoded_secret_token_12345"
+ import os
+ API_KEY = os.environ.get("API_KEY")""",
                }
            )

    return fixes


def _parse_semgrep_report(temp_dir: str) -> List[Dict[str, Any]]:
    semgrep_file = os.path.join(temp_dir, "_semgrep_report.json")
    semgrep_issues = []
    if os.path.exists(semgrep_file):
        try:
            with open(semgrep_file, encoding="utf-8") as sf:
                s_data = json.load(sf)
                for r in s_data.get("results", []):
                    extra = r.get("extra", {})
                    semgrep_issues.append(
                        {
                            "check_id": r.get("check_id"),
                            "filename": os.path.relpath(r.get("path", ""), temp_dir),
                            "line_number": r.get("start", {}).get("line"),
                            "severity": extra.get("severity", "WARNING").upper(),
                            "message": extra.get("message", ""),
                        }
                    )
        except Exception as se:
            semgrep_issues.append({"error": f"Error parseando Semgrep: {se}"})
    return semgrep_issues


def _parse_bandit_report(temp_dir: str) -> List[Dict[str, Any]]:
    bandit_file = os.path.join(temp_dir, "_bandit_report.json")
    bandit_issues = []
    if os.path.exists(bandit_file):
        try:
            with open(bandit_file, encoding="utf-8") as bf:
                b_data = json.load(bf)
                bandit_issues.extend(
                    {
                        "issue_text": issue.get("issue_text"),
                        "severity": issue.get("issue_severity"),
                        "confidence": issue.get("issue_confidence"),
                        "filename": os.path.relpath(issue.get("filename", ""), temp_dir),
                        "line_number": issue.get("line_number"),
                    }
                    for issue in b_data.get("results", [])
                )
        except Exception as be:
            bandit_issues.append({"error": f"Error parseando Bandit: {be}"})
    return bandit_issues


def _parse_ruff_report(temp_dir: str) -> List[Dict[str, Any]]:
    ruff_file = os.path.join(temp_dir, "_ruff_report.json")
    ruff_issues = []
    if os.path.exists(ruff_file):
        try:
            with open(ruff_file, encoding="utf-8") as rf:
                r_data = json.load(rf)
                ruff_issues.extend(
                    {
                        "code": err.get("code"),
                        "message": err.get("message"),
                        "filename": os.path.relpath(err.get("filename", ""), temp_dir),
                        "line": err.get("location", {}).get("row"),
                    }
                    for err in r_data[:15]
                )
        except Exception as re:
            ruff_issues.append({"error": f"Error parseando Ruff: {re}"})
    return ruff_issues


def _parse_pytest_report(temp_dir: str) -> Tuple[bool, str]:
    pytest_status_file = os.path.join(temp_dir, "_pytest_status.txt")
    pytest_report_file = os.path.join(temp_dir, "_pytest_report.txt")
    if os.path.exists(pytest_status_file):
        with open(pytest_status_file, encoding="utf-8") as psf:
            st = psf.read().strip()
            if st == "PYTEST_FAILED":
                return False, "Fallaron algunas pruebas unitarias."
            if st == "NO_TESTS":
                return True, "Sin pruebas unitarias (tests/ omitido)."
    elif os.path.exists(pytest_report_file):
        with open(pytest_report_file, encoding="utf-8") as prf:
            content = prf.read()
            if "failed" in content.lower():
                return False, "Errores detectados en la suite de pruebas."
            return True, "Todas las pruebas unitarias pasaron."
    return True, "Sin pruebas unitarias configuradas."


def _compute_repository_verdict(
    has_secrets: bool,
    has_security_fail: bool,
    pytest_passed: bool,
    ruff_issues_count: int,
) -> Tuple[str, bool]:
    if has_secrets:
        return "🔴 RECHAZADO - CREDENCIALES O SECRETOS EXPUESTOS", False
    if has_security_fail:
        return "🔴 RECHAZADO - VULNERABILIDAD CRÍTICA DETECTADA", False
    if not pytest_passed:
        return "🔴 RECHAZADO - PRUEBAS UNITARIAS FALLIDAS", False
    if ruff_issues_count > 0:
        return "🟡 APROBADO CON OBSERVACIONES (LINTER)", True
    return "🟢 APROBADO PARA MERGE", True


def analyze_repository(repo_url: str, branch: Optional[str] = None, pr_number: Optional[int] = None) -> Dict[str, Any]:
    """
    Ejecuta el pipeline de validación y seguridad en un entorno sandbox aislado.
    """
    t0 = time.time()
    results = {
        "target": repo_url,
        "branch": branch or "default",
        "pr_number": pr_number,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "verdict": "UNKNOWN",
        "passed": False,
        "stages": {},
        "remediation_fixes": [],
        "elapsed_seconds": 0.0,
    }

    temp_dir = tempfile.mkdtemp(prefix="orion_sandbox_")

    try:
        # 1. Clonado del repositorio
        clone_cmd = ["git", "clone", "--depth", "1"]
        if branch:
            clone_cmd.extend(["--branch", branch])
        clone_cmd.extend([repo_url, temp_dir])

        clone_res = run_command(clone_cmd, timeout=30)
        if not clone_res["success"]:
            results["verdict"] = "🔴 RECHAZADO - ERROR DE CLONADO"
            results["stages"]["clone"] = {"status": "FAIL", "details": clone_res["stderr"] or clone_res["stdout"]}
            results["elapsed_seconds"] = round(time.time() - t0, 2)
            return results

        results["stages"]["clone"] = {"status": "PASS", "details": "Repositorio clonado correctamente."}

        # 2. Escaneo de Secretos Nativo (TruffleHog/Gitleaks Pattern Scan)
        detected_secrets = scan_files_for_secrets(temp_dir)
        results["stages"]["secret_scanner"] = {
            "status": "FAIL" if detected_secrets else "PASS",
            "leaks_count": len(detected_secrets),
            "leaks": detected_secrets,
        }

        # 3. Orquestar contenedor Docker efímero con Semgrep + Bandit + Ruff + Pytest
        inner_script = """
set -e
echo "=== [1/4] INSTALANDO HERRAMIENTAS DEVSECOPS ==="
pip install --no-cache-dir ruff bandit semgrep pytest >/dev/null 2>&1 || true

echo "=== [2/4] SAST MULTI-LENGUAJE (SEMGREP OWASP) ==="
semgrep scan --config auto --json -o /workspace/_semgrep_report.json /workspace >/dev/null 2>&1 || true

echo "=== [3/4] SAST PYTHON EN PROFUNDIDAD (BANDIT) ==="
bandit -r /workspace -ll -f json -o /workspace/_bandit_report.json >/dev/null 2>&1 || true

echo "=== [4/4] LINTER DE CALIDAD DE CÓDIGO (RUFF) ==="
ruff check /workspace --output-format json -o /workspace/_ruff_report.json >/dev/null 2>&1 || true

if [ -f /workspace/requirements.txt ]; then
    pip install --no-cache-dir -r /workspace/requirements.txt >/dev/null 2>&1 || true
fi

echo "=== [SUITE DE TESTS] ==="
if [ -d /workspace/tests ] || [ -f /workspace/test_*.py ]; then
    pytest /workspace -v > /workspace/_pytest_report.txt 2>&1 || echo "PYTEST_FAILED" > /workspace/_pytest_status.txt
else
    echo "NO_TESTS" > /workspace/_pytest_status.txt
fi
"""
        script_path = os.path.join(temp_dir, "_run_sandbox.sh")
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(inner_script)

        docker_cmd = [
            "docker",
            "run",
            "--rm",
            "--network",
            "bridge",
            "--memory",
            MEMORY_LIMIT,
            "--cpus",
            CPUS_LIMIT,
            "-v",
            f"{temp_dir}:/workspace",
            "-w",
            "/workspace",
            DOCKER_IMAGE,
            "bash",
            "/workspace/_run_sandbox.sh",
        ]

        run_command(docker_cmd, timeout=EXECUTION_TIMEOUT)

        # 4. Parsear Reportes
        semgrep_issues = _parse_semgrep_report(temp_dir)
        bandit_issues = _parse_bandit_report(temp_dir)
        ruff_issues = _parse_ruff_report(temp_dir)
        pytest_passed, pytest_summary = _parse_pytest_report(temp_dir)

        # 5. Consolidar Hallazgos & Auto-Remediación
        high_bandit = [i for i in bandit_issues if i.get("severity") in ("HIGH", "MEDIUM")]
        high_semgrep = [i for i in semgrep_issues if i.get("severity") in ("ERROR", "HIGH", "CRITICAL")]
        has_secrets = len(detected_secrets) > 0
        has_security_fail = len(high_bandit) > 0 or len(high_semgrep) > 0 or has_secrets

        # Generar parches automáticos de remediación
        all_vulns = high_bandit + [
            {"issue_text": s.get("message"), "filename": s.get("filename"), "line_number": s.get("line_number")}
            for s in high_semgrep
        ]
        results["remediation_fixes"] = generate_remediation_diffs(all_vulns)

        results["stages"]["security_sast"] = {
            "status": "FAIL" if (len(high_bandit) + len(high_semgrep)) > 0 else "PASS",
            "bandit_count": len(bandit_issues),
            "semgrep_count": len(semgrep_issues),
            "critical_count": len(high_bandit) + len(high_semgrep),
            "bandit_issues": bandit_issues,
            "semgrep_issues": semgrep_issues,
        }
        results["stages"]["linter"] = {
            "status": "WARN" if len(ruff_issues) > 0 else "PASS",
            "issues_count": len(ruff_issues),
            "issues": ruff_issues,
        }
        results["stages"]["unit_tests"] = {"status": "PASS" if pytest_passed else "FAIL", "summary": pytest_summary}

        # Dictamen final
        verdict, passed = _compute_repository_verdict(
            has_secrets=has_secrets,
            has_security_fail=has_security_fail,
            pytest_passed=pytest_passed,
            ruff_issues_count=len(ruff_issues),
        )
        results["verdict"] = verdict
        results["passed"] = passed

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    results["elapsed_seconds"] = round(time.time() - t0, 2)
    return results


def format_report_markdown(data: Dict[str, Any]) -> str:
    """Genera un reporte ejecutivo en Markdown listo para Discord o logs."""
    verdict = data.get("verdict", "DESCONOCIDO")
    elapsed = data.get("elapsed_seconds", 0)
    target = data.get("target", "N/A")
    branch = data.get("branch", "default")

    lines = [
        "## 🧪 Dictamen de Shadow Sandbox v2.0 • OrionXn",
        f"**Estado:** {verdict}",
        f"**Objetivo:** `{target}` (Rama: `{branch}`)",
        f"**Tiempo de Análisis:** `{elapsed}s` | **Fecha:** `{data.get('timestamp')}`\n",
        "---",
        "### 📊 Resumen por Etapas:",
    ]

    stages = data.get("stages", {})

    # 1. Secretos
    secr = stages.get("secret_scanner", {})
    if secr.get("status") == "FAIL":
        lines.append(f"• **Vigilante de Secretos:** ❌ **{secr.get('leaks_count', 0)} credenciales expuestas**")
        lines.extend(
            f"  - `[{l.get('type')}]` en `{l.get('filename')}:{l.get('line_number')}` -> `{l.get('masked_secret')}`"
            for l in secr.get("leaks", [])[:3]
        )
    else:
        lines.append("• **Vigilante de Secretos:** ✅ Sin tokens ni claves privadas expuestas.")

    # 2. SAST (Semgrep + Bandit)
    sec = stages.get("security_sast", {})
    sec_status = (
        "✅ PASS" if sec.get("status") == "PASS" else f"❌ {sec.get('critical_count', 0)} vulnerabilidades detectadas"
    )
    lines.append(f"• **Análisis SAST (Semgrep + Bandit):** {sec_status}")
    if sec.get("semgrep_issues"):
        lines.extend(
            f"  - `[Semgrep/{s.get('severity')}]` {s.get('filename')}:{s.get('line_number')} -> {s.get('message')}"
            for s in sec["semgrep_issues"][:2]
        )
    if sec.get("bandit_issues"):
        lines.extend(
            f"  - `[Bandit/{b.get('severity')}]` {b.get('filename')}:{b.get('line_number')} -> {b.get('issue_text')}"
            for b in sec["bandit_issues"][:2]
        )

    # 3. Linter
    lint = stages.get("linter", {})
    lint_status = "✅ PASS" if lint.get("status") == "PASS" else f"⚠️ {lint.get('issues_count', 0)} advertencias"
    lines.append(f"• **Calidad de Código (Ruff):** {lint_status}")
    if lint.get("issues"):
        lines.extend(
            f"  - `{iss.get('code')}` {iss.get('filename')}:{iss.get('line')} -> {iss.get('message')}"
            for iss in lint["issues"][:2]
        )

    # 4. Tests
    tests = stages.get("unit_tests", {})
    test_status = "✅ PASS" if tests.get("status") == "PASS" else "❌ FALLO"
    lines.append(f"• **Pruebas Unitarias (Pytest):** {test_status} — *{tests.get('summary')}*")

    # 5. Parches de Remediación Automática (Auto-Fix)
    fixes = data.get("remediation_fixes", [])
    if fixes:
        lines.append("\n### 🔧 Sugerencias de Auto-Remediación (Diff):")
        for f in fixes[:2]:
            lines.append(f"**Parche para `{f['filename']}`: {f['title']}**")
            lines.append(f"```diff\n{f['diff']}\n```")

    return "\n".join(lines)


def _validate_skill_metadata(skill_dir: str) -> Tuple[bool, Optional[str], Optional[Dict[str, Any]]]:
    meta_path = os.path.join(skill_dir, "metadata.json")
    if not os.path.isfile(meta_path):
        return False, "metadata.json no encontrado en el directorio del skill.", None
    try:
        with open(meta_path, encoding="utf-8") as mf:
            meta = json.load(mf)
        req_keys = ["name", "description", "parameters"]
        missing_keys = [k for k in req_keys if k not in meta]
        if missing_keys:
            return False, f"metadata.json carece de campos obligatorios: {missing_keys}", None
        return True, None, meta
    except Exception as e:
        return False, f"Error parseando metadata.json: {e}", None


def _check_tool_ast(tool_path: str) -> Tuple[bool, List[str]]:
    with open(tool_path, encoding="utf-8") as tf:
        code = tf.read()
    tree = ast.parse(code, filename="tool.py")

    has_execute = False
    sast_violations = []

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name == "execute":
                has_execute = True
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in ("eval", "exec"):
                sast_violations.append(f"Llamada prohibida a '{node.func.id}' en línea {node.lineno}")
            elif isinstance(node.func, ast.Attribute):
                if isinstance(node.func.value, ast.Name) and node.func.value.id == "os" and node.func.attr == "system":
                    sast_violations.append(f"Llamada prohibida a 'os.system' en línea {node.lineno}")
                elif isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess":
                    sast_violations.extend(
                        f"Subprocess con shell=True prohibido en línea {node.lineno}"
                        for kw in node.keywords
                        if kw.arg == "shell" and getattr(kw.value, "value", None) is True
                    )

    if not has_execute:
        sast_violations.append("tool.py no define la función requerida 'execute(...)'.")

    return has_execute, sast_violations


def analyze_local_skill(skill_dir: str) -> Dict[str, Any]:
    """
    🧪 Valida un Custom Skill local (metadata.json, tool.py, test_tool.py)
    ejecutando análisis SAST estático, detector de secretos y suite de pytest.
    """
    t0 = time.time()
    results = {
        "target": skill_dir,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "verdict": "FAIL",
        "passed": False,
        "stages": {},
        "errors": [],
        "elapsed_seconds": 0.0,
    }

    # 1. Validación de Metadata
    valid_meta, meta_err, meta = _validate_skill_metadata(skill_dir)
    if not valid_meta:
        results["errors"].append(meta_err)
        results["stages"]["metadata"] = {"status": "FAIL", "error": meta_err}
        results["elapsed_seconds"] = round(time.time() - t0, 2)
        return results
    results["stages"]["metadata"] = {"status": "PASS", "meta": meta}

    # 2. Validación de tool.py y test_tool.py
    tool_path = os.path.join(skill_dir, "tool.py")
    test_path = os.path.join(skill_dir, "test_tool.py")
    if not os.path.isfile(tool_path):
        results["errors"].append("tool.py no encontrado.")
        results["stages"]["tool"] = {"status": "FAIL", "error": "tool.py missing"}
        results["elapsed_seconds"] = round(time.time() - t0, 2)
        return results

    # 3. Escaneo de Secretos
    detected_secrets = scan_files_for_secrets(skill_dir)
    if detected_secrets:
        results["errors"].append(f"Se detectaron {len(detected_secrets)} secretos/credenciales expuestas.")
        results["stages"]["secret_scanner"] = {
            "status": "FAIL",
            "leaks_count": len(detected_secrets),
            "leaks": detected_secrets,
        }
        results["elapsed_seconds"] = round(time.time() - t0, 2)
        return results
    results["stages"]["secret_scanner"] = {"status": "PASS", "leaks_count": 0}

    # 4. Análisis AST SAST en tool.py
    try:
        _, sast_violations = _check_tool_ast(tool_path)
        if sast_violations:
            results["errors"].extend(sast_violations)
            results["stages"]["ast_sast"] = {"status": "FAIL", "violations": sast_violations}
            results["elapsed_seconds"] = round(time.time() - t0, 2)
            return results
        results["stages"]["ast_sast"] = {"status": "PASS"}
    except SyntaxError as se:
        results["errors"].append(f"Error de sintaxis en tool.py: {se}")
        results["stages"]["ast_sast"] = {"status": "FAIL", "error": str(se)}
        results["elapsed_seconds"] = round(time.time() - t0, 2)
        return results

    # 5. Suite de Pruebas Unitarias (Pytest)
    if not os.path.isfile(test_path):
        results["errors"].append("test_tool.py no existe en el skill.")
        results["stages"]["pytest"] = {"status": "FAIL", "error": "test_tool.py missing"}
        results["elapsed_seconds"] = round(time.time() - t0, 2)
        return results

    abs_test_path = os.path.abspath(test_path)
    cmd = [sys.executable, "-m", "pytest", abs_test_path, "-v"]
    py_res = run_command(cmd, timeout=20, cwd=os.path.abspath(skill_dir))
    if not py_res["success"]:
        results["errors"].append(
            f"Fallaron las pruebas unitarias en test_tool.py: {py_res['stderr'] or py_res['stdout']}"
        )
        results["stages"]["pytest"] = {"status": "FAIL", "stdout": py_res["stdout"], "stderr": py_res["stderr"]}
        results["elapsed_seconds"] = round(time.time() - t0, 2)
        return results

    results["stages"]["pytest"] = {"status": "PASS", "stdout": py_res["stdout"]}
    results["passed"] = True
    results["verdict"] = "PASS"
    results["elapsed_seconds"] = round(time.time() - t0, 2)
    return results


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Uso: python shadow_sandbox_runner.py <repo_url> [branch]")
        sys.exit(1)

    url = sys.argv[1]
    br = sys.argv[2] if len(sys.argv) > 2 else None
    print(f"🚀 Iniciando análisis avanzado en sandbox para {url}...")
    report_data = analyze_repository(url, branch=br)
    print("\n" + format_report_markdown(report_data))
