#!/usr/bin/env python3
"""
📄 OrionXn / AGY-Kali Security Report Exporter
Genera reportes de auditoría de seguridad y análisis de Pull Requests en formato HTML interactivo
y compatible con impresión directa a PDF.
"""

import os
import sys
from datetime import datetime
from typing import Any, Dict, Optional

# Forzar codificación UTF-8 en terminal de Windows
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{{TITLE}} — OrionXn Security Audit</title>
    <style>
        :root {
            --bg: #090d16;
            --card-bg: rgba(16, 24, 40, 0.85);
            --border: rgba(56, 189, 248, 0.2);
            --text: #f1f5f9;
            --text-muted: #94a3b8;
            --accent: #38bdf8;
            --accent-glow: rgba(56, 189, 248, 0.35);
            --pass: #10b981;
            --warn: #f59e0b;
            --crit: #ef4444;
            --code-bg: #030712;
        }
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
            background: var(--bg);
            color: var(--text);
            line-height: 1.6;
            padding: 2.5rem 1.5rem;
            min-height: 100vh;
        }
        .container {
            max-width: 960px;
            margin: 0 auto;
        }
        .header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            border-bottom: 1px solid var(--border);
            padding-bottom: 1.5rem;
            margin-bottom: 2rem;
        }
        .header h1 {
            font-size: 1.75rem;
            color: #fff;
            display: flex;
            align-items: center;
            gap: 0.75rem;
        }
        .badge-verdict {
            padding: 0.4rem 1rem;
            border-radius: 9999px;
            font-weight: 700;
            font-size: 0.875rem;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            background: {{VERDICT_BG}};
            color: #fff;
            box-shadow: 0 0 15px {{VERDICT_GLOW}};
        }
        .meta-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 1rem;
            margin-bottom: 2rem;
        }
        .meta-card {
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 0.75rem;
            padding: 1.25rem;
            backdrop-filter: blur(12px);
        }
        .meta-label {
            font-size: 0.75rem;
            text-transform: uppercase;
            color: var(--text-muted);
            letter-spacing: 0.05em;
            margin-bottom: 0.25rem;
        }
        .meta-value {
            font-size: 1.25rem;
            font-weight: 700;
            color: #fff;
        }
        .section-title {
            font-size: 1.25rem;
            margin: 2rem 0 1rem;
            color: var(--accent);
            display: flex;
            align-items: center;
            gap: 0.5rem;
        }
        .card {
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 0.75rem;
            padding: 1.25rem;
            margin-bottom: 1rem;
            backdrop-filter: blur(12px);
        }
        .item-row {
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding: 0.75rem 0;
            border-bottom: 1px solid rgba(255, 255, 255, 0.05);
        }
        .item-row:last-child { border-bottom: none; }
        .tag {
            padding: 0.2rem 0.6rem;
            border-radius: 0.375rem;
            font-size: 0.75rem;
            font-weight: 600;
        }
        .tag-pass { background: rgba(16, 185, 129, 0.2); color: var(--pass); border: 1px solid var(--pass); }
        .tag-warn { background: rgba(245, 158, 11, 0.2); color: var(--warn); border: 1px solid var(--warn); }
        .tag-crit { background: rgba(239, 68, 68, 0.2); color: var(--crit); border: 1px solid var(--crit); }
        pre, code {
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            background: var(--code-bg);
            border-radius: 0.5rem;
        }
        pre {
            padding: 1rem;
            overflow-x: auto;
            margin: 0.75rem 0;
            border: 1px solid rgba(255, 255, 255, 0.1);
            font-size: 0.85rem;
        }
        .diff-add { color: #34d399; }
        .diff-del { color: #f87171; }
        .footer {
            margin-top: 3rem;
            text-align: center;
            font-size: 0.8rem;
            color: var(--text-muted);
            border-top: 1px solid rgba(255, 255, 255, 0.05);
            padding-top: 1.5rem;
        }
        @media print {
            body { background: #fff; color: #000; padding: 0; }
            .card, .meta-card { background: #fff; border: 1px solid #ccc; color: #000; }
            .meta-value, .header h1 { color: #000; }
            pre { background: #f8f9fa; color: #000; border: 1px solid #ddd; }
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <div>
                <h1>🛡️ {{TITLE}}</h1>
                <p style="color: var(--text-muted); font-size: 0.875rem; margin-top: 0.25rem;">OrionXn Federated SecOps Mesh • Nodo: <strong>{{NODE_NAME}}</strong></p>
            </div>
            <div class="badge-verdict">{{VERDICT_TEXT}}</div>
        </div>

        <div class="meta-grid">
            <div class="meta-card">
                <div class="meta-label">Objetivo Evaluado</div>
                <div class="meta-value" style="font-size: 1rem; word-break: break-all;">{{TARGET}}</div>
            </div>
            <div class="meta-card">
                <div class="meta-label">Puntuación / Score</div>
                <div class="meta-value" style="color: {{SCORE_COLOR}};">{{SCORE}}</div>
            </div>
            <div class="meta-card">
                <div class="meta-label">Tiempo de Análisis</div>
                <div class="meta-value">{{ELAPSED}}s</div>
            </div>
            <div class="meta-card">
                <div class="meta-label">Fecha de Auditoría</div>
                <div class="meta-value" style="font-size: 0.9rem;">{{TIMESTAMP}}</div>
            </div>
        </div>

        {{CONTENT_SECTIONS}}

        <div class="footer">
            <p>Generado automáticamente por el subsistema de seguridad defensiva de <strong>OrionXn v2.0</strong> & <strong>AGY-Kali</strong>.</p>
            <p>Protocolo de Gobernanza: CEP-Level-4 • Documento clasificado para moderación y desarrollo interno.</p>
        </div>
    </div>
</body>
</html>
"""


def generate_sandbox_html_report(data: Dict[str, Any], output_path: Optional[str] = None) -> str:
    """Genera un reporte HTML visual para un análisis de Shadow Sandbox de PR."""
    verdict = data.get("verdict", "DESCONOCIDO")
    is_pass = data.get("passed", False)
    target = data.get("target", "N/A")
    branch = data.get("branch", "default")
    elapsed = data.get("elapsed_seconds", 0)
    timestamp = data.get("timestamp", datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"))

    verdict_bg = "#10b981" if is_pass else "#ef4444"
    verdict_glow = "rgba(16, 185, 129, 0.4)" if is_pass else "rgba(239, 68, 68, 0.4)"
    score_color = "#10b981" if is_pass else "#ef4444"

    stages = data.get("stages", {})
    sections = []

    # 1. Sección de Secretos
    secr = stages.get("secret_scanner", {})
    secr_html = ['<h2 class="section-title">🔑 1. Vigilante de Secretos y Credenciales</h2><div class="card">']
    if secr.get("status") == "FAIL":
        secr_html.append(
            f'<p style="color: var(--crit); font-weight: 700; margin-bottom: 0.75rem;">⚠️ Se detectaron {secr.get("leaks_count", 0)} credenciales expuestas en el repositorio:</p>'
        )
        secr_html.extend(
            f'<div class="item-row"><div><strong>[{l.get("type")}]</strong> en <code>{l.get("filename")}:{l.get("line_number")}</code></div><span class="tag tag-crit">{l.get("masked_secret")}</span></div>'
            for l in secr.get("leaks", [])
        )
    else:
        secr_html.append(
            '<div class="item-row"><div>Escaneo de tokens de Discord, GitHub, AWS y claves privadas RSA</div><span class="tag tag-pass">PASS (0 Fugas)</span></div>'
        )
    secr_html.append("</div>")
    sections.append("".join(secr_html))

    # 2. Sección SAST (Semgrep + Bandit)
    sast = stages.get("security_sast", {})
    sast_html = [
        '<h2 class="section-title">🛡️ 2. Análisis Estático de Seguridad (SAST: Semgrep & Bandit)</h2><div class="card">'
    ]
    sast_crit = sast.get("critical_count", 0)
    if sast_crit > 0:
        sast_html.append(
            f'<p style="color: var(--crit); font-weight: 700; margin-bottom: 0.75rem;">❌ {sast_crit} vulnerabilidades críticas detectadas:</p>'
        )
        sast_html.extend(
            f'<div class="item-row"><div><strong>[Semgrep/{s.get("severity")}]</strong> <code>{s.get("filename")}:{s.get("line_number")}</code><br><span style="color: var(--text-muted); font-size: 0.85rem;">{s.get("message")}</span></div><span class="tag tag-crit">{s.get("severity")}</span></div>'
            for s in sast.get("semgrep_issues", [])
        )
        sast_html.extend(
            f'<div class="item-row"><div><strong>[Bandit/{b.get("severity")}]</strong> <code>{b.get("filename")}:{b.get("line_number")}</code><br><span style="color: var(--text-muted); font-size: 0.85rem;">{b.get("issue_text")}</span></div><span class="tag tag-crit">{b.get("severity")}</span></div>'
            for b in sast.get("bandit_issues", [])
        )
    else:
        sast_html.append(
            '<div class="item-row"><div>Reglas OWASP Top 10 (Inyecciones SQL, RCE, Deserialización, Subprocess)</div><span class="tag tag-pass">PASS (0 Fallos)</span></div>'
        )
    sast_html.append("</div>")
    sections.append("".join(sast_html))

    # 3. Linter & Tests
    lint = stages.get("linter", {})
    tests = stages.get("unit_tests", {})
    quality_html = ['<h2 class="section-title">🧪 3. Calidad de Código & Pruebas Unitarias</h2><div class="card">']
    l_tag = "tag-pass" if lint.get("status") == "PASS" else "tag-warn"
    l_text = "PASS (Código Limpio)" if lint.get("status") == "PASS" else f"{lint.get('issues_count', 0)} Observaciones"
    quality_html.append(
        f'<div class="item-row"><div>Linter de Sintaxis y Anti-patrones (Ruff)</div><span class="tag {l_tag}">{l_text}</span></div>'
    )
    t_tag = "tag-pass" if tests.get("status") == "PASS" else "tag-crit"
    quality_html.append(
        f'<div class="item-row"><div>Suite de Pruebas Automatizadas (Pytest)</div><span class="tag {t_tag}">{tests.get("summary", "PASS")}</span></div>'
    )
    quality_html.append("</div>")
    sections.append("".join(quality_html))

    # 4. Parches de Auto-Remediación
    fixes = data.get("remediation_fixes", [])
    if fixes:
        fix_html = ['<h2 class="section-title">🔧 4. Parches de Auto-Remediación Generados (Diffs)</h2>']
        fix_html.extend(
            f'<div class="card"><strong>{f["title"]}</strong> (Archivo: <code>{f["filename"]}</code>)<pre><code>{f["diff"]}</code></pre></div>'
            for f in fixes
        )
        sections.append("".join(fix_html))

    html = HTML_TEMPLATE.replace("{{TITLE}}", "Dictamen de Shadow Sandbox")
    html = html.replace("{{NODE_NAME}}", "AGY-Kali / Docker Runner")
    html = html.replace("{{VERDICT_TEXT}}", verdict)
    html = html.replace("{{VERDICT_BG}}", verdict_bg)
    html = html.replace("{{VERDICT_GLOW}}", verdict_glow)
    html = html.replace("{{SCORE_COLOR}}", score_color)
    html = html.replace("{{TARGET}}", f"{target} (Rama: {branch})")
    html = html.replace("{{SCORE}}", "100/100" if is_pass else "FAIL")
    html = html.replace("{{ELAPSED}}", str(elapsed))
    html = html.replace("{{TIMESTAMP}}", timestamp)
    html = html.replace("{{CONTENT_SECTIONS}}", "\n".join(sections))

    if output_path:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(html)

    return html


def generate_osint_html_report(data: Dict[str, Any], output_path: Optional[str] = None) -> str:
    """Genera un reporte HTML visual para una auditoría OSINT de infraestructura."""
    score = data.get("score", 100)
    score_color = "#10b981" if score >= 85 else ("#f59e0b" if score >= 70 else "#ef4444")
    verdict_text = (
        "INFRAESTRUCTURA SEGURA"
        if score >= 85
        else ("OBSERVACIONES DEFENSIVAS" if score >= 70 else "VULNERABILIDAD DETECTADA")
    )
    verdict_bg = score_color
    verdict_glow = "rgba(56, 189, 248, 0.4)"

    sections = []

    # 1. Dominios y TLS
    dom_html = ['<h2 class="section-title">🌐 1. Certificados TLS y Dominios</h2><div class="card">']
    for d in data.get("domains", []):
        tag = "tag-pass" if d.get("status") == "PASS" else "tag-warn"
        dom_html.append(
            f'<div class="item-row"><div><strong>{d.get("domain")}</strong><br><span style="color: var(--text-muted); font-size: 0.85rem;">Emisor: {d.get("issuer", "N/A")} | Expira: {d.get("expires_at", "N/A")}</span></div><span class="tag {tag}">{d.get("days_left", "N/A")} días restantes</span></div>'
        )
    dom_html.append("</div>")
    sections.append("".join(dom_html))

    # 2. Puertos OCI
    port_html = ['<h2 class="section-title">🔌 2. Superficie de Ingress (Puertos OCI)</h2><div class="card">']
    for p in data.get("ports", []):
        tag = "tag-pass" if p.get("status") == "PASS" else "tag-warn"
        st = (
            "Abierto (Conforme)"
            if p.get("is_open") and p.get("expected_open")
            else (
                "Cerrado / Filtrado" if not p.get("is_open") and not p.get("expected_open") else "Alerta de Exposición"
            )
        )
        port_html.append(
            f'<div class="item-row"><div>Puerto <code>{p.get("port")}</code> ({p.get("service")})</div><span class="tag {tag}">{st}</span></div>'
        )
    port_html.append("</div>")
    sections.append("".join(port_html))

    # 3. CVEs
    cve_html = ['<h2 class="section-title">📦 3. Monitor de Vulnerabilidades CVE (OSV.dev)</h2><div class="card">']
    cves = data.get("cves", [])
    if cves:
        for c in cves:
            v_first = c.get("vulnerabilities", [{}])[0]
            cve_html.append(
                f'<div class="item-row"><div><strong>{c.get("package")} {c.get("version")}</strong><br><span style="color: var(--text-muted); font-size: 0.85rem;">{v_first.get("id")}: {v_first.get("summary")}</span></div><span class="tag tag-warn">CVE Detectado</span></div>'
            )
    else:
        cve_html.append(
            '<div class="item-row"><div>Dependencias base (aiohttp, discord.py, fastembed, edge-tts, caddy)</div><span class="tag tag-pass">0 CVEs Activos</span></div>'
        )
    cve_html.append("</div>")
    sections.append("".join(cve_html))

    html = HTML_TEMPLATE.replace("{{TITLE}}", "Auditoría OSINT de Infraestructura")
    html = html.replace("{{NODE_NAME}}", "AGY-Kali / OCI Sentinel")
    html = html.replace("{{VERDICT_TEXT}}", verdict_text)
    html = html.replace("{{VERDICT_BG}}", verdict_bg)
    html = html.replace("{{VERDICT_GLOW}}", verdict_glow)
    html = html.replace("{{SCORE_COLOR}}", score_color)
    html = html.replace("{{TARGET}}", f"OCI Host ({data.get('oci_ip', os.getenv("OCI_IP", ""))})")
    html = html.replace("{{SCORE}}", f"{score}/100")
    html = html.replace("{{ELAPSED}}", str(data.get("elapsed_seconds", 0)))
    html = html.replace("{{TIMESTAMP}}", data.get("timestamp", datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")))
    html = html.replace("{{CONTENT_SECTIONS}}", "\n".join(sections))

    if output_path:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(html)

    return html


if __name__ == "__main__":
    print("📄 OrionXn Report Exporter module loaded.")
