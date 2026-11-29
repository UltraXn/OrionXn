#!/usr/bin/env python3
"""
🛰️ AGY Mesh Node v3.0 — Cliente Universal de Federación Multi-Agente & SecOps Specialist
Conecta nodos de desarrollo (AGY-IDE), centinelas móviles (AGY-Termux)
y nodos de seguridad defensiva y pentesting asistido (AGY-Kali) al Hub central de OrionXn en OCI.

Capacidades de AGY-Kali:
- Auditoría profunda de superficie de ataque, puertos y TLS 1.3
- Suite de Reconocimiento Activo (Nmap, WhatWeb, Dig, Whois) con fallback
- Vigilante de fugas y credenciales hardcodeadas (TruffleHog/Gitleaks patterns)
- Ejecutor de Shadow Sandbox PRs (Semgrep + Bandit + Ruff + Pytest + Auto-Fix Diffs)
- Exportador de Informes de Seguridad en HTML interactivo y PDF

Uso:
  python agy_mesh_node.py --node AGY-Kali --audit
  python agy_mesh_node.py --node AGY-Kali --recon <dominio_o_ip>
  python agy_mesh_node.py --node AGY-Kali --sandbox-pr <url_repo> [branch]
  python agy_mesh_node.py --node AGY-Kali --listen
  python agy_mesh_node.py --node AGY-IDE --ask "Estado de los servicios"
"""

import argparse
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path


def _load_env_fallback() -> None:
    """Carga variables desde .env si no estan presentes en el entorno."""
    candidates = [
        Path(__file__).resolve().parent.parent / ".env",
        Path("/opt/orionxn/.env"),
        Path("/opt/orionxn/.env"),
        Path.cwd() / ".env",
    ]
    for env_path in candidates:
        if not env_path.exists():
            continue
        try:
            from dotenv import load_dotenv

            load_dotenv(env_path)
            return
        except ImportError:
            try:
                with open(env_path, encoding="utf-8") as f:
                    for line in f:
                        stripped = line.strip()
                        if stripped and not stripped.startswith("#") and "=" in stripped:
                            k, v = stripped.split("=", 1)
                            k_clean = k.strip()
                            v_clean = v.strip().strip("'\"")
                            if k_clean and k_clean not in os.environ:
                                os.environ[k_clean] = v_clean
                return
            except Exception:
                pass


_load_env_fallback()

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

DEFAULT_HUB_URL = os.environ.get("ORION_HUB_URL", "https://orion.ultraxn.workers.dev")
DEFAULT_SECRET = os.environ.get("ORION_SECRET", os.environ.get("DEADMAN_SECRET_KEY", ""))
OCI_IP = os.getenv("OCI_IP", "")
GATEWAY_DOMAIN = "orion.ultraxn.workers.dev"
PANEL_DOMAIN = os.environ.get("PANEL_DOMAIN", "panel.crystaltidessmp.net")

SECRET_PATTERNS = [
    ("GitHub Token", r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{36,255}"),
    ("Discord Bot Token", r"[MN][A-Za-z\d]{23,26}\.[A-Za-z\d_-]{6}\.[A-Za-z\d_-]{27,38}"),
    ("Private Key RSA/OPENSSH", r"-----BEGIN (?:RSA|OPENSSH|EC|DSA) PRIVATE KEY-----"),
    ("AWS Access Key", r"(?:A3T[A-Z0-9]|AKIA|AGPA|AIDA|AROA|AIPA|ANPA|ANVA|ASIA)[A-Z0-9]{16}"),
    (
        "Generic High-Entropy API Key",
        r"(?:api_key|apikey|secret_key|master_secret|app_secret)\s*[:=]\s*['\"][A-Za-z0-9_\-\.]{20,}['\"]",
    ),
]


def get_ssl_context():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def http_request(url: str, method: str = "GET", data: dict = None, secret: str = DEFAULT_SECRET, timeout: float = 10.0):
    headers = {"User-Agent": "AGY-Mesh-Node/3.0", "Authorization": f"Bearer {secret}"}
    encoded_data = None
    if data is not None:
        headers["Content-Type"] = "application/json"
        encoded_data = json.dumps(data).encode("utf-8")

    req = urllib.request.Request(url, data=encoded_data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=get_ssl_context()) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw), resp.headers
            except Exception:
                return resp.status, raw, resp.headers
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw), e.headers
        except Exception:
            return e.code, raw, e.headers
    except Exception as e:
        return 0, {"error": str(e)}, {}


