import unittest

from tools import get_stable_cloud_tools, retrieve_relevant_tools


class TestPhase2DynamicTools(unittest.TestCase):
    def test_retrieve_tools_obsidian(self):
        tools = retrieve_relevant_tools("Busca en mis notas de obsidian sobre CrystalTides", perm_level=0)
        self.assertIsNotNone(tools)
        names = [t["function"]["name"] for t in tools]
        self.assertTrue(any("obsidian" in n for n in names))
        self.assertLessEqual(len(tools), 6)

    def test_retrieve_tools_bash(self):
        tools = retrieve_relevant_tools("Ejecuta un comando bash para ver el espacio en disco", perm_level=0)
        self.assertIsNotNone(tools)
        names = [t["function"]["name"] for t in tools]
        self.assertIn("execute_bash", names)

    def test_retrieve_tools_level1_security(self):
        # Nivel 1 no debe recibir execute_bash ni deadman_checkin
        tools = retrieve_relevant_tools("Ejecuta bash o haz checkin en deadman", perm_level=1)
        self.assertIsNotNone(tools)
        names = [t["function"]["name"] for t in tools]
        self.assertNotIn("execute_bash", names)
        self.assertNotIn("deadman_checkin", names)

    def test_retrieve_tools_level3_unauthorized(self):
        tools = retrieve_relevant_tools("Busca información", perm_level=3)
        self.assertIsNone(tools)

    def test_retrieve_tools_migrated_and_exposed_cloud_tools(self):
        voice_tools = retrieve_relevant_tools("Habla en el canal de voz ahora", perm_level=0)
        self.assertIsNotNone(voice_tools)
        self.assertIn("voice_speak", [t["function"]["name"] for t in voice_tools])

        battery_tools = retrieve_relevant_tools("Como está la bateria de termux?", perm_level=0)
        self.assertIsNotNone(battery_tools)
        self.assertIn("termux_battery_status", [t["function"]["name"] for t in battery_tools])

        pentest_tools = retrieve_relevant_tools("Corre una auditoria pentest OWASP sectdd", perm_level=0)
        self.assertIsNotNone(pentest_tools)
        self.assertIn("run_pentest_audit", [t["function"]["name"] for t in pentest_tools])

        trade_tools = retrieve_relevant_tools("Analiza el ticker NVDA para trading", perm_level=0)
        self.assertIsNotNone(trade_tools)
        self.assertIn("trade_analyze_asset", [t["function"]["name"] for t in trade_tools])

    def test_decision_engine_lvl1_rbac(self):
        tools_l0 = get_stable_cloud_tools(perm_level=0)
        tools_l1 = get_stable_cloud_tools(perm_level=1)
        self.assertIsNotNone(tools_l0)
        self.assertIsNotNone(tools_l1)
        self.assertIn("decision_engine", [t["function"]["name"] for t in tools_l0])
        self.assertNotIn("decision_engine", [t["function"]["name"] for t in tools_l1])

    def test_get_stable_cloud_tools_determinism(self):
        # El conjunto de herramientas para la nube debe ser idéntico y ordenado alfabéticamente para KV-Cache
        tools_1 = get_stable_cloud_tools(perm_level=0)
        tools_2 = get_stable_cloud_tools(perm_level=0)
        self.assertIsNotNone(tools_1)
        self.assertEqual(tools_1, tools_2)
        names = [t["function"]["name"] for t in tools_1]
        self.assertEqual(names, sorted(names), "Las herramientas deben estar estrictamente ordenadas alfabéticamente")

    def test_get_stable_cloud_tools_rbac(self):
        # Nivel 1 no debe tener acceso a herramientas de nivel 0 como execute_bash
        tools_l1 = get_stable_cloud_tools(perm_level=1)
        self.assertIsNotNone(tools_l1)
        names_l1 = [t["function"]["name"] for t in tools_l1]
        self.assertNotIn("execute_bash", names_l1)
        self.assertNotIn("deadman_checkin", names_l1)

        # Nivel 3 no debe tener acceso a ninguna herramienta
        tools_l3 = get_stable_cloud_tools(perm_level=3)
        self.assertIsNone(tools_l3)


if __name__ == "__main__":
    unittest.main()
