"""
🧪 Test Suite: Advanced RAG Techniques en Orion (Nir Diamant Alignment)
1. Semantic Chunking (Batch ONNX, preservación de bloques de código cercados y saltos de línea)
2. HyDE (Auto-detección interrogativa, Knowledge-Grounded PRF y generador personalizado)
3. Cross-Encoder Reranking (FlashRank ONNX calibrado en escala matemática RRF)
"""

import shutil
import tempfile
import unittest
from pathlib import Path

from memory_engine import GraphAwareMemoryEngine


class TestAdvancedRAGTechniques(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.test_dir = tempfile.mkdtemp(prefix="orion_rag_test_")
        cls.db_path = Path(cls.test_dir) / "test_rag.db"
        cls.engine = GraphAwareMemoryEngine(db_path=cls.db_path)

    @classmethod
    def tearDownClass(cls):
        cls.engine.close()
        shutil.rmtree(cls.test_dir, ignore_errors=True)

    def test_1_semantic_chunking_fences_and_newlines(self):
        """Verifica que Semantic Chunking detecta transiciones, respeta bloques ``` y mantiene saltos de línea."""
        sample_doc = (
            "# Arquitectura de Orion\n\n"
            "Orion utiliza un motor de inferencia híbrido con balanceo local sobre RTX 3080 Ti y fallback a la nube. "
            "El enrutamiento semántico clasifica la complejidad de cada consulta para minimizar latencia y consumo de VRAM.\n"
            "```python\n"
            "# Comentario en código que NO debe partirse como encabezado Markdown\n"
            "power_limit = 270\n"
            "```\n\n"
            "## Gestión de Cultivos Hidropónicos\n\n"
            "Los tomates hidropónicos requieren una conductividad eléctrica de 2.0 a 2.5 mS/cm durante la fase de floración. "
            "El pH óptimo del agua debe oscilar estrictamente entre 5.8 y 6.2 para evitar el bloqueo de nutrientes esenciales. "
            "La solución nutritiva debe oxigenarse continuamente con bombas de diafragma y recircularse cada 4 horas."
        )

        structural_chunks = self.engine._chunk_markdown(sample_doc, max_chunk_chars=400, method="structural")
        self.assertGreaterEqual(len(structural_chunks), 2)

        semantic_chunks = self.engine._chunk_markdown(sample_doc, max_chunk_chars=380, method="semantic")
        self.assertGreaterEqual(len(semantic_chunks), 2)

        # El bloque de código cercado con '# Comentario' no debe haberse truncado a mitad del fence
        code_chunks = [c for c in semantic_chunks if "power_limit = 270" in c]
        self.assertEqual(len(code_chunks), 1)
        self.assertIn("# Comentario en código", code_chunks[0])
        self.assertIn("```python\n", code_chunks[0])

        has_hydro_chunk = any("hidropónicos" in c.lower() or "conductividad" in c.lower() for c in semantic_chunks)
        self.assertTrue(has_hydro_chunk, "Debe existir un chunk semántico sobre hidroponía")

    def test_2_hyde_auto_detection_prf_and_search(self):
        """Verifica auto-detección HyDE, anclaje PRF en agent_facts y búsqueda densa híbrida."""
        self.assertTrue(self.engine._should_auto_hyde("¿Cómo mitigar el bloqueo de nutrientes en hidroponía?"))
        self.assertTrue(self.engine._should_auto_hyde("por qué falla el sensor de pH en el cultivo"))
        self.assertFalse(self.engine._should_auto_hyde("pH hidroponia"))

        # Registrar un hecho activo para verificar enriquecimiento PRF local sin sesgo de plantilla
        self.engine.store_fact_with_supersession(
            entity="hidroponía",
            entity_type="cultivo",
            relation="rango_ph_optimo",
            value="5.8 a 6.2 con agua desionizada",
        )

        query = "¿Cómo mitigar el bloqueo de nutrientes en hidroponía?"
        hypo = self.engine.generate_hypothetical_doc(query)
        self.assertIn("hidroponía", hypo.lower())
        self.assertIn("5.8 a 6.2", hypo)
        self.assertNotIn("arquitectura, funcionamiento, configuración", hypo)

        def custom_llm(_prompt: str) -> str:
            return "El bloqueo de nutrientes se soluciona regulando el pH a 5.8 y lavando sales."

        custom_hypo = self.engine.generate_hypothetical_doc(query, llm_fn=custom_llm)
        self.assertEqual(custom_hypo, "El bloqueo de nutrientes se soluciona regulando el pH a 5.8 y lavando sales.")

        conn = self.engine._get_connection()
        cur = conn.cursor()

        doc1 = (
            "Para corregir el bloqueo de nutrientes en sistemas hidropónicos, calibre el sensor de pH a 6.0 "
            "y enjuague el sustrato con agua desionizada durante 24 horas."
        )
        doc2 = "La GPU RTX 3080 Ti opera a un límite de potencia seguro de 270W mediante script de undervolt."

        vecs = self.engine._embed_batch([doc1, doc2])
        blob1 = self.engine._serialize_vec(vecs[0]) if vecs[0] else None
        blob2 = self.engine._serialize_vec(vecs[1]) if vecs[1] else None

        cur.execute(
            """
            INSERT OR REPLACE INTO vault_chunks (id, file_path, title, content, mtime, access_count, embedding)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("hydro#1", "Cultivos/Hidroponia.md", "Hidroponia", doc1, 1700000000.0, 5, blob1),
        )
        cur.execute(
            """
            INSERT OR REPLACE INTO vault_chunks (id, file_path, title, content, mtime, access_count, embedding)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("gpu#1", "Hardware/GPU.md", "GPU", doc2, 1700000000.0, 2, blob2),
        )

        cur.execute(
            "INSERT OR REPLACE INTO vault_chunks_fts (id, title, content, file_path) VALUES (?, ?, ?, ?)",
            ("hydro#1", "Hidroponia", doc1, "Cultivos/Hidroponia.md"),
        )
        cur.execute(
            "INSERT OR REPLACE INTO vault_chunks_fts (id, title, content, file_path) VALUES (?, ?, ?, ?)",
            ("gpu#1", "GPU", doc2, "Hardware/GPU.md"),
        )
        conn.commit()
        conn.close()

        results_hyde = self.engine.search(
            "¿Cómo solucionar el bloqueo de nutrientes en el cultivo?",
            top_k=2,
            use_hyde=None,  # Auto-activación por ser pregunta interrogativa
            hypothetical_doc=custom_hypo,
            rerank=False,
        )

        self.assertGreater(len(results_hyde), 0)
        self.assertEqual(results_hyde[0]["id"], "hydro#1")
        self.assertIn("snippet", results_hyde[0])
        self.assertNotIn("_boosts", results_hyde[0])

    def test_3_cross_encoder_reranking_calibrated_scale(self):
        """Verifica que FlashRank rerankea manteniendo la escala matemática RRF (< 2.5) sin distorsión 55x."""
        query = "configuración de energía y potencia de GPU en local"

        results = self.engine.search(
            query,
            top_k=2,
            rerank=True,
        )

        self.assertGreater(len(results), 0)
        top = results[0]
        self.assertEqual(top["id"], "gpu#1")
        # El score calibrado en escala RRF (max ~1.64 + boosts ~0.35) nunca debe inflarse a 55.0
        self.assertLessEqual(top["score"], 2.5)
        self.assertGreater(top["score"], 0.0)

        if self.engine.reranker:
            self.assertIn("cross_encoder_score", top)
            self.assertIsInstance(top["cross_encoder_score"], float)


if __name__ == "__main__":
    unittest.main()
