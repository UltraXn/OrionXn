import datetime
import sys
import tempfile
import unittest
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKSPACE_ROOT))

from memory_engine import GraphAwareMemoryEngine
from scripts.odd_engine import ODDEngine


class TestODDEngine(unittest.TestCase):
    """Pruebas unitarias para el motor ODD (Organic-Driven Development) en Orion."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root_dir = Path(self.tmpdir.name)
        self.odd_dir = self.root_dir / ".superpowers" / "odd"
        self.odd_dir.mkdir(parents=True, exist_ok=True)

        # Crear plantilla mínima en el entorno temporal
        self.template_path = self.odd_dir / "TEMPLATE.md"
        self.template_path.write_text(
            "# ODD Ledger — [Nombre]\n"
            "- **Fecha:** YYYY-MM-DD\n"
            "- **Complejidad:** Tier 2 (Media)\n\n"
            "## 3. 🧩 Slices Atómicos (< 400 líneas)\n"
            "- [ ] Slice 1: Test inicial\n"
            "- [ ] Slice 2: Implementación mínima\n\n"
            "## 4. 🧾 Recibos de Evidencia (Receipt-Driven Development / RDD)\n"
            "| Tipo de Recibo | Comando | Resultado | Estado |\n"
            "| :--- | :--- | :--- | :--- |\n"
            "| **Suite de Tests** | `pytest tests/test_...py` | Pendiente | ⏳ Pendiente |\n"
            "| **Integridad AST** | `python -m py_compile` | Pendiente | ⏳ Pendiente |\n"
            "| **Judgment Day 3-Lens** | `python sync_oci.py audit` | Pendiente | ⏳ Pendiente |\n",
            encoding="utf-8",
        )

        self.db_path = self.root_dir / "hermes_test.db"
        self.memory_engine = GraphAwareMemoryEngine(db_path=self.db_path)
        self.odd_engine = ODDEngine(workspace_root=self.root_dir, memory_engine=self.memory_engine)

    def tearDown(self):
        self.memory_engine.close()
        self.tmpdir.cleanup()

    def test_create_ledger_from_template(self):
        """Verifica la generación correcta del ledger ODD con fecha y slug."""
        ledger_path = self.odd_engine.create_ledger(
            feature_name="Dynamic Pacing",
            tier=2,
            branch="feat/dynamic-pacing",
        )
        self.assertTrue(ledger_path.exists())
        content = ledger_path.read_text(encoding="utf-8")
        today_str = datetime.date.today().isoformat()
        self.assertIn("Dynamic Pacing", content)
        self.assertIn(today_str, content)
        self.assertIn("feat/dynamic-pacing", content)
        self.assertIn("Tier 2", content)

    def test_parse_ledger_tasks(self):
        """Verifica el análisis de tareas completadas y pendientes en el ledger."""
        ledger_path = self.odd_engine.create_ledger("Audio Engine", tier=2)
        # Simular marcado de tareas
        content = ledger_path.read_text(encoding="utf-8")
        content = content.replace("- [ ] Slice 1: Test inicial", "- [x] Slice 1: Test inicial")
        ledger_path.write_text(content, encoding="utf-8")

        parsed = self.odd_engine.parse_ledger(ledger_path)
        self.assertEqual(parsed["feature_name"], "Audio Engine")
        self.assertEqual(parsed["total_tasks"], 2)
        self.assertEqual(parsed["completed_tasks"], 1)
        self.assertEqual(parsed["progress_pct"], 50.0)

    def test_sync_to_hermes_memory(self):
        """Verifica que el ledger ODD se sincronice como observación versionada en Hermes."""
        ledger_path = self.odd_engine.create_ledger("RAG Upgrade", tier=3)
        res = self.odd_engine.sync_to_memory(ledger_path)

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["topic_key"], "odd/tasks/rag-upgrade")
        self.assertEqual(res["revision_count"], 1)

        # Actualizar el ledger y re-sincronizar (debe generar revisión 2)
        content = ledger_path.read_text(encoding="utf-8") + "\n- [x] Extra Task"
        ledger_path.write_text(content, encoding="utf-8")

        res2 = self.odd_engine.sync_to_memory(ledger_path)
        self.assertEqual(res2["status"], "success")
        self.assertEqual(res2["revision_count"], 2)

    def test_stamp_receipts_in_ledger(self):
        """Verifica que los recibos de RDD se escriban correctamente en la tabla del ledger."""
        ledger_path = self.odd_engine.create_ledger("Secure Gateway", tier=2)
        receipts = {
            "Suite de Tests": {"resultado": "15 passed in 0.42s", "estado": "✅ APROBADO"},
            "Integridad AST": {"resultado": "0 errores de sintaxis", "estado": "✅ APROBADO"},
            "Judgment Day 3-Lens": {
                "resultado": "PASS (SecLens, HardwareLens, IntegrityLens)",
                "estado": "✅ APROBADO",
            },
        }

        self.odd_engine.stamp_receipts(ledger_path, receipts)
        updated_content = ledger_path.read_text(encoding="utf-8")

        self.assertIn("15 passed in 0.42s", updated_content)
        self.assertIn("0 errores de sintaxis", updated_content)
        self.assertIn("PASS (SecLens, HardwareLens, IntegrityLens)", updated_content)
        self.assertIn("✅ APROBADO", updated_content)


if __name__ == "__main__":
    unittest.main()
