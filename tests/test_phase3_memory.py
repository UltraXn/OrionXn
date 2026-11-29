import tempfile
import unittest
from pathlib import Path

from memory_engine import GraphAwareMemoryEngine


class TestPhase3Memory(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_memory.db"
        self.engine = GraphAwareMemoryEngine(db_path=self.db_path)

    def tearDown(self):
        self.engine.close()
        self.temp_dir.cleanup()

    def test_parse_frontmatter_tags_links(self):
        sample_markdown = """---
title: CrystalTides Project
type: project
status: active
---

# CrystalTidesSMP

Proyecto de servidor de Minecraft con plugins personalizados.
Relacionado con #infraestructura/oci y #minecraft.

Dependencias:
- Ver [[MASTER_INFRASTRUCTURE_ACCESS]] para credenciales.
- Conectado a [[DeadManSwitch]] y [[OrionXn|Agente de Discord]].
"""
        fm, tags, links = self.engine._parse_frontmatter_and_links(sample_markdown)
        self.assertEqual(fm.get("type"), "project")
        self.assertEqual(fm.get("status"), "active")
        self.assertIn("infraestructura/oci", tags)
        self.assertIn("minecraft", tags)
        self.assertIn("MASTER_INFRASTRUCTURE_ACCESS", links)
        self.assertIn("DeadManSwitch", links)
        self.assertIn("OrionXn", links)

    def test_fact_store(self):
        ok = self.engine.save_fact("Nacho", "prefiere", "Docker Compose y OCI Ampere")
        self.assertTrue(ok)
        facts = self.engine.get_facts_for_subject("Nacho")
        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0]["predicate"], "prefiere")
        self.assertEqual(facts[0]["object"], "Docker Compose y OCI Ampere")


if __name__ == "__main__":
    unittest.main()
