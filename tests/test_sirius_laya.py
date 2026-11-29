#!/usr/bin/env python3
"""
Tests unitarios para las herramientas Laya en el servidor MCP de Sirius
"""

import asyncio
import json
import sys
import unittest
from pathlib import Path

# Asegurar importación de OrionXn
PROJECT_ROOT = str(Path(__file__).parent.parent)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

try:
    from navigator.sirius_mcp import sirius_laya_action, sirius_laya_choice, sirius_laya_verify

    _LAYA_AVAILABLE = True
except ImportError:
    _LAYA_AVAILABLE = False


@unittest.skipUnless(_LAYA_AVAILABLE, "Herramientas Laya legacy no disponibles en Sirius MCP")
class TestSiriusLayaMCP(unittest.TestCase):
    def test_sirius_laya_choice(self):
        async def _run():
            state = "El usuario está en el carrito y quiere finalizar la compra."
            question = "¿Cuál es el siguiente paso lógico?"
            criteria = json.dumps(
                {
                    "checkout": "Proceder al pago y finalizar compra",
                    "continue_shopping": "Seguir mirando otros productos",
                    "empty_cart": "Vaciar carrito",
                }
            )
            res_str = await sirius_laya_choice(state, question, criteria)
            return json.loads(res_str)

        data = asyncio.run(_run())
        self.assertEqual(data.get("status"), "SUCCESS")
        self.assertEqual(data.get("engine"), "laya-choice")
        choice_data = data.get("data", {})
        self.assertEqual(choice_data.get("choice"), "checkout")
        self.assertGreater(choice_data.get("confidence", 0), 0.33)

    def test_sirius_laya_verify(self):
        async def _run():
            statement = "¿Esta orden contiene un cobro por envío express?"
            res_str = await sirius_laya_verify(statement=statement, url=None, threshold=0.5)
            return json.loads(res_str)

        data = asyncio.run(_run())
        self.assertEqual(data.get("status"), "SUCCESS")
        self.assertEqual(data.get("engine"), "laya-noul")
        self.assertIn("verdict", data)
        self.assertIn("probability", data)
        self.assertIsInstance(data["verdict"], bool)

    def test_sirius_laya_action_with_mock(self):
        # Verificar que la función procesa la estructura sin errores
        async def _run():
            goal = "Hacer clic en el botón de pagar"
            res_str = await sirius_laya_action(goal=goal, url=None, max_elements=10)
            return json.loads(res_str)

        data = asyncio.run(_run())
        self.assertEqual(data.get("status"), "SUCCESS")
        self.assertEqual(data.get("engine"), "laya-system-1")
        self.assertIn(data.get("operation"), ("CLICK", "TYPE_TEXT", "SCROLL_DOWN", "DONE"))


if __name__ == "__main__":
    unittest.main()
