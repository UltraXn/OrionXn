"""
🧪 Test Suite: Radar OSINT Recon, Shadow Sandbox v3.0 & Report Exporter
"""

import asyncio
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def main():
    print("\n🔍 [1/5] Probando Dynamic Tool Retrieval para OSINT y Sandbox...")
    from tools import retrieve_relevant_tools

    tools_osint = retrieve_relevant_tools("orion haz un escaneo osint de los dominios y puertos")
    names_osint = [t["function"]["name"] for t in (tools_osint or [])]
    print(f"  • Herramientas recuperadas (OSINT): {names_osint}")
    assert "osint_recon_scan" in names_osint, "osint_recon_scan debería ser recuperado"

    tools_sandbox = retrieve_relevant_tools("prueba este pull request https://github.com/example/repo en sandbox")
    names_sandbox = [t["function"]["name"] for t in (tools_sandbox or [])]
    print(f"  • Herramientas recuperadas (Sandbox): {names_sandbox}")
    assert "shadow_sandbox_pr" in names_sandbox, "shadow_sandbox_pr debería ser recuperado"
    print("  ✅ Dynamic Tool Retrieval PASÓ con éxito.")

    print("\n🛡️ [2/5] Probando ejecución de Radar OSINT...")
    from cogs.security import run_osint_recon_audit

    audit = await run_osint_recon_audit()
    print(f"  • Calificación de Seguridad: {audit['score']}/100")
    print(f"  • Dominios Auditados: {len(audit['domains'])}")
    print(f"  • Puertos Auditados: {len(audit['ports'])}")
    print("  ✅ Radar OSINT PASÓ con éxito.")

    print("\n🔑 [3/5] Probando Vigilante de Secretos y Generador de Auto-Remediación...")
    from scripts.shadow_sandbox_runner import generate_remediation_diffs

    dummy_vulns = [
        {"issue_text": "subprocess with shell=True detected (b602)", "filename": "server/api.py", "line_number": 42},
        {"issue_text": "Possible SQL injection vector (b608)", "filename": "database/queries.py", "line_number": 105},
    ]
    diffs = generate_remediation_diffs(dummy_vulns)
    print(f"  • Parches de Remediación generados: {len(diffs)}")
    assert len(diffs) == 2, "Deben generarse 2 parches de remediación"
    print("  ✅ Generador de Auto-Remediación PASÓ con éxito.")

    print("\n📡 [4/5] Probando Suite de Reconocimiento Activo (AGY-Kali)...")
    from scripts.agy_mesh_node import run_kali_recon_suite

    recon_out = run_kali_recon_suite("panel.crystaltidessmp.net")
    print("  • Salida de Reconocimiento:")
    for line in recon_out.split("\n")[:8]:
        print(f"    {line}")
    assert "Informe de Reconocimiento" in recon_out, "Debe generar encabezado de reconocimiento"
    print("  ✅ Suite de Reconocimiento Activo PASÓ con éxito.")

    print("\n📄 [5/5] Probando Generador de Reportes HTML/PDF...")
    from scripts.report_exporter import generate_osint_html_report, generate_sandbox_html_report

    dummy_data = {
        "verdict": "🟢 APROBADO PARA MERGE",
        "passed": True,
        "target": "https://github.com/ultra-organization/example",
        "branch": "main",
        "timestamp": "2026-09-02 05:00:00 UTC",
        "elapsed_seconds": 14.5,
        "stages": {
            "secret_scanner": {"status": "PASS", "leaks_count": 0, "leaks": []},
            "security_sast": {"status": "PASS", "critical_count": 0, "semgrep_issues": [], "bandit_issues": []},
            "linter": {"status": "PASS", "issues_count": 0, "issues": []},
            "unit_tests": {"status": "PASS", "summary": "10 passed in 0.3s"},
        },
        "remediation_fixes": [],
    }
    html_sandbox = generate_sandbox_html_report(dummy_data)
    assert "<title>" in html_sandbox and "Shadow Sandbox" in html_sandbox
    html_osint = generate_osint_html_report(audit)
    assert "<title>" in html_osint and "Auditoría OSINT" in html_osint
    print(f"  • HTML Sandbox Report generado: {len(html_sandbox)} bytes")
    print(f"  • HTML OSINT Report generado: {len(html_osint)} bytes")
    print("  ✅ Generador de Reportes HTML/PDF PASÓ con éxito.")

    print("\n🎉 ¡TODAS LAS PRUEBAS DE DEVSECOPS, RECON KALI Y REPORT EXPORT PASARON SATISFACTORIAMENTE!")


if __name__ == "__main__":
    asyncio.run(main())
