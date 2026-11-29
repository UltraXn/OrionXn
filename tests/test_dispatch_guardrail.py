import asyncio
import unittest

import config
from tools import retrieve_relevant_tools, tool_dispatch_task_to_agy


class TestDispatchGuardrail(unittest.TestCase):
    def test_retrieve_tools_encolar_agy(self):
        """Verifica que verbos imperativos como 'encolalo a agy ide' recuperen siempre dispatch_task_to_agy para Nero."""
        query = "Digo encolalo a agy ide ya que lo hiciste antes xD"
        tools = retrieve_relevant_tools(query, perm_level=0)
        self.assertIsNotNone(tools)
        names = [t["function"]["name"] for t in tools]
        self.assertIn("dispatch_task_to_agy", names, f"dispatch_task_to_agy debe estar presente en {names}")

    def test_retrieve_tools_rbac_exclusive_nero(self):
        """Verifica que usuarios que no sean Nero (perm_level >= 1) NO puedan obtener la tool dispatch_task_to_agy."""
        query = "encolalo a agy ide"
        # Nivel 1 (Co-operadores / otros)
        tools_lvl1 = retrieve_relevant_tools(query, perm_level=1)
        if tools_lvl1:
            names_lvl1 = [t["function"]["name"] for t in tools_lvl1]
            self.assertNotIn("dispatch_task_to_agy", names_lvl1)

        # Nivel 2 y 3
        tools_lvl2 = retrieve_relevant_tools(query, perm_level=2)
        if tools_lvl2:
            names_lvl2 = [t["function"]["name"] for t in tools_lvl2]
            self.assertNotIn("dispatch_task_to_agy", names_lvl2)

    def test_tool_dispatch_task_to_agy_rbac(self):
        """Verifica que tool_dispatch_task_to_agy deniegue la ejecución a cualquier nivel que no sea 0 (Nero)."""
        res = asyncio.run(tool_dispatch_task_to_agy(task="Test", instructions="ls", permission_level=1))
        self.assertIn("Permiso denegado", res)
        self.assertIn("EXCLUSIVO de Nero", res)

    def test_config_guardrails_present(self):
        """Verifica que config.py incluya las reglas estrictas anti-omisión y exclusividad para Nero."""
        prompt = config.SYSTEM_PROMPT
        self.assertIn(
            "PROHIBIDO AFIRMAR QUE UNA DIRECTIVA/TAREA FUE ENCOLADA O DESPACHADA A AGY SI NO SE INVOCÓ `dispatch_task_to_agy`",
            prompt,
        )
        self.assertIn("es OBLIGATORIO emitir la llamada de herramienta `dispatch_task_to_agy`", prompt)
        self.assertIn("Esta capacidad es EXCLUSIVA Y ÚNICAMENTE de Nero", prompt)

    def test_hallucination_pattern_detection(self):
        """Verifica la detección determinista de respuestas que afirman despacho a AGY."""
        from orion_bot import detect_hallucinated_dispatch

        # Caso 1: El bot dice que despachó pero no ejecutó la tool
        sample_response = "Listo, quedó despachada la directiva actualizada a AGY-IDE con la decisión de Podman."
        self.assertTrue(detect_hallucinated_dispatch(sample_response, executed_tools=[]))

        # Caso 2: El bot ejecutó la tool formalmente -> No es alucinación
        self.assertFalse(detect_hallucinated_dispatch(sample_response, executed_tools=["dispatch_task_to_agy"]))

        # Caso 3: Respuesta normal informativa no relacionada con despacho
        normal_response = "Podman es una alternativa rootless excelente a Docker."
        self.assertFalse(detect_hallucinated_dispatch(normal_response, executed_tools=[]))


if __name__ == "__main__":
    unittest.main()
