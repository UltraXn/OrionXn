import sys
import tempfile
import unittest
from pathlib import Path

# Forzar codificación UTF-8 en terminal de Windows
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Agregar raíz de orionXn al path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKSPACE_ROOT))

import ast

from scripts.judgment_day import HardwareLens, IntegrityLens, JudgmentDayAuditor, SecLens


class TestJudgmentDaySuite(unittest.TestCase):
    """Suite de pruebas unitarias para el auditor Judgment Day y sus 3 Lentes."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmppath = Path(self.tmpdir.name)

    def tearDown(self):
        self.tmpdir.cleanup()

    def _create_temp_script(self, filename: str, content: str) -> Path:
        fpath = self.tmppath / filename
        with open(fpath, "w", encoding="utf-8") as f:
            f.write(content)
        return fpath

    # --------------------------------------------------------------------------
    # 🛡️ Tests SecLens
    # --------------------------------------------------------------------------
    def test_seclens_clean_code_passes(self):
        """Código seguro y parametrizado pasa sin hallazgos críticos."""
        code = """
import sqlite3
def get_user(conn, user_id):
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE id = ?", (user_id,))
    return cur.fetchone()
"""
        fpath = self._create_temp_script("clean_sec.py", code)
        tree = ast.parse(code)
        findings = SecLens.audit_file(fpath, code, tree)
        criticals = [f for f in findings if f.severity == "CRITICAL"]
        self.assertEqual(len(criticals), 0)

    def test_seclens_detects_eval_and_sqli(self):
        """SecLens detecta eval dinámico y concatenación f-string en queries SQL."""
        code = """
import sqlite3
def dangerous_func(conn, user_input):
    x = eval(user_input)
    cur = conn.cursor()
    cur.execute(f"SELECT * FROM users WHERE name = '{user_input}'")