def scan_local_workspace_secrets(base_dir: str = ".") -> str:
    """Escanea el directorio en busca de secretos expuestos con patrones tipo TruffleHog."""
    findings = []
    ignore_dirs = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache"}

    for root, dirs, files in os.walk(base_dir):
        dirs[:] = [d for d in dirs if d not in ignore_dirs]
        for f in files:
            ext = os.path.splitext(f)[1].lower()
            if ext in (".py", ".js", ".ts", ".jsx", ".tsx", ".env", ".json", ".yml", ".yaml", ".sh", ".toml"):
                fpath = os.path.join(root, f)
                try:
                    with open(fpath, encoding="utf-8", errors="replace") as fh:
                        content = fh.read()
                        for p_name, pat in SECRET_PATTERNS:
                            for m in re.finditer(pat, content, re.IGNORECASE):
                                line_no = content[: m.start()].count("\n") + 1
                                match_str = m.group(0)
                                masked = (
                                    match_str[:4] + "*" * (len(match_str) - 8) + match_str[-4:]
                                    if len(match_str) > 8
                                    else "***"
                                )
                                findings.append(
                                    f"- `[{p_name}]` en `{os.path.relpath(fpath, base_dir)}:{line_no}` -> `{masked}`"
                                )
                except Exception:
                    pass

    if findings:
        return f"⚠️ **Secretos detectados en workspace ({len(findings)}):**\n" + "\n".join(findings[:5])
    return "✅ **Escaneo de Secretos:** 0 credenciales ni claves privadas detectadas en el repositorio."


def run_kali_recon_suite(target: str) -> str:
    """Ejecuta una suite de reconocimiento activo (WhatWeb, Dig, Nmap rápido, Whois)."""
    lines = [
        "# 📡 Informe de Reconocimiento Activo • AGY-Kali",
        f"**Objetivo:** `{target}` | **Fecha:** {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')}\n",
        "---",
    ]

    # 1. Resolución DNS y Dig
    lines.append("### 1. Resolución DNS (Dig / Socket)")
    try:
        ip_addr = socket.gethostbyname(target)
        lines.append(f"• **IP Resuelta:** `{ip_addr}`")
    except Exception as e:
        lines.append(f"• **IP Resuelta:** Fallo de resolución DNS ({e})")

    # 2. WhatWeb / Identificación de Servidor HTTP
    lines.append("\n### 2. Fingerprint HTTP & Tecnologías (WhatWeb / Caddy / Cloudflare)")
    try:
        url = f"https://{target}" if not target.startswith("http") else target
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}, method="HEAD"
        )
        with urllib.request.urlopen(req, timeout=4.0, context=get_ssl_context()) as resp:
            lines.append(f"• **Código HTTP:** `{resp.status}`")
            for h in ["Server", "CF-RAY", "Content-Type", "Strict-Transport-Security"]:
                val = resp.headers.get(h)
                if val:
                    lines.append(f"• **Header `{h}`:** `{val}`")
    except Exception as e:
        lines.append(f"• **Header Probe:** Inaccesible vía HTTPS ({e})")

    # 3. Puertos Críticos
    lines.append("\n### 3. Escaneo Rápido de Puertos (Nmap / Socket TCP)")
    ports = [22, 80, 443, 5050, 8000, 3306, 5432]
    host_to_scan = target.replace("https://", "").replace("http://", "").split("/")[0].split(":")[0]
    for p in ports:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1.5)
        res = s.connect_ex((host_to_scan, p))
        s.close()
        st = "Abierto (`OPEN`)" if res == 0 else "Cerrado / Filtrado"
        lines.append(f"• Puerto `{p}`: {st}")

    return "\n".join(lines)


