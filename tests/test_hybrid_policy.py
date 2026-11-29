"""
Test Unitario: Inferencia Híbrida (System 1 Direct Logits + Fallback)
"""

import asyncio
import contextlib
import sys
import unittest

# Forzar codificacion UTF-8 en consola Windows
if sys.platform == "win32":
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8")

from navigator.policy import NavDecision, choose_action_hybrid


class TestHybridPolicy(unittest.TestCase):
    def test_direct_logits_flow(self):
        page_state = {
            "url": "https://news.ycombinator.com",
            "title": "Hacker News",
            "text": "1. Show HN: Fast Web Browser Engine in Rust (245 points by orion)\n2. Ask HN: Favorite local models?",
            "actions": [
                {"id": "e1", "kind": "link", "label": "Show HN: Fast Web Browser Engine in Rust", "value": ""},
                {"id": "e2", "kind": "link", "label": "Ask HN: Favorite local models?", "value": ""},
                {"id": "e3", "kind": "searchbox", "label": "Search", "value": ""},
                {"id": "e4", "kind": "link", "label": "past", "value": ""},
                {"id": "e5", "kind": "link", "label": "comments", "value": ""},
            ],
        }
        goal = "Click on the Rust Browser Engine story"

        async def _run():
            decision, route = await choose_action_hybrid(
                goal=goal, page_state=page_state, history=[], min_confidence=0.10
            )
            return decision, route

        decision, route = asyncio.run(_run())

        print("\n" + "=" * 60)
        print(f"🎯 RUTA DE EJECUCIÓN: {route}")
        print(f"   Operación:  {decision.operation}")
        print(f"   Target ID:  {decision.target_id}")
        print(f"   Pensamiento: {decision.thought}")
        print("=" * 60)

        self.assertIsInstance(decision, NavDecision)
        self.assertIn(route, ("SYSTEM_1_DIRECT", "SYSTEM_2_GENERATIVE"))
        self.assertIsNotNone(decision.operation)


if __name__ == "__main__":
    unittest.main()