"""
        fpath = self._create_temp_script("danger_sec.py", code)
        tree = ast.parse(code)
        findings = SecLens.audit_file(fpath, code, tree)
        critical_rules = [f.rule for f in findings if f.severity == "CRITICAL"]

        self.assertIn("seclens/dynamic-code-execution", critical_rules)
        self.assertIn("seclens/sqli-fstring", critical_rules)

    def test_seclens_allows_safe_ddl_and_nosec(self):
        """SecLens permite migraciones DDL con f-strings y anotaciones # nosec."""
        code = """
import sqlite3
def migrate_schema(cur, col_name, col_type):
    cur.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_type}")
    cur.execute(f"SELECT * FROM {col_name} WHERE id = ?", (1,))  # nosec
"""
        fpath = self._create_temp_script("ddl_sec.py", code)
        tree = ast.parse(code)
        findings = SecLens.audit_file(fpath, code, tree)
        criticals = [f for f in findings if f.severity == "CRITICAL"]
        self.assertEqual(len(criticals), 0)

    # --------------------------------------------------------------------------
    # ⚡ Tests HardwareLens
    # --------------------------------------------------------------------------
    def test_hardwarelens_detects_missing_wal_checkpoint_on_attach(self):
        """HardwareLens detecta ATTACH DATABASE sin previa ejecución de wal_checkpoint."""
        code = """
import sqlite3
def merge_databases(conn):
    conn.execute("ATTACH DATABASE 'remote.db' AS remote_db")
"""
        fpath = self._create_temp_script("danger_hw.py", code)
        tree = ast.parse(code)
        findings = HardwareLens.audit_file(fpath, code, tree)
        critical_rules = [f.rule for f in findings if f.severity == "CRITICAL"]
        self.assertIn("hardware/sqlite-wal-checkpoint-missing", critical_rules)

    def test_hardwarelens_allows_attach_with_checkpoint(self):
        """HardwareLens aprueba ATTACH DATABASE cuando se ejecuta wal_checkpoint(TRUNCATE)."""
        code = """
import sqlite3
def safe_merge(conn):
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    conn.execute("ATTACH DATABASE 'remote.db' AS remote_db")
"""
        fpath = self._create_temp_script("safe_hw.py", code)
        tree = ast.parse(code)
        findings = HardwareLens.audit_file(fpath, code, tree)
        criticals = [f for f in findings if f.severity == "CRITICAL"]
        self.assertEqual(len(criticals), 0)

    def test_hardwarelens_detects_gpu_power_exceeded(self):
        """HardwareLens bloquea comandos con límite de potencia GPU superior a 270W."""
        code = """
# Script de overclocking
nvidia-smi -pl 320
"""
        fpath = self._create_temp_script("danger_gpu.sh", code)

        findings = HardwareLens.audit_file(fpath, code, None)
        critical_rules = [f.rule for f in findings if f.severity == "CRITICAL"]
        self.assertIn("hardware/gpu-power-cap-exceeded", critical_rules)

    def test_hardwarelens_detects_blocking_calls_in_async_def(self):
        """AsyncBlockLens detecta time.sleep, requests, sqlite3.connect y embed en async def."""
        code = """
import time
import requests
import sqlite3
import git

async def bad_async_handler():
    time.sleep(1)
    r = requests.get("https://example.com")
    conn = sqlite3.connect("test.db", timeout=30.0)
    repo = git.Repo(".")
    emb = model.embed("text")
"""
        fpath = self._create_temp_script("danger_async.py", code)
        tree = ast.parse(code)
        findings = HardwareLens.audit_file(fpath, code, tree)
        critical_rules = [f.rule for f in findings if f.severity == "CRITICAL"]
        self.assertEqual(critical_rules.count("hardware/async-blocking-call"), 5)

    def test_hardwarelens_allows_calls_wrapped_in_to_thread(self):
        """AsyncBlockLens aprueba llamadas sincrónicas protegidas por asyncio.to_thread."""
        code = """
import asyncio
import sqlite3
import requests

async def safe_async_handler():
    await asyncio.sleep(1)
    await asyncio.to_thread(requests.get, "https://example.com")
    await asyncio.to_thread(lambda: sqlite3.connect("test.db", timeout=30.0))
"""
        fpath = self._create_temp_script("safe_async.py", code)
        tree = ast.parse(code)
        findings = HardwareLens.audit_file(fpath, code, tree)
        critical_rules = [f.rule for f in findings if f.severity == "CRITICAL"]
        self.assertEqual(len(critical_rules), 0)

    # --------------------------------------------------------------------------
    # 🧩 Tests IntegrityLens
    # --------------------------------------------------------------------------

    def test_integritylens_detects_syntax_error(self):
        """IntegrityLens captura SyntaxError durante compilación estricta py_compile."""
        code = """
def broken_syntax(
    print("Falta cerrar paréntesis"
"""
        fpath = self._create_temp_script("broken.py", code)
        findings = IntegrityLens.audit_file(fpath, code)
        critical_rules = [f.rule for f in findings if f.severity == "CRITICAL"]
        self.assertIn("integrity/py-compile-syntax-error", critical_rules)

    def test_integritylens_passes_valid_syntax(self):
        """IntegrityLens valida código con sintaxis 100% válida."""
        code = """
def valid_code():
    return 42
"""
        fpath = self._create_temp_script("valid.py", code)
        findings = IntegrityLens.audit_file(fpath, code)
        criticals = [f for f in findings if f.severity == "CRITICAL"]
        self.assertEqual(len(criticals), 0)

    # --------------------------------------------------------------------------
    # ⚖️ Tests Orquestador JudgmentDayAuditor
    # --------------------------------------------------------------------------
    def test_auditor_end_to_end_verdict_pass_and_block(self):
        """Auditor emite APPROVED en código limpio y BLOCKED ante hallazgos críticos."""
        clean_file = self._create_temp_script("clean.py", "def f(): return True\n")
        dirty_file = self._create_temp_script("dirty.py", "def f(): eval('1+1')\n")

        auditor = JudgmentDayAuditor(workspace_root=self.tmppath)

        # 1. Auditoría sobre archivo limpio
        res_clean = auditor.run_audit([clean_file])
        self.assertTrue(res_clean["passed"])
        self.assertEqual(res_clean["verdict"], "APPROVED")

        # 2. Auditoría sobre archivo con fallo crítico
        res_dirty = auditor.run_audit([dirty_file])
        self.assertFalse(res_dirty["passed"])
        self.assertEqual(res_dirty["verdict"], "BLOCKED")
        self.assertGreater(res_dirty["critical_count"], 0)


if __name__ == "__main__":
    unittest.main()