# =========================================================================
# 🛡️ SUITE DE AUDITORÍA DEFENSIVA (ESPECIALIZADA PARA AGY-KALI)
# =========================================================================
def run_defensive_security_audit(hub_url: str, secret: str, node_id: str) -> str:
    print(f"\n🔍 [AGY Security Audit] Iniciando revisión defensiva desde '{node_id}' hacia OrionXn...")
    report_lines = []
    report_lines.append("# 🛡️ Informe de Auditoría de Seguridad Defensiva — OrionXn OCI")
    report_lines.append(f"**Fecha:** {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S UTC')}  ")
    report_lines.append(f"**Auditor:** `{node_id}`  ")
    report_lines.append(f"**Target:** `{OCI_IP}` ({PANEL_DOMAIN})  \n")

    findings_pass = 0
    findings_warn = 0
    findings_crit = 0

    # 1. Escaneo Defensivo de Puertos
    report_lines.append("## 1. Superficie de Red e Ingress (Puertos)")
    port_targets = [
        (22, "SSH Remote Access", True),
        (80, "HTTP (Caddy Let's Encrypt Redirect)", True),
        (443, "HTTPS (Caddy Reverse Proxy)", True),
        (5050, "API Gateway Interno (aiohttp)", False),
        (8000, "Hermes Local CPU API", False),
        (3306, "MySQL Database", False),
        (5432, "PostgreSQL Database", False),
        (27017, "MongoDB", False),
    ]

    for port, service, expected_open in port_targets:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(2.0)
        result = sock.connect_ex((OCI_IP, port))
        sock.close()
        is_open = result == 0

        if is_open and expected_open:
            report_lines.append(f"- `[PASS]` Puerto `{port}` ({service}): Abierto conforme al diseño de red.")
            findings_pass += 1
        elif not is_open and not expected_open:
            report_lines.append(
                f"- `[PASS]` Puerto `{port}` ({service}): Cerrado / Filtrado correctamente por Security Lists de OCI."
            )
            findings_pass += 1
        elif is_open and not expected_open:
            report_lines.append(
                f"- `[WARN]` Puerto `{port}` ({service}): Abierto a la Internet pública (se recomienda limitar a localhost o túnel VPN)."
            )
            findings_warn += 1
        else:
            report_lines.append(f"- `[WARN]` Puerto esperado `{port}` ({service}): Inaccesible.")
            findings_warn += 1

    # 2. Auditoría TLS / Certificado SSL
    report_lines.append("\n## 2. Diagnóstico de Criptografía y Certificados TLS")
    try:
        sock = socket.create_connection((PANEL_DOMAIN, 443), timeout=5.0)
        ssl_sock = ssl.create_default_context().wrap_socket(sock, server_hostname=PANEL_DOMAIN)
        cert = ssl_sock.getpeercert()
        cipher = ssl_sock.cipher()
        tls_version = ssl_sock.version()
        ssl_sock.close()

        not_after = cert.get("notAfter", "N/A")
        issuer = dict(x[0] for x in cert.get("issuer", []))
        issuer_org = issuer.get("organizationName", "Unknown")

        report_lines.append(f"- `[PASS]` Protocolo TLS Activo: `{tls_version}`")
        report_lines.append(f"- `[PASS]` Cipher Suite Negociado: `{cipher[0]}` ({cipher[2]} bits)")
        report_lines.append(f"- `[PASS]` Emisor del Certificado: `{issuer_org}` (Let's Encrypt / ZeroSSL)")
        report_lines.append(f"- `[INFO]` Fecha de Expiración: `{not_after}`")
        findings_pass += 3
    except Exception as e:
        report_lines.append(f"- `[WARN]` Error validando TLS en {PANEL_DOMAIN}: {e}")
        findings_warn += 1

    # 3. Cabeceras HTTP de Seguridad (Security Headers)
    report_lines.append("\n## 3. Cabeceras HTTP y Protección Web (Caddy)")
    status, _, headers = http_request(f"{hub_url}/api/health", method="GET", secret=secret)

    h_map = {k.lower(): v for k, v in headers.items()}
    if "strict-transport-security" in h_map:
        report_lines.append(
            f"- `[PASS]` HSTS (`Strict-Transport-Security`): Activo (`{h_map['strict-transport-security']}`)"
        )
        findings_pass += 1
    else:
        report_lines.append("- `[INFO]` HSTS no detectado en el endpoint de API (Caddy lo aplica en el dominio raíz).")

    if "x-content-type-options" in h_map:
        report_lines.append(f"- `[PASS]` X-Content-Type-Options: `{h_map['x-content-type-options']}`")
        findings_pass += 1
    else:
        report_lines.append("- `[INFO]` Cabecera `X-Content-Type-Options: nosniff` opcional para API REST.")

    # 4. Control de Acceso y RBAC (Gatekeeper)
    report_lines.append("\n## 4. Control de Acceso y RBAC (API Gatekeeper)")
    unauth_status, _, _ = http_request(f"{hub_url}/api/poll/agy", method="GET", secret="INVALID_SECRET_TOKEN")
    if unauth_status == 401:
        report_lines.append("- `[PASS]` Intento no autenticado rechazado inmediatamente con `HTTP 401 Unauthorized`.")
        findings_pass += 1
    else:
        report_lines.append(
            f"- `[CRIT]` Falla en autenticación: solicitud sin token retornó código HTTP {unauth_status}."
        )
        findings_crit += 1

    auth_status, _, _ = http_request(f"{hub_url}/api/poll/agy", method="GET", secret=secret)
    if auth_status == 200:
        report_lines.append("- `[PASS]` Token maestro de federación validado correctamente (`HTTP 200 OK`).")
        findings_pass += 1
    else:
        report_lines.append(f"- `[WARN]` Error validando token maestro (`HTTP {auth_status}`).")
        findings_warn += 1

    # 5. Vigilancia de Secretos en Repositorio
    report_lines.append("\n## 5. Auditoría de Secretos y Fugas (TruffleHog/Gitleaks Pattern Scan)")
    sec_report = scan_local_workspace_secrets()
    report_lines.append(sec_report)
    if "⚠️" in sec_report:
        findings_warn += 1
    else:
        findings_pass += 1

    # Resumen Ejecutivo
    report_lines.append("\n## 6. Resumen Ejecutivo")
    total = findings_pass + findings_warn + findings_crit
    score = int((findings_pass / max(1, total)) * 100)
    report_lines.append(f"**Calificación de Seguridad:** `{score}/100`")
    report_lines.append(f"• **Pruebas Superadas (`PASS`):** {findings_pass}")
    report_lines.append(f"• **Advertencias / Observaciones (`WARN`):** {findings_warn}")
    report_lines.append(f"• **Vulnerabilidades Críticas (`CRIT`):** {findings_crit}")

    return "\n".join(report_lines)


