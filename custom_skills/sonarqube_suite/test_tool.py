#!/usr/bin/env python3
"""
Test unitario para sonarqube_suite en OrionXn.
"""

import contextlib
import os
import sys

if sys.platform.startswith("win"):
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from custom_skills.sonarqube_suite import tool


def test_server_status():
    result = tool.execute(action="server_status")
    assert "SonarQube Server Status" in result
    assert "Estado:" in result


def test_project_measures():
    result = tool.execute(action="project_measures", project_key="mvdiegosilva")
    assert "Métricas de Código" in result
    assert "Líneas de Código" in result


def test_quality_gate():
    result = tool.execute(action="quality_gate", project_key="mvdiegosilva")
    assert "Quality Gate" in result


def test_list_issues():
    result = tool.execute(action="list_issues", project_key="mvdiegosilva", limit=3)
    assert "Problemas Abiertos" in result or "No se encontraron problemas" in result


if __name__ == "__main__":
    print("--- Test Server Status ---")
    print(tool.execute(action="server_status"))
    print("\n--- Test Project Measures ---")
    print(tool.execute(action="project_measures", project_key="mvdiegosilva"))
    print("\n--- Test Quality Gate ---")
    print(tool.execute(action="quality_gate", project_key="mvdiegosilva"))
    print("\n--- Test List Issues ---")
    print(tool.execute(action="list_issues", project_key="mvdiegosilva", issue_type="BUG", limit=3))
