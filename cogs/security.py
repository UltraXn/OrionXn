"""
🛡️ OrionXn Security & OSINT Radar Cog
Centinela defensivo: Vigilancia OSINT de infraestructura, alertas CVE de dependencias
y Sandbox Efímero aislado de Pull Requests en Docker.
"""

import asyncio
import logging
import os
import socket
import ssl
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

logger = logging.getLogger("orionXn.cogs.security")

OCI_IP = os.getenv("OCI_IP", "")
MONITORED_DOMAINS = ["panel.crystaltidessmp.net", "orion-activity.pages.dev", "deadman-switch.ultraxn.workers.dev"]

CORE_PACKAGES_FOR_CVE = [
    ("aiohttp", "3.10.5"),
    ("discord.py", "2.4.0"),
    ("fastembed", "0.3.4"),
    ("edge-tts", "6.1.12"),
    ("caddy", "2.8.4"),
]


async def check_ssl_certificate(domain: str) -> Dict[str, Any]:
    """Verifica fecha de expiración y emisor de certificado SSL de un dominio."""
    try:
        loop = asyncio.get_running_loop()

        def _get_cert():
            sock = socket.create_connection((domain, 443), timeout=4.0)
            ctx = ssl.create_default_context()
            ssl_sock = ctx.wrap_socket(sock, server_hostname=domain)
            cert = ssl_sock.getpeercert()
            ssl_sock.close()
            return cert

        cert = await loop.run_in_executor(None, _get_cert)
        not_after_str = cert.get("notAfter", "")
        # Formato: 'Aug 28 12:00:00 2026 GMT'
        not_after = datetime.strptime(not_after_str, "%b %d %H:%M:%S %Y %Z")
        days_left = (not_after - datetime.utcnow()).days
        issuer = dict(x[0] for x in cert.get("issuer", []))
        issuer_name = issuer.get("organizationName") or issuer.get("commonName") or "Desconocido"

        return {
            "domain": domain,
            "status": "PASS" if days_left > 14 else "WARN",
            "days_left": days_left,
            "expires_at": not_after.strftime("%Y-%m-%d"),
            "issuer": issuer_name,
        }
    except Exception as e:
        return {"domain": domain, "status": "ERROR", "error": str(e)}


async def check_package_cve_osv(package_name: str, version: str) -> List[Dict[str, Any]]:
    """Consulta la base de datos de vulnerabilidades OSV.dev para un paquete específico."""
    url = "https://api.osv.dev/v1/query"
    payload = {
        "package": {"name": package_name, "ecosystem": "PyPI" if package_name != "caddy" else "Go"},
        "version": version,
    }
    vulnerabilities = []
    try:
        async with (
            aiohttp.ClientSession() as session,
            session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=5.0)) as resp,
        ):
            if resp.status == 200:
                data = await resp.json()
                vulns = data.get("vulns", [])
                vulnerabilities.extend(
                    {
                        "id": v.get("id"),
                        "summary": v.get("summary", "Sin resumen"),
                        "details": v.get("details", "")[:200],
                    }
                    for v in vulns
                )
    except Exception as e:
        logger.debug(f"Error consultando OSV para {package_name}: {e}")
    return vulnerabilities


def _check_port_sync(port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.5)
    r = s.connect_ex((OCI_IP, port))
    s.close()
    return r == 0


async def _audit_ports() -> List[Dict[str, Any]]:
    port_targets = [
        (22, "SSH", True),
        (80, "HTTP Caddy", True),
        (443, "HTTPS Caddy", True),
        (5050, "API Gateway Interno", False),
        (3306, "MySQL", False),
        (5432, "PostgreSQL", False),
    ]
    loop = asyncio.get_running_loop()
    ports_result = []
    for port, service, expected in port_targets:
        is_open = await loop.run_in_executor(None, _check_port_sync, port)
        status = "PASS" if is_open == expected else "WARN"
        ports_result.append(
            {
                "port": port,
                "service": service,
                "is_open": is_open,
                "expected_open": expected,
                "status": status,
            }
        )
    return ports_result


async def _audit_cves() -> List[Dict[str, Any]]:
    cves_result = []
    for pkg, fallback_ver in CORE_PACKAGES_FOR_CVE:
        resolved_ver = fallback_ver
        if pkg != "caddy":
            try:
                import importlib.metadata

                resolved_ver = importlib.metadata.version(pkg)
            except Exception:
                resolved_ver = fallback_ver

        vulns = await check_package_cve_osv(pkg, resolved_ver)
        if vulns:
            cves_result.append(
                {
                    "package": pkg,
                    "version": resolved_ver,
                    "vulnerabilities": vulns,
                }
            )
    return cves_result


def _calculate_osint_score(
    domains: List[Dict[str, Any]], ports: List[Dict[str, Any]], cves: List[Dict[str, Any]]
) -> int:
    deductions = 0
    for d in domains:
        if d.get("status") == "WARN":
            deductions += 15
        elif d.get("status") == "ERROR":
            deductions += 10
    for p in ports:
        if p.get("status") == "WARN":
            deductions += 10
    deductions += len(cves) * 20
    return max(0, 100 - deductions)