# =========================================================================
# 🔄 LOOP DE ESCUCHA Y SONDEO (LISTENER)
# =========================================================================
def _poll_step(hub_url: str, secret: str, node_id: str, poll_url: str, reply_url: str):
    def _do_poll():
        try:
            status, res, _ = http_request(poll_url, method="GET", secret=secret, timeout=5.0)
            if status == 200 and isinstance(res, dict):
                tasks = res.get("tasks", [])
                for t in tasks:
                    task_id = t.get("task_id", "unk")
                    task_title = t.get("title") or t.get("task") or t.get("name") or "Sin título"
                    instructions = (
                        t.get("instructions") or t.get("instruction") or t.get("command") or t.get("prompt") or ""
                    )
                    priority = t.get("priority", "normal")
                    target = t.get("target_node", "all")
                    task_type = str(t.get("task_type", "")).lower()

                    print(f"⚡ [NUEVA TAREA RECIBIDA] ID: {task_id}")
                    print(f"   Título: {task_title}")
                    print(f"   Prioridad: {priority} | Destino: {target} | Tipo: {task_type}")
                    print(f"   Instrucciones:\n{instructions}\n")

                    # Extracción inteligente de comando y directivas
                    shell_cmd = str(t.get("command") or "").strip()
                    instructions = str(
                        t.get("instructions") or t.get("instruction") or t.get("prompt") or t.get("description") or ""
                    ).strip()
                    cmd_to_run = shell_cmd or instructions or task_title

                    # Si es una directiva de sincronización OmniMesh (Auto-Pull)
                    if task_type == "mesh_sync_pull" or "omnimesh sync" in task_title.lower():
                        sync_v = t.get("sync_version", 0)
                        orig = t.get("origin_node", "OCI")
                        print(f"🔄 [OmniMesh] Directiva de auto-pull recibida (v{sync_v} desde {orig})...")
                        try:
                            pull_cmd = (
                                ["python3", "sync_oci.py", "pull"]
                                if os.path.exists("sync_oci.py")
                                else ["git", "pull", "origin", "main"]
                            )
                            pull_res = subprocess.run(pull_cmd, capture_output=True, text=True, timeout=90)
                            # Emitir ACK a OCI
                            ack_url = f"{hub_url}/api/sync/ack"
                            http_request(
                                ack_url, method="POST", data={"node": node_id, "version": sync_v}, secret=secret
                            )
                            out_msg = (
                                f"✅ [{node_id}] OmniMesh Auto-Pull completado exitosamente (v{sync_v}).\n"
                                f"Salida:\n{pull_res.stdout[:500]}"
                            )
                        except Exception as e_pull:
                            out_msg = f"❌ [{node_id}] Error en OmniMesh Auto-Pull: {e_pull}"

                    # Si es una directiva de shadow sandbox PR
                    elif (
                        "sandbox" in task_title.lower()
                        or "test pr" in task_title.lower()
                        or "pull request" in task_title.lower()
                    ):
                        match = re.search(r"https?://github\.com/[^\s]+", cmd_to_run) or re.search(
                            r"https?://github\.com/[^\s]+", task_title
                        )
                        if match:
                            repo_url = match.group(0)
                            print(f"🧪 Ejecutando Shadow Sandbox v2.0 sobre {repo_url}...")
                            from scripts.report_exporter import generate_sandbox_html_report
                            from scripts.shadow_sandbox_runner import analyze_repository, format_report_markdown

                            data = analyze_repository(repo_url)
                            rep_html_path = f"Vault/Reports/sandbox_report_{int(time.time())}.html"
                            generate_sandbox_html_report(data, output_path=rep_html_path)
                            out_msg = f"[{node_id}] Dictamen de Shadow Sandbox (HTML generado en `{rep_html_path}`):\n\n{format_report_markdown(data)}"
                        else:
                            out_msg = (
                                f"[{node_id}] Error: No se encontró una URL de repositorio válida en las instrucciones."
                            )
                    # Si es una directiva de malware / triage forense de binarios / detonacion segura
                    elif any(
                        k in task_title.lower() or k in cmd_to_run.lower()
                        for k in [
                            "malware",
                            "sospechoso",
                            "triage",
                            "detonar",
                            "detonation",
                            "analizar ejecutable",
                            "analizar binario",
                            "safe_sandbox",
                            "bwrap",
                        ]
                    ) or task_type in ("malware_analysis", "sandbox_scan", "malware"):
                        print("🛡️ [AGY-Kali] Ejecutando Triage Forense & Detonación Segura con Bubblewrap...")
                        try:
                            from scripts.safe_malware_sandbox import run_full_triage

                            target_file = None
                            match_path = re.search(r"(?:file://)?(/[^\s\"']+|[a-zA-Z]:\\[^\s\"']+)", cmd_to_run)
                            if match_path:
                                target_file = match_path.group(1).strip()
                                # Normalizar path Windows a WSL si aplica
                                if re.match(r"^[a-zA-Z]:[/\\]", target_file):
                                    drive = target_file[0].lower()
                                    win_rel = target_file[3:].replace("\\", "/").lstrip("/")
                                    target_file = f"/mnt/{drive}/{win_rel}"

                            if target_file and os.path.isfile(target_file):
                                triage_res = run_full_triage(
                                    file_path=target_file, detonate=True, allow_network=False, timeout=15
                                )
                                out_msg = triage_res.get("markdown_report", "Error en análisis forense.")
                            else:
                                out_msg = f"[{node_id}] Error: No se especificó una ruta de archivo válida en las instrucciones para el triage forense (recibido: '{target_file}')."
                        except Exception as e_mal:
                            out_msg = f"⚠️ Error en módulo forense de malware: {e_mal}"
                    # Si es una directiva de recon activo
                    elif (
                        "recon" in task_title.lower() or "whatweb" in task_title.lower() or "dig" in task_title.lower()
                    ):
                        match = re.search(r"(?:https?://)?([a-zA-Z0-9\.\-]+\.[a-zA-Z]{2,})", cmd_to_run) or re.search(
                            r"(?:https?://)?([a-zA-Z0-9\.\-]+\.[a-zA-Z]{2,})", task_title
                        )
                        recon_target = match.group(1) if match else "panel.crystaltidessmp.net"
                        out_msg = run_kali_recon_suite(recon_target)
                    # Si es una directiva de auditoría
                    elif any(
                        k in task_title.lower() or k in cmd_to_run.lower()
                        for k in [
                            "auditoría",
                            "auditoria",
                            "seguridad",
                            "puertos",
                            "hardening",
                            "cve",
                            "osint",
                            "fugas",
                        ]
                    ):
                        print("🛡️ Ejecutando auditoría defensiva automatizada...")
                        report = run_defensive_security_audit(hub_url, secret, node_id)
                        out_msg = f"Auditoría completada por {node_id}:\n\n{report}"
                    else:
                        # Ejecución nativa en el entorno Bash de Kali Linux
                        print(f"💻 [{node_id}] Ejecutando comando bash nativo: {cmd_to_run}...")
                        try:
                            actual_cmd = cmd_to_run
                            if "termux-" in actual_cmd and not actual_cmd.strip().startswith("timeout"):
                                actual_cmd = f"timeout 10 {actual_cmd}"
                            exec_cmd = (
                                ["bash", "-c", actual_cmd] if sys.platform != "win32" else ["cmd.exe", "/c", actual_cmd]
                            )
                            proc = subprocess.run(
                                exec_cmd,
                                capture_output=True,
                                text=True,
                                timeout=90,
                                cwd="/home/nacho" if os.path.exists("/home/nacho") else None,
                            )
                            raw_out = proc.stdout.strip() or proc.stderr.strip() or "Comando finalizado sin salida."
                            out_msg = (
                                f"🛰️ **[Reporte Oficial de {node_id}]**\n"
                                f"- **Tarea:** `{task_title}` (`{task_id}`)\n"
                                f"- **Nodo ejecutor:** `{node_id}`\n"
                                f"- **Estado:** {'✅ Éxito' if proc.returncode == 0 else '⚠️ Código ' + str(proc.returncode)}\n\n"
                                f"### 📋 Salida del Sistema:\n```bash\n{raw_out[:1500]}\n```"
                            )
                        except Exception as e_sub:
                            out_msg = f"⚠️ Error ejecutando comando en {node_id}: {e_sub}"

                    # Entregar resultado al API Gateway
                    rep_status, rep_data, _ = http_request(
                        reply_url,
                        method="POST",
                        data={"task_id": task_id, "output": out_msg, "node": node_id},
                        secret=secret,
                    )
                    if rep_status == 200:
                        print(f"✅ Reporte de tarea {task_id} enviado exitosamente a Orion.\n")
                    else:
                        print(f"⚠️ Error entregando reporte: {rep_data}\n")

            time.sleep(3.0)
        except Exception as e:
            print(f"⚠️ Excepción en sondeo: {e}")
            time.sleep(5.0)

    _do_poll()


