#!/usr/bin/env python3
"""
Test unitario e integración para la suite SonarQube en Orion Reviewer (Blade & Aegis).
"""

import asyncio
import contextlib
import os
import sys
from unittest.mock import AsyncMock, MagicMock

if sys.platform.startswith("win"):
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Mock de inference para aislar las pruebas de llamadas remotas y dependencias de red
mock_inference = MagicMock()
mock_engine = MagicMock()
mock_engine.chat_completion = AsyncMock()
mock_inference.engine = mock_engine
sys.modules["inference"] = mock_inference
sys.modules["inference.engine"] = mock_engine

from reviewer.aegis_secops import evaluate_aegis_secops
from reviewer.blade_architect import evaluate_blade_architect
from reviewer.engine import build_discord_embed, run_unified_audit
from reviewer.sonar_client import fetch_sonar_summary, map_repo_to_project_key


def test_map_repo_to_project_key():
    assert map_repo_to_project_key("veticlinic-pro") == "mvdiegosilva"
    assert map_repo_to_project_key("UltraXn/veticlinic-pro") == "mvdiegosilva"
    assert map_repo_to_project_key("https://github.com/UltraXn/veticlinic-pro.git") == "mvdiegosilva"
    assert map_repo_to_project_key("orionxn") == "orionxn"
    assert map_repo_to_project_key("my-other-service") == "my-other-service"


def test_fetch_sonar_summary():
    async def _run():
        summary = await fetch_sonar_summary("mvdiegosilva")
        # Si el servidor local está activo (Docker), validar su contenido real
        if summary:
            assert summary["project_key"] == "mvdiegosilva"
            assert "quality_gate" in summary
            assert "status" in summary["quality_gate"]
            assert "measures" in summary
            assert "ncloc" in summary["measures"]
            assert "code_smells" in summary
            assert "vulnerabilities" in summary
            print(
                f"\n[Test Sonar Client] QG Status: {summary['quality_gate']['status']}, Smells: {len(summary['code_smells'])}"
            )
        else:
            print("\n[Test Sonar Client] SonarQube offline o sin respuesta, prueba tolerante pasó.")

    asyncio.run(_run())


def test_blade_with_sonar():
    async def _run():
        diff_sample = """--- a/service.py
+++ b/service.py
@@ -10,3 +10,6 @@
+def complex_function(a, b, c):
+    // helper function to calculate
+    return a + b + c
"""
        mock_smells = [
            {
                "severity": "MAJOR",
                "component": "service.py",
                "line": 11,
                "message": "Cognitive Complexity is too high",
                "rule": "python:S3776",
            }
        ]
        mock_measures = {"cognitive_complexity": "24", "duplicated_lines_density": "4.2", "technical_debt_hours": 12.5}

        mock_llm_response = {
            "choices": [
                {
                    "message": {
                        "content": "### 🗡️ Orion Blade [Architect] — Dictamen de Esbeltez\n- **Estado:** ⚠️ GRASA DETECTADA\n- **📉 Ratio de Esbeltez:** +4 ➔ Propuesta: 2 (-50%)\n- **🔍 Diagnóstico Anatómico:** Función innecesaria con complejidad evitable."
                    }
                }
            ]
        }
        mock_engine.chat_completion.return_value = mock_llm_response

        res = await evaluate_blade_architect(
            repo="UltraXn/veticlinic-pro",
            diff_text=diff_sample,
            author="TestDev",
            sonar_code_smells=mock_smells,
            sonar_measures=mock_measures,
        )
        assert res["status"] in ("OPTIMO", "WARN", "CRITICAL")
        assert "Auditoría de Arquitectura & Smells SonarQube" in res["critique_markdown"]
        assert "S3776" in res["critique_markdown"]

    asyncio.run(_run())


def test_aegis_with_sonar():
    async def _run():
        diff_sample = """--- a/db.py
+++ b/db.py
@@ -5,3 +5,4 @@
+cursor.execute(f"SELECT * FROM users WHERE id = {user_id}")
"""
        mock_vulns = [
            {
                "severity": "CRITICAL",
                "component": "db.py",
                "line": 5,
                "message": "SQL Injection vulnerability",
                "rule": "python:S2077",
            }
        ]
        mock_hotspots = [
            {
                "severity": "MAJOR",
                "component": "db.py",
                "line": 5,
                "message": "Review database query",
                "rule": "python:S2077",
            }
        ]

        mock_llm_response = {
            "choices": [
                {
                    "message": {
                        "content": "### 🛡️ Orion Aegis [SecOps] — Dictamen de Ciberseguridad\n- **Estado:** 🚨 CRITICAL FAIL\n- **🔑 Secret Sentinel:** ✅ 0 credenciales\n- **🛡️ Análisis:** Vulnerabilidad crítica SQLi."
                    }
                }
            ]
        }
        mock_engine.chat_completion.return_value = mock_llm_response

        res = await evaluate_aegis_secops(
            repo="UltraXn/veticlinic-pro",
            diff_text=diff_sample,
            author="TestDev",
            sonar_vulnerabilities=mock_vulns,
            sonar_hotspots=mock_hotspots,
        )
        assert res["status"] == "CRITICAL"
        assert "Centinela SAST & Vulnerabilidades SonarQube" in res["critique_markdown"]
        assert "S2077" in res["critique_markdown"]

    asyncio.run(_run())


def test_unified_audit_with_sonar():
    async def _run():
        diff_sample = """--- a/app.py
+++ b/app.py
@@ -1,3 +1,5 @@
+import os
+# initialize variables
"""
        mock_llm_blade = {
            "choices": [
                {
                    "message": {
                        "content": "### 🗡️ Orion Blade [Architect] — Dictamen\n- **Estado:** 🟢 ÓPTIMO\n- **📉 Ratio de Esbeltez:** +2 ➔ 1"
                    }
                }
            ]
        }
        mock_llm_aegis = {
            "choices": [
                {"message": {"content": "### 🛡️ Orion Aegis [SecOps] — Dictamen\n- **Estado:** 🟢 PASS (BLINDADO)"}}
            ]
        }

        async def mock_chat(messages, **kwargs):
            first_msg = messages[0]["content"]
            if "ORION BLADE" in first_msg:
                return mock_llm_blade
            return mock_llm_aegis

        mock_engine.chat_completion.side_effect = mock_chat

        result = await run_unified_audit(
            repo="UltraXn/veticlinic-pro",
            commit_sha="abcdef123456",
            branch="feature/sonar-integration",
            author="Dev",
            diff_text=diff_sample,
        )

        assert result["status"] == "success"
        assert "markdown_report" in result
        assert "Orion Blade [Architect]" in result["markdown_report"]
        assert "Orion Aegis [SecOps]" in result["markdown_report"]

        # Si SonarQube local respondió, verificar su presencia en el reporte
        if result.get("sonar"):
            assert "SonarQube Quality Gate" in result["markdown_report"]
            embed = build_discord_embed(result)
            # Solo verificar embed no nulo si la librería discord está disponible
            import reviewer.engine as eng

            if getattr(eng, "discord", None):
                assert embed is not None

    asyncio.run(_run())


if __name__ == "__main__":
    test_map_repo_to_project_key()
    test_fetch_sonar_summary()
    test_blade_with_sonar()
    test_aegis_with_sonar()
    test_unified_audit_with_sonar()
    print("\n✅ Todos los tests locales completados exitosamente.")