async def run_osint_recon_audit() -> Dict[str, Any]:
    """Ejecuta una auditoría OSINT completa de puertos, certificados TLS y CVEs conocidos."""
    t0 = time.time()
    domains = [await check_ssl_certificate(dom) for dom in MONITORED_DOMAINS]
    ports = await _audit_ports()
    cves = await _audit_cves()
    score = _calculate_osint_score(domains, ports, cves)

    return {
        "timestamp": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"),
        "oci_ip": OCI_IP,
        "domains": domains,
        "ports": ports,
        "cves": cves,
        "score": score,
        "elapsed_seconds": round(time.time() - t0, 2),
    }


class SecurityCog(commands.Cog, name="Seguridad & Sandbox"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.daily_osint_watchdog.start()

    def cog_unload(self):
        self.daily_osint_watchdog.cancel()

    @tasks.loop(hours=24)
    async def daily_osint_watchdog(self):
        """Centinela 24/7 de OSINT y CVEs."""
        try:
            audit = await run_osint_recon_audit()
            # Si hay advertencias de SSL expirando en < 14 días o CVEs detectados, alertar a moderadores
            expiring = [d for d in audit["domains"] if d.get("status") == "WARN"]
            has_cves = len(audit["cves"]) > 0

            if expiring or has_cves or audit["score"] < 80:
                logger.warning(
                    f"🚨 [Radar OSINT] Score: {audit['score']}/100 | "
                    f"Certificados por expirar: {len(expiring)} | "
                    f"CVEs detectados: {len(audit['cves'])}"
                )
                for d in expiring:
                    logger.warning(
                        f"⚠️ [Cert Expiring] {d['domain']}: Expira en {d['days_left']} días ({d['expires_at']})"
                    )
                for c in audit["cves"]:
                    logger.warning(f"⚠️ [CVE Detectado] {c['package']} {c['version']}: {len(c['vulnerabilities'])} CVEs")
            else:
                logger.info(
                    f"✅ [Radar OSINT] Auditoría saludable ({audit['score']}/100) en {audit['elapsed_seconds']}s"
                )
        except Exception as e:
            logger.error(f"Error en daily_osint_watchdog: {e}")

    @daily_osint_watchdog.before_loop
    async def before_daily_watchdog(self):
        await self.bot.wait_until_ready()

    security_group = app_commands.Group(
        name="osint", description="Radar de Seguridad OSINT, Exposición de Puertos y CVEs"
    )

    @security_group.command(name="scan", description="Ejecuta una auditoría OSINT completa de la infraestructura.")
    async def osint_scan(self, interaction: discord.Interaction):
        await interaction.response.defer()
        audit = await run_osint_recon_audit()

        embed = discord.Embed(
            title="🛡️ Radar OSINT & Vigilante de Seguridad • OrionXn",
            color=discord.Color.green() if audit["score"] >= 85 else discord.Color.orange(),
            timestamp=datetime.utcnow(),
        )
        embed.add_field(name="Calificación de Seguridad", value=f"**`{audit['score']}/100`**", inline=True)
        embed.add_field(name="IP Host", value=f"`{audit['oci_ip']}`", inline=True)
        embed.add_field(name="Latencia", value=f"`{audit['elapsed_seconds']}s`", inline=True)

        # Dominios
        dom_lines = []
        for d in audit["domains"]:
            icon = "✅" if d.get("status") == "PASS" else "⚠️"
            dom_lines.append(
                f"{icon} `{d['domain']}`: {d.get('days_left', 'N/A')} días restantes ({d.get('issuer', 'SSL')})"
            )
        embed.add_field(name="🌐 Certificados TLS / Dominios", value="\n".join(dom_lines), inline=False)

        # Puertos
        port_lines = []
        for p in audit["ports"]:
            icon = "✅" if p["status"] == "PASS" else "⚠️"
            st_text = "Abierto" if p["is_open"] else "Cerrado"
            port_lines.append(f"{icon} Puerto `{p['port']}` ({p['service']}): {st_text}")
        embed.add_field(name="🔌 Superficie de Ingress (Puertos)", value="\n".join(port_lines), inline=False)

        # CVEs
        if audit["cves"]:
            cve_lines = [
                f"⚠️ `{c['package']} {c['version']}`: {c['vulnerabilities'][0].get('id')} — {c['vulnerabilities'][0].get('summary')}"
                for c in audit["cves"]
            ]
            embed.add_field(name="📦 Vulnerabilidades de Dependencias", value="\n".join(cve_lines), inline=False)
        else:
            embed.add_field(
                name="📦 Dependencias Core", value="✅ Sin CVEs críticos reportados en OSV.dev", inline=False
            )

        # Generar reporte HTML y enviar como archivo adjunto
        import io

        from scripts.report_exporter import generate_osint_html_report

        html_content = generate_osint_html_report(audit)
        report_file = discord.File(
            io.BytesIO(html_content.encode("utf-8")), filename=f"osint_audit_{int(time.time())}.html"
        )
        await interaction.followup.send(embed=embed, file=report_file)

    @security_group.command(
        name="recon", description="Ejecuta reconocimiento activo (Nmap, WhatWeb, Dig) sobre un objetivo."
    )
    @app_commands.describe(target="Dominio o dirección IP a auditar")
    async def osint_recon(self, interaction: discord.Interaction, target: str):
        await interaction.response.defer()
        loop = asyncio.get_running_loop()
        from scripts.agy_mesh_node import run_kali_recon_suite

        recon_text = await loop.run_in_executor(None, run_kali_recon_suite, target)

        embed = discord.Embed(
            title=f"📡 Reconocimiento Activo • AGY-Kali ({target})",
            description=recon_text[:4000],
            color=discord.Color.blue(),
            timestamp=datetime.utcnow(),
        )
        await interaction.followup.send(embed=embed)

    sandbox_group = app_commands.Group(
        name="sandbox", description="Shadow Sandbox efímero para análisis de PRs y Repositorios"
    )

    @sandbox_group.command(name="test_pr", description="Evalúa un repositorio o PR en un contenedor Docker efímero.")
    @app_commands.describe(repo_url="URL del repositorio público de GitHub", branch="Rama o Pull Request opcional")
    async def sandbox_test_pr(self, interaction: discord.Interaction, repo_url: str, branch: Optional[str] = None):
        await interaction.response.defer()

        loop = asyncio.get_running_loop()
        import io

        from scripts.report_exporter import generate_sandbox_html_report
        from scripts.shadow_sandbox_runner import analyze_repository

        # Ejecutar análisis en executor sin bloquear el loop de Discord
        data = await loop.run_in_executor(None, analyze_repository, repo_url, branch)

        verdict = data.get("verdict", "DESCONOCIDO")
        is_pass = data.get("passed", False)

        embed = discord.Embed(
            title="🧪 Dictamen de Shadow Sandbox v2.0 • OrionXn",
            description=f"**Objetivo:** `{repo_url}` (Rama: `{branch or 'default'}`)\n**Veredicto:** **{verdict}**",
            color=discord.Color.green() if is_pass else discord.Color.red(),
            timestamp=datetime.utcnow(),
        )
        embed.add_field(name="Tiempo de Análisis", value=f"`{data.get('elapsed_seconds', 0)}s`", inline=True)

        stages = data.get("stages", {})

        # 1. Secretos
        secr = stages.get("secret_scanner", {})
        if secr.get("status") == "FAIL":
            embed.add_field(
                name="🔑 Vigilante de Secretos (TruffleHog)",
                value=f"❌ **{secr.get('leaks_count', 0)} credenciales expuestas**",
                inline=False,
            )
        else:
            embed.add_field(name="🔑 Vigilante de Secretos", value="✅ Sin tokens ni claves privadas", inline=True)

        # 2. SAST (Semgrep + Bandit)
        sec = stages.get("security_sast", {})
        sec_text = (
            "✅ 0 vulnerabilidades críticas"
            if sec.get("status") == "PASS"
            else f"❌ **{sec.get('critical_count', 0)} fallos críticos** (Semgrep: {sec.get('semgrep_count', 0)}, Bandit: {sec.get('bandit_count', 0)})"
        )
        embed.add_field(name="🛡️ Seguridad SAST (Semgrep + Bandit)", value=sec_text, inline=False)

        # 3. Ruff
        lint = stages.get("linter", {})
        lint_text = (
            "✅ Código limpio"
            if lint.get("status") == "PASS"
            else f"⚠️ {lint.get('issues_count', 0)} advertencias de estilo"
        )
        embed.add_field(name="📐 Linter (Ruff)", value=lint_text, inline=True)

        # 4. Pytest
        tests = stages.get("unit_tests", {})
        embed.add_field(
            name="🧪 Pruebas Unitarias", value=f"*{tests.get('summary', 'Sin suite de tests')}*", inline=True
        )

        # Generar reporte HTML interactivo
        html_report = generate_sandbox_html_report(data)
        report_file = discord.File(
            io.BytesIO(html_report.encode("utf-8")), filename=f"sandbox_report_{int(time.time())}.html"
        )
        await interaction.followup.send(embed=embed, file=report_file)

        # 5. Enviar parches de remediación si existen
        fixes = data.get("remediation_fixes", [])
        if fixes:
            for fix in fixes[:2]:
                fix_embed = discord.Embed(
                    title=f"🔧 Parche Sugerido: {fix['title']}",
                    description=f"Archivo: `{fix['filename']}`\n```diff\n{fix['diff']}\n```",
                    color=discord.Color.blue(),
                )
                await interaction.followup.send(embed=fix_embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(SecurityCog(bot))