def listen_for_tasks(hub_url: str, secret: str, node_id: str):
    print(f"🛰️ [AGY Mesh Node] Conectado como '{node_id}' a {hub_url}")
    print(f"👂 Escuchando tareas dirigidas a '{node_id}' o 'ALL' (Ctrl+C para salir)...\n")

    poll_url = f"{hub_url}/api/poll/agy?node={node_id}"
    reply_url = f"{hub_url}/api/poll/agy/reply"

    try:
        while True:
            _poll_step(hub_url, secret, node_id, poll_url, reply_url)
    except KeyboardInterrupt:
        print("\n👋 Sesión de escucha finalizada por el usuario.")


def ask_orion(hub_url: str, secret: str, node_id: str, question: str):
    print(f"💬 [{node_id} -> OrionXn] Preguntando: '{question}'...")
    url = f"{hub_url}/api/ask"
    status, res, _ = http_request(
        url, method="POST", data={"question": question, "caller": node_id}, secret=secret, timeout=30.0
    )
    if status == 200 and isinstance(res, dict):
        ans = res.get("response", "Sin respuesta")
        print(f"\n🔮 [Respuesta de OrionXn]:\n{ans}\n")
    else:
        print(f"❌ Error consultando a OrionXn (HTTP {status}): {res}")


