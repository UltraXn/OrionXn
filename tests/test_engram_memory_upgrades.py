import sys
import tempfile
import unittest
from pathlib import Path

# Añadir raíz de orionXn al path
WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKSPACE_ROOT))

from memory_engine import GraphAwareMemoryEngine
from scripts.smart_merger import SmartMerger


class TestEngramMemoryUpgrades(unittest.TestCase):
    """Suite de pruebas unitarias para las capacidades SOTA Engram integradas en Orion."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_vector_store.db"
        self.engine = GraphAwareMemoryEngine(db_path=self.db_path)

    def tearDown(self):
        self.engine.close()
        self.tmpdir.cleanup()

    def test_schema_initialization_and_wal(self):
        """Verifica que las tablas SOTA de Engram se inicializan con triggers y modo WAL."""
        conn = self.engine._get_connection()
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode")
        mode = cur.fetchone()[0]
        self.assertEqual(mode.lower(), "wal")

        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {r[0] for r in cur.fetchall()}
        required_tables = {
            "agent_observations",
            "agent_observations_fts",
            "agent_observations_history",
            "agent_relations",
            "agent_sessions",
            "sync_apply_deferred",
        }
        self.assertTrue(required_tables.issubset(tables), f"Faltan tablas: {required_tables - tables}")
        conn.close()

    def test_save_observation_with_topic_key_upsert(self):
        """Verifica que guardar con topic_key actúa como UPSERT versionado preservando historial."""
        # 1. Primera versión
        res1 = self.engine.save_observation(
            title="Modelo de Autenticación",
            content="Usamos JWT con tokens de 15 minutos en OCI.",
            type="architecture",
            topic_key="architecture/auth-model",
            scope="project",
            project="orionXn",
        )
        self.assertEqual(res1["status"], "success")
        self.assertEqual(res1["action"], "created")
        self.assertEqual(res1["revision_count"], 1)
        obs_id = res1["id"]

        # 2. Segunda versión (evolución de la decisión)
        res2 = self.engine.save_observation(
            title="Modelo de Autenticación v2",
            content="Migrado a PASETO v4 para mayor seguridad en el mesh.",
            type="architecture",
            topic_key="architecture/auth-model",
            scope="project",
            project="orionXn",
        )
        self.assertEqual(res2["status"], "success")
        self.assertEqual(res2["action"], "updated")
        self.assertEqual(res2["id"], obs_id)
        self.assertEqual(res2["revision_count"], 2)

        # 3. Comprobar auditoría en historial
        obs_detail = self.engine.get_observation(obs_id)
        self.assertIsNotNone(obs_detail)
        self.assertEqual(obs_detail["title"], "Modelo de Autenticación v2")
        self.assertEqual(obs_detail["revision_count"], 2)
        self.assertEqual(len(obs_detail["history"]), 1)
        self.assertEqual(obs_detail["history"][0]["revision"], 1)
        self.assertIn("JWT", obs_detail["history"][0]["content"])

    def test_save_observation_hash_deduplication(self):
        """Verifica que sin topic_key la deduplicación por hash no genera filas duplicadas."""
        res1 = self.engine.save_observation(
            title="Bugfix en puerto OCI",
            content="El puerto 20128 requería regla iptables.",
            type="bugfix",
            topic_key=None,
            scope="node_oci",
        )
        self.assertEqual(res1["status"], "success")
        self.assertEqual(res1["action"], "created")
        obs_id = res1["id"]

        # Reintento con contenido idéntico
        res2 = self.engine.save_observation(
            title="Bugfix en puerto OCI",
            content="El puerto 20128 requería regla iptables.",
            type="bugfix",
            topic_key=None,
            scope="node_oci",
        )
        self.assertEqual(res2["status"], "success")
        self.assertEqual(res2["action"], "deduplicated")
        self.assertEqual(res2["id"], obs_id)
        self.assertEqual(res2["duplicate_count"], 1)

    def test_progressive_disclosure_layers(self):
        """Verifica Progressive Disclosure: Capa 1 (compact), Capa 2 (timeline) y Capa 3 (full)."""
        # Guardar 3 observaciones secuenciales
        id1 = self.engine.save_observation("Paso 1", "Contenido extenso del paso 1 " * 10, topic_key="setup/step-1")[
            "id"
        ]
        id2 = self.engine.save_observation("Paso 2", "Contenido extenso del paso 2 " * 10, topic_key="setup/step-2")[
            "id"
        ]
        id3 = self.engine.save_observation("Paso 3", "Contenido extenso del paso 3 " * 10, topic_key="setup/step-3")[
            "id"
        ]

        # Capa 1: Búsqueda compacta (preview de ~100 tokens, sin contenido bruto)
        compact_results = self.engine.search_observations("paso", limit=5, compact=True)
        self.assertGreaterEqual(len(compact_results), 3)
        self.assertIn("snippet", compact_results[0])
        self.assertNotIn("content", compact_results[0])
        self.assertLessEqual(len(compact_results[0]["snippet"]), 160)

        # Capa 1 en modo full (compact=False)
        full_results = self.engine.search_observations("paso", limit=5, compact=False)
        self.assertIn("content", full_results[0])

        # Capa 2: Timeline alrededor de id2
        timeline = self.engine.get_observation_timeline(id2, window=1)
        self.assertEqual(timeline["target_id"], id2)
        self.assertEqual(len(timeline["before"]), 1)
        self.assertEqual(timeline["before"][0]["id"], id1)
        self.assertEqual(len(timeline["after"]), 1)
        self.assertEqual(timeline["after"][0]["id"], id3)

        # Capa 3: Detalle no truncado por ID
        detail = self.engine.get_observation(id2)
        self.assertEqual(detail["id"], id2)
        self.assertEqual(detail["topic_key"], "setup/step-2")
        self.assertIn("Contenido extenso del paso 2", detail["content"])

    def test_conflict_arbitrage_relations(self):
        """Verifica el arbitraje de conflictos semánticos entre observaciones."""
        obs1 = self.engine.save_observation(
            "Límite de potencia GPU",
            "Límite fijado en 270W para la RTX 3080 Ti.",
            topic_key="hardware/power-cap",
        )["id"]
        obs2 = self.engine.save_observation(
            "Benchmark GPU",
            "Intentar elevar límite a 320W en pruebas de estrés.",
            topic_key="hardware/benchmark-test",
        )["id"]

        # Registrar conflicto
        rel_res = self.engine.record_relation(
            source_id=obs2,
            target_id=obs1,
            relation="conflicts_with",
            reason="Excede el límite seguro de 270W de la PSU del host.",
            confidence=0.98,
        )
        self.assertEqual(rel_res["status"], "success")
        self.assertEqual(rel_res["relation"], "conflicts_with")

        # Consultar relaciones
        relations = self.engine.get_relations(obs_id=obs2)
        self.assertGreaterEqual(len(relations), 1)
        self.assertEqual(relations[0]["relation"], "conflicts_with")
        self.assertIn("PSU", relations[0]["reason"])

        # Arbitrar marcando supersedes / not_conflict
        supersede_res = self.engine.record_relation(
            source_id=obs1,
            target_id=obs2,
            relation="supersedes",
            reason="La regla de 270W se mantiene como mandatoria.",
            confidence=1.0,
        )
        self.assertEqual(supersede_res["relation"], "supersedes")

    def test_session_handoff_compaction_survival(self):
        """Verifica el guardado y recuperación de handoffs para supervivencia a compactación."""
        handoff = self.engine.save_session_handoff(
            session_id="sess_compact_01",
            goal="Implementar Progressive Disclosure en Orion",
            discoveries="El FTS5 con porter tokenizer reduce 85% del consumo de contexto.",
            accomplished=["Schema de SQLite actualizado", "Triggers FTS5 compilados"],
            next_steps=["Ejecutar pruebas unitarias", "Validar en OCI"],
            files_touched=["memory_engine.py", "tools.py"],
        )
        self.assertEqual(handoff["status"], "success")

        recent = self.engine.get_recent_session_handoffs(project="orionXn", limit=1)
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["session_id"], "sess_compact_01")
        self.assertIn("Progressive Disclosure", recent[0]["goal"])
        self.assertEqual(len(recent[0]["accomplished"]), 2)
        self.assertIn("memory_engine.py", recent[0]["files_touched"])

    def test_deferred_sync_queue_and_replay(self):
        """Verifica encolado y reproducción exitosa de mutaciones diferidas (sync resilience)."""
        obs_a = self.engine.save_observation("Obs A", "Contenido A", topic_key="test/obs-a")["id"]
        obs_b = self.engine.save_observation("Obs B", "Contenido B", topic_key="test/obs-b")["id"]

        # Encolar relación diferida
        queued = self.engine.queue_deferred_mutation(
            sync_id="sync_def_001",
            entity="relation",
            payload_dict={
                "source_id": obs_a,
                "target_id": obs_b,
                "relation": "compatible",
                "reason": "Probadas en conjunto",
            },
            error_msg="Target FK not yet available during network transfer",
        )
        self.assertTrue(queued)

        # Replay
        replay_stats = self.engine.replay_deferred_mutations(max_retries=5)
        self.assertEqual(replay_stats["retried"], 1)
        self.assertEqual(replay_stats["succeeded"], 1)
        self.assertEqual(replay_stats["failed"], 0)

        # Verificar que se aplicó la relación en agent_relations
        relations = self.engine.get_relations(obs_id=obs_a)
        self.assertTrue(any(r["relation"] == "compatible" for r in relations))

    def test_smart_merger_sqlite_wal_checkpoint(self):
        """Verifica que SmartMerger ejecuta checkpoints de WAL y fusiones atómicas limpiamente."""
        with tempfile.TemporaryDirectory() as tmpdir:
            loc_db = Path(tmpdir) / "local.db"
            rem_db = Path(tmpdir) / "remote.db"

            # Inicializar local
            engine_loc = GraphAwareMemoryEngine(db_path=loc_db)
            engine_loc.save_observation("Regla Local", "Solo en local", topic_key="env/local")

            # Inicializar remoto
            engine_rem = GraphAwareMemoryEngine(db_path=rem_db)
            engine_rem.save_observation("Regla Remota", "Solo en OCI", topic_key="env/remote")

            merger = SmartMerger()
            success = merger.merge_sqlite_db(loc_db, rem_db)
            self.assertTrue(success)

            # Verificar que local ahora contiene ambas reglas
            obs_local = engine_loc.search_observations("Regla", compact=False)
            topics = {o["topic_key"] for o in obs_local}
            self.assertIn("env/local", topics)
            self.assertIn("env/remote", topics)

            engine_loc.close()
            engine_rem.close()


if __name__ == "__main__":
    unittest.main()
