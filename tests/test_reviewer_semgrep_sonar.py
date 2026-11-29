import shutil

import pytest

from reviewer import aegis_secops
from reviewer.aegis_secops import _run_semgrep_sync
from reviewer.engine import build_sonar_section, extract_diff_paths, filter_sonar_issues
from reviewer.sonar_client import format_sonar_issues

DIFF = """--- a/src/db.py
+++ b/src/db.py
@@ -1,1 +1,2 @@
+x = 1
--- a/web/app.tsx
+++ b/web/app.tsx
@@ -1,1 +1,2 @@
+const y = 2
"""


def test_extract_diff_paths():
    assert extract_diff_paths(DIFF) == {"src/db.py", "web/app.tsx"}


def test_filter_sonar_issues_keeps_only_diff_files():
    issues = [
        {"component": "src/db.py", "rule": "python:S2077"},
        {"component": "src/other.py", "rule": "python:S1234"},
    ]
    assert filter_sonar_issues(issues, extract_diff_paths(DIFF)) == [issues[0]]


def test_format_sonar_issues():
    out = format_sonar_issues(
        [{"severity": "CRITICAL", "component": "db.py", "line": 5, "message": "SQLi", "rule": "S2077"}]
    )
    assert "`db.py:5`" in out
    assert "S2077" in out
    assert format_sonar_issues(None) == ""


def test_build_sonar_section():
    assert build_sonar_section(None) == ""
    section = build_sonar_section(
        {"quality_gate": {"status": "ERROR", "passed": False}, "measures": {"bugs": "3"}, "dashboard_url": "http://s/d"}
    )
    assert "SonarQube Quality Gate: 🔴 ERROR" in section
    assert "`3`" in section


def test_semgrep_missing_returns_empty(monkeypatch):
    monkeypatch.setattr(aegis_secops.shutil, "which", lambda _: None)
    assert _run_semgrep_sync({"a.py": "eval(input())"}) == []


def test_semgrep_blocks_path_traversal(monkeypatch, tmp_path):
    monkeypatch.setattr(aegis_secops.shutil, "which", lambda _: "semgrep")
    written = []

    def fake_run(cmd, **_):
        root = cmd[-1]
        written.extend(
            p.relative_to(root).as_posix() for p in __import__("pathlib").Path(root).rglob("*") if p.is_file()
        )
        return type("P", (), {"stdout": '{"results": []}'})()

    monkeypatch.setattr(aegis_secops.subprocess, "run", fake_run)
    _run_semgrep_sync({"../../evil.py": "x", "ok/safe.py": "y"})
    assert written == ["ok/safe.py"]


@pytest.mark.skipif(shutil.which("semgrep") is None, reason="Semgrep no instalado")
def test_semgrep_real_scan_detects_issue():
    code = "import subprocess\n\ndef run(cmd):\n    subprocess.call(cmd, shell=True)\n"
    findings = _run_semgrep_sync({"app/run.py": code})
    assert findings, "Semgrep p/default debería marcar subprocess con shell=True"
    assert findings[0]["component"] == "app/run.py"
    assert findings[0]["line"] == 4