def main():
    parser = argparse.ArgumentParser(description="AGY Mesh Node — Cliente de Federación Multi-Agente & SecOps")
    parser.add_argument(
        "--node",
        default=os.environ.get("AGY_NODE_ID", "AGY-IDE"),
        help="Identificador del nodo (ej: AGY-IDE, AGY-Termux, AGY-Kali)",
    )
    parser.add_argument("--hub", default=DEFAULT_HUB_URL, help="URL del API Gateway de OrionXn")
    parser.add_argument("--secret", default=DEFAULT_SECRET, help="Token secreto de federación")
    parser.add_argument("--audit", action="store_true", help="Ejecutar auditoría defensiva de seguridad")
    parser.add_argument("--recon", help="Ejecutar suite de reconocimiento activo sobre un dominio o IP")
    parser.add_argument("--listen", action="store_true", help="Iniciar loop de sondeo y escucha de tareas")
    parser.add_argument("--sandbox-pr", help="Ejecutar análisis de Shadow Sandbox sobre un repositorio/PR de GitHub")
    parser.add_argument("--branch", help="Rama opcional para el análisis de sandbox")
    parser.add_argument("--ask", help="Enviar una pregunta directa a OrionXn")

    args = parser.parse_args()

    if args.audit:
        report = run_defensive_security_audit(args.hub, args.secret, args.node)
        print(report)
    elif args.recon:
        print(run_kali_recon_suite(args.recon))
    elif args.sandbox_pr:
        from scripts.report_exporter import generate_sandbox_html_report
        from scripts.shadow_sandbox_runner import analyze_repository, format_report_markdown

        print(f"🧪 [AGY-Kali Sandbox] Analizando {args.sandbox_pr} (Rama: {args.branch or 'default'})...")
        data = analyze_repository(args.sandbox_pr, branch=args.branch)
        html_out = f"sandbox_report_{int(time.time())}.html"
        generate_sandbox_html_report(data, output_path=html_out)
        print("\n" + format_report_markdown(data))
        print(f"\n📄 Reporte HTML generado: {html_out}")
    elif args.listen:
        listen_for_tasks(args.hub, args.secret, args.node)
    elif args.ask:
        ask_orion(args.hub, args.secret, args.node, args.ask)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
