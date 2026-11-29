"""
Tests unitarios y de guardrails para Orion DOM-Navigator con unittest nativo.
"""

import asyncio
import unittest

from navigator.agent import FastDOMNavigator
from navigator.cdp_client import find_browser_executable
from navigator.policy import NavDecision, choose_action, format_action_space


class TestNavigator(unittest.TestCase):
    def test_find_browser_executable(self):
        """Verifica que el sistema encuentre al menos un navegador compatible."""
        browser_bin = find_browser_executable()
        self.assertIsNotNone(browser_bin, "Debe existir al menos Chrome, Edge o Chromium en el host.")

    def test_format_action_space(self):
        """Verifica que los elementos DOM se compriman adecuadamente."""
        actions = [
            {"id": "e1", "kind": "click", "label": "Buscar Vuelos", "rect": {"x": 10, "y": 20, "w": 100, "h": 30}},
            {"id": "e2", "kind": "fill", "label": "Origen", "value": "Santiago"},
            {"id": "e3", "kind": "select", "label": "Clase", "value": "Economy", "current_value": "Economy"},
        ]
        formatted = format_action_space(actions)
        self.assertIn("[e1] CLICK · Buscar Vuelos", formatted)
        self.assertIn('[e2] FILL · Origen (valor: "Santiago")', formatted)
        self.assertIn("[e3] SELECT · Clase", formatted)

    def test_nav_decision_validation(self):
        """Verifica la validación del esquema Pydantic para decisiones."""
        decision = NavDecision(thought="Hacer click en buscar", operation="CLICK", target_id="e1")
        self.assertEqual(decision.operation, "CLICK")
        self.assertEqual(decision.target_id, "e1")
        self.assertIsNone(decision.text_value)

        done_decision = NavDecision(
            thought="Vuelos encontrados", operation="DONE", final_answer="Vuelo a $120.000 encontrado en LATAM"
        )
        self.assertEqual(done_decision.operation, "DONE")
        self.assertIn("LATAM", done_decision.final_answer)

    def test_anti_ssrf_guardrail_blocks_private_targets(self):
        """Verifica que FastDOMNavigator bloquee URLs privadas y de metadatos de Cloud."""

        async def _run_tests():
            malicious_urls = [
                "http://127.0.0.1:8080/admin",
                "http://localhost/secret",
                "http://169.254.169.254/latest/meta-data/",
                "file:///etc/passwd",
                "ftp://example.com",
            ]
            for bad_url in malicious_urls:
                nav = FastDOMNavigator(start_url=bad_url, goal="Test SSRF")
                res = await nav.run()
                self.assertEqual(res["status"], "blocked", f"Debería haber bloqueado la URL: {bad_url}")
                err = res.get("error", "").lower()
                self.assertTrue(
                    "no permitido" in err or "bloquead" in err or "esquema" in err or "host" in err,
                    f"Error inesperado: {err}",
                )

        asyncio.run(_run_tests())

    def test_choose_action_with_mock_engine(self):
        """Verifica que choose_action procese correctamente la respuesta estructurada de un LLM simulado."""

        class MockEngine:
            async def chat_completion(self, messages, **kwargs):
                return {
                    "choices": [
                        {
                            "message": {
                                "content": '{"thought": "Clic en botón de búsqueda", "operation": "CLICK", "target_id": "e1", "text_value": null, "final_answer": null}'
                            }
                        }
                    ]
                }

        async def _run():
            page_state = {
                "url": "https://example.com",
                "title": "Example Page",
                "text": "Bienvenido a Example",
                "actions": [
                    {"id": "e1", "kind": "click", "label": "Buscar", "rect": {"x": 10, "y": 10, "w": 50, "h": 20}}
                ],
            }
            decision = await choose_action(
                goal="Buscar en la web", page_state=page_state, history=[], inference_engine=MockEngine()
            )
            self.assertEqual(decision.operation, "CLICK")
            self.assertEqual(decision.target_id, "e1")
            self.assertIn("búsqueda", decision.thought)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
