"""
🧪 Test Suite: Arquitectura de Memoria en 5 Capas (The 5-Layer Playbook - CoALA / Mem0 / Snowflake)
Valida:
1. Working Memory: Context Overflow Handler
2. Episodic Memory: Registro de episodios + Pre-task retrieval (FTS5 / BM25)
3. Semantic Memory: Ontología tipada + Supersession automática de hechos contradictorios
4. Procedural Memory: Promoción de skills con regla de 3 éxitos
5. Forgetting Engine: Poda por TTL (30d) + Detección de contradicciones
"""

import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contextlib

from memory_engine import GraphAwareMemoryEngine


class TestMemory5Layers(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_memory.db"
        self.engine = GraphAwareMemoryEngine(db_path=self.db_path)

    def tearDown(self):
        with contextlib.suppress(Exception):
            self.temp_dir.cleanup()

    # -------------------------------------------------------------------------
    # CAPA 2: Episodic Memory
    # -------------------------------------------------------------------------
    def test_layer2_episodic_record_and_retrieve(self):
        """Valida que los episodios se registren y se recuperen por similitud antes de una tarea."""
        ep1 = self.engine.record_episode(
            task_id="task_migration_01",
            task_description="Migrar base de datos SQLite agregando columna timeout",
            approach="Ejecutar script de migración con ALTER TABLE",
            outcome="failure",
            errors_encountered=["Cannot add column with non-constant default"],
            resolution="Usar valor constante en ALTER TABLE",
            key_decisions=["Evitar DEFAULT CURRENT_TIMESTAMP en ALTER TABLE"],
        )
        self.assertTrue(ep1)

        ep2 = self.engine.record_episode(
            task_id="task_migration_02",
            task_description="Migrar base de datos SQLite con valor constante",
            approach="Ejecutar ALTER TABLE con default constante",
            outcome="success",
            errors_encountered=[],
            resolution="Migración exitosa",
            key_decisions=["Usar DEFAULT ''"],
        )
        self.assertTrue(ep2)

        ep3 = self.engine.record_episode(
            task_id="task_docker_01",
            task_description="Reiniciar contenedor orionxn_bot en OCI",
            approach="docker restart orionxn_bot",
            outcome="success",
            errors_encountered=[],
            resolution="Contenedor saludable",
            key_decisions=["Verificar puerto 5050"],
        )
        self.assertTrue(ep3)

        # Pre-task retrieval: Al consultar por migración SQLite, debe recuperar ep1 y ep2
        retrieved = self.engine.retrieve_similar_episodes("migrar tabla sqlite", top_k=2)
        self.assertGreaterEqual(len(retrieved), 1)
        retrieved_ids = [r["task_id"] for r in retrieved]
        self.assertTrue("task_migration_01" in retrieved_ids or "task_migration_02" in retrieved_ids)
        self.assertNotIn("task_docker_01", retrieved_ids[:1])

    # -------------------------------------------------------------------------
    # CAPA 3: Semantic Memory (Ontology & Supersession - Snowflake Pattern)
    # -------------------------------------------------------------------------
    def test_layer3_semantic_supersession_and_conflicts(self):
        """Valida que hechos nuevos reemplacen a los antiguos (supersession) sin duplicar contradicciones."""
        # 1. Registrar hecho inicial
        fact1_id = self.engine.store_fact_with_supersession(
            entity="usuario_nero", entity_type="user", relation="prefers", value="Python", source_episode="task_init_01"
        )
        self.assertIsNotNone(fact1_id)

        active_facts = self.engine.get_active_facts_for_entity("usuario_nero")
        self.assertEqual(len(active_facts), 1)
        self.assertEqual(active_facts[0]["value"], "Python")
        self.assertEqual(active_facts[0]["status"], "active")

        # 2. El usuario cambia de preferencia a TypeScript -> Supersession automática
        fact2_id = self.engine.store_fact_with_supersession(
            entity="usuario_nero",
            entity_type="user",
            relation="prefers",
            value="TypeScript",
            source_episode="task_update_02",
        )
        self.assertIsNotNone(fact2_id)
        self.assertNotEqual(fact1_id, fact2_id)

        # El hecho 1 debe estar 'superseded' y apuntar al hecho 2
        conn = self.engine._get_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT status, superseded_by FROM agent_facts WHERE id = ?", (fact1_id,))
            row1 = cur.fetchone()
            self.assertEqual(row1[0], "superseded")
            self.assertEqual(row1[1], fact2_id)
        finally:
            conn.close()

        # Solo el hecho 2 debe figurar como activo
        active_facts_now = self.engine.get_active_facts_for_entity("usuario_nero")
        self.assertEqual(len(active_facts_now), 1)
        self.assertEqual(active_facts_now[0]["value"], "TypeScript")
        self.assertEqual(active_facts_now[0]["status"], "active")

    # -------------------------------------------------------------------------
    # CAPA 4: Procedural Memory (Skill Auto-Promotion)
    # -------------------------------------------------------------------------
    def test_layer4_skill_auto_promotion(self):
        """Valida que 3 éxitos consecutivos promuevan un método a Procedural Memory (Playbook)."""
        task_type = "deploy_cloud_worker"

        # Con 1 o 2 éxitos no debe promoverse aún
        self.engine.record_episode(
            "dep_01", "Desplegar worker en cloudflare", "npx wrangler deploy", "success", task_type=task_type
        )
        promoted = self.engine.check_skill_promotion(task_type, threshold=3)
        self.assertIsNone(promoted)

        self.engine.record_episode(
            "dep_02", "Desplegar worker en cloudflare", "npx wrangler deploy", "success", task_type=task_type
        )
        promoted = self.engine.check_skill_promotion(task_type, threshold=3)
        self.assertIsNone(promoted)

        # Tercer éxito consecutivo -> Promoción automática
        self.engine.record_episode(
            "dep_03", "Desplegar worker en cloudflare", "npx wrangler deploy", "success", task_type=task_type
        )
        promoted = self.engine.check_skill_promotion(task_type, threshold=3)
        self.assertIsNotNone(promoted)
        self.assertEqual(promoted["name"], f"skill_auto_{task_type}")

        # Pre-task match: La próxima vez que se consulte, debe encontrar la skill
        matched = self.engine.match_procedural_skill("desplegar worker cloudflare")
        self.assertIsNotNone(matched)
        self.assertIn("deploy_cloud_worker", matched["name"])

    # -------------------------------------------------------------------------
    # CAPA 5: Forgetting Engine (TTL Expiration & Cleanup)
    # -------------------------------------------------------------------------
    def test_layer5_forgetting_engine_expiration(self):
        """Valida que episodios mayores al TTL (30d) se expiren a menos que estén fijados (is_pinned=1)."""
        # Insertar episodio normal antiguo (hace 40 días)
        old_time = (datetime.now() - timedelta(days=40)).strftime("%Y-%m-%d %H:%M:%S")
        conn = self.engine._get_connection()
        try:
            conn.execute(
                """
                INSERT INTO agent_episodes (task_id, task_description, outcome, created_at, is_pinned)
                VALUES ('old_routine_task', 'Tarea rutinaria antigua', 'success', ?, 0)
            """,
                (old_time,),
            )
            # Insertar episodio crítico fijado antiguo (hace 45 días, is_pinned=1)
            conn.execute(
                """
                INSERT INTO agent_episodes (task_id, task_description, outcome, created_at, is_pinned)
                VALUES ('old_critical_task', 'Hito arquitectónico crítico', 'success', ?, 1)
            """,
                (old_time,),
            )
            conn.commit()
        finally:
            conn.close()

        # Ejecutar ciclo de olvido con TTL de 30 días
        summary = self.engine.run_forgetting_cycle(ttl_days=30)
        self.assertGreaterEqual(summary["expired_episodes_count"], 1)

        # Verificar que el rutinario expiró y el fijado sigue activo
        conn = self.engine._get_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT task_id FROM agent_episodes WHERE task_id = 'old_routine_task'")
            self.assertIsNone(cur.fetchone())
            cur.execute("SELECT task_id FROM agent_episodes WHERE task_id = 'old_critical_task'")
            self.assertIsNotNone(cur.fetchone())
        finally:
            conn.close()

    # -------------------------------------------------------------------------
    # CAPA 1: Working Memory Overflow Handler
    # -------------------------------------------------------------------------
    def test_layer1_context_overflow_extraction(self):
        """Valida que el handler de overflow extraiga decisiones y hechos antes de compactar."""
        mock_messages = [
            {"role": "user", "content": "Quiero migrar el bot a Python 3.12 y usar SQLite WAL"},
            {
                "role": "assistant",
                "content": "Entendido. He decidido configurar PRAGMA journal_mode=WAL y timeout 30.0",
            },
            {"role": "user", "content": "Perfecto, mantengamos esa decisión para todos los cogs"},
        ]

        extracted = self.engine.extract_overflow_memory(messages=mock_messages, task_id="overflow_session_99")
        self.assertTrue(extracted["success"])
        self.assertGreater(len(extracted["facts_extracted"]), 0)


if __name__ == "__main__":
    unittest.main()
