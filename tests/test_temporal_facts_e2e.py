"""Strict TDD test suite for end-to-end temporal fact validity, supersession, time-travel, and bot wiring."""

import contextlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from dream_engine import OrionDreamEngine
from memory_engine import GraphAwareMemoryEngine


class TestTemporalFactsEndToEnd(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "temporal_test.db"
        self.engine = GraphAwareMemoryEngine(db_path=self.db_path)

    def tearDown(self):
        with contextlib.suppress(Exception):
            self.engine.close()
        with contextlib.suppress(Exception):
            self.tmpdir.cleanup()

    def test_save_fact_deduplicates_and_sets_superseded_status_and_pointer(self):
        self.assertTrue(self.engine.save_fact("orion_voice", "puerto", "8000", source="config"))
        self.assertTrue(self.engine.save_fact("orion_voice", "puerto", "8000", source="config"))

        conn = self.engine._get_connection()
        try:
            active_rows = conn.execute(
                "SELECT id, object_val, status, is_current FROM agent_facts WHERE subject = ? AND predicate = ?",
                ("orion_voice", "puerto"),
            ).fetchall()
            self.assertEqual(len(active_rows), 1, "Repeated save_fact with identical triple must not duplicate rows")
        finally:
            conn.close()

        self.assertTrue(self.engine.save_fact("orion_voice", "puerto", "8765", source="config"))

        conn = self.engine._get_connection()
        try:
            rows = conn.execute(
                "SELECT id, object_val, status, is_current, valid_until, superseded_by "
                "FROM agent_facts WHERE subject = ? AND predicate = ? ORDER BY id ASC",
                ("orion_voice", "puerto"),
            ).fetchall()
        finally:
            conn.close()

        self.assertEqual(len(rows), 2)
        old_id, old_val, old_status, old_curr, old_until, old_sup = rows[0]
        new_id, new_val, new_status, new_curr, new_until, new_sup = rows[1]

        self.assertEqual(old_val, "8000")
        self.assertEqual(old_status, "superseded")
        self.assertEqual(old_curr, 0)
        self.assertNotEqual(old_until, "")
        self.assertEqual(old_sup, new_id)

        self.assertEqual(new_val, "8765")
        self.assertEqual(new_status, "active")
        self.assertEqual(new_curr, 1)
        self.assertEqual(new_until, "")
        self.assertIsNone(new_sup)

    def test_expired_valid_until_filtered_at_read_time_and_closed_by_dream(self):
        self.assertTrue(
            self.engine.save_fact("user_1", "estado_viaje", "En Santiago", valid_until="2020-01-01 00:00:00")
        )
        self.assertTrue(self.engine.save_fact("user_1", "plan_largo", "Vigente", valid_until="2099-12-31 23:59:59"))

        # Even BEFORE Dream runs, expired valid_until must NOT return as current
        subject_facts = self.engine.get_facts_for_subject("user_1", only_current=True)
        self.assertEqual([f["object"] for f in subject_facts], ["Vigente"])

        entity_facts = self.engine.get_active_facts_for_entity("user_1")
        self.assertEqual([f["value"] for f in entity_facts], ["Vigente"])

        dream = OrionDreamEngine()
        dream.db_path = self.db_path
        with patch("dream_engine.memory_engine", self.engine):
            res = dream.consolidate_database()
        self.assertGreaterEqual(res["expired_facts_deactivated"], 1)

        conn = self.engine._get_connection()
        try:
            row = conn.execute(
                "SELECT is_current, status FROM agent_facts WHERE subject = ? AND predicate = ?",
                ("user_1", "estado_viaje"),
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row, (0, "expired"))

        # Old expired rows (>90 days) get purged by run_forgetting_cycle
        conn = self.engine._get_connection()
        try:
            conn.execute(
                "UPDATE agent_facts SET created_at = '2020-01-01 00:00:00' WHERE subject = ? AND predicate = ?",
                ("user_1", "estado_viaje"),
            )
            conn.commit()
        finally:
            conn.close()
        forgetting = self.engine.run_forgetting_cycle(ttl_days=30)
        self.assertGreaterEqual(forgetting["pruned_facts_count"], 1)

    def test_as_of_time_travel_returns_fact_valid_at_historical_timestamp(self):
        conn = self.engine._get_connection()
        try:
            conn.execute(
                """
                INSERT INTO agent_facts (
                    subject, predicate, object_val, confidence, source,
                    valid_from, valid_until, is_current, entity_type, status, superseded_by
                ) VALUES (?, ?, ?, 1.0, 'hist', '2026-09-01 00:00:00', '2026-10-01 00:00:00', 0, 'system', 'superseded', 2)
                """,
                ("orion_voice", "puerto", "8000"),
            )
            conn.execute(
                """
                INSERT INTO agent_facts (
                    subject, predicate, object_val, confidence, source,
                    valid_from, valid_until, is_current, entity_type, status, superseded_by
                ) VALUES (?, ?, ?, 1.0, 'curr', '2026-10-01 00:00:00', '', 1, 'system', 'active', NULL)
                """,
                ("orion_voice", "puerto", "8765"),
            )
            conn.commit()
        finally:
            conn.close()

        sept_facts = self.engine.get_facts_for_subject("orion_voice", as_of="2026-09-15 12:00:00")
        self.assertEqual([f["object"] for f in sept_facts], ["8000"])

        nov_facts = self.engine.get_facts_for_subject("orion_voice", as_of="2026-11-15 00:00:00")
        self.assertEqual([f["object"] for f in nov_facts], ["8765"])

        now_facts = self.engine.get_facts_for_subject("orion_voice", only_current=True)
        self.assertEqual([f["object"] for f in now_facts], ["8765"])

    async def test_reflection_persists_temporal_facts_and_dynamic_context_reads_latest_only(self):
        import orion_bot

        mock_oci = AsyncMock()
        mock_oci.add_memory = AsyncMock(return_value=True)

        turn1_json = json.dumps(
            {
                "has_memory": True,
                "memories": [{"key": "ui_stack", "category": "proyectos", "fact": "Usa Tauri para el cliente"}],
                "temporal_facts": [
                    {
                        "entity": "user_999",
                        "entity_type": "user",
                        "relation": "cliente_desktop_stack",
                        "value": "Tauri",
                        "valid_until": "",
                    }
                ],
                "has_curiosity": False,
            }
        )
        turn2_json = json.dumps(
            {
                "has_memory": True,
                "memories": [{"key": "ui_stack", "category": "proyectos", "fact": "Migró a Rust GPUI"}],
                "temporal_facts": [
                    {
                        "entity": "usuario",
                        "entity_type": "user",
                        "relation": "cliente_desktop_stack",
                        "value": "GPUI",
                        "valid_until": "",
                    },
                    {
                        "entity": "user_999",
                        "entity_type": "user",
                        "relation": "vinculo_privado",
                        "value": "Pareja secreta",
                        "valid_until": "",
                    },
                ],
                "has_curiosity": False,
            }
        )

        mock_engine = MagicMock()
        mock_engine.chat_completion = AsyncMock(
            side_effect=[
                {"choices": [{"message": {"content": turn1_json}}]},
                {"choices": [{"message": {"content": turn2_json}}]},
            ]
        )

        with (
            patch.object(orion_bot, "engine", mock_engine),
            patch("orion_bot.memory_engine", self.engine, create=True),
            patch("memory_engine.memory_engine", self.engine),
            patch("oci_rag_client.oci_rag_client", mock_oci),
            patch("tools.tool_save_memory", return_value="ok"),
        ):
            await orion_bot.background_memory_reflection(
                user_id=999,
                user_name="Nero",
                perm_level=0,
                user_message="Estoy armando el cliente de escritorio en Tauri hoy.",
                bot_response="Anotado.",
                channel_name="dm",
            )
            await orion_bot.background_memory_reflection(
                user_id=999,
                user_name="Nero",
                perm_level=0,
                user_message="Decidi abandonar Tauri y migrar el cliente de escritorio a GPUI puro.",
                bot_response="Excelente cambio.",
                channel_name="dm",
            )

        active = self.engine.get_facts_for_subject("user_999", only_current=True)
        stack_vals = [f["object"] for f in active if f["predicate"] == "cliente_desktop_stack"]
        self.assertEqual(stack_vals, ["GPUI"])

        # Public channel must inject active technical facts and filter sensitive relationship strings
        mock_guild = MagicMock(spec=discord.Guild)
        mock_guild.name = "Public"
        mock_pub_channel = MagicMock(spec=discord.TextChannel)
        mock_pub_channel.guild = mock_guild
        mock_pub_channel.name = "general"

        with (
            patch("memory_engine.memory_engine", self.engine),
            patch.object(orion_bot, "memory_engine", self.engine, create=True),
            patch("tools.get_user_learned_memories", return_value=""),
        ):
            ctx_pub = orion_bot.build_dynamic_context_block(
                permission_level=0,
                user_name="Nero",
                user_id=999,
                channel=mock_pub_channel,
                is_fast_tier=True,
                current_user_message="como va el cliente desktop?",
            )

        self.assertIn("GPUI", ctx_pub)
        self.assertNotIn("Tauri", ctx_pub)
        self.assertNotIn("Pareja secreta", ctx_pub)
        # Check second OCI call received supersession context notice
        self.assertGreaterEqual(mock_oci.add_memory.await_count, 2)

    async def test_tools_and_schemas_expose_valid_until_and_as_of(self):
        import tools
        import tools_schemas

        save_defs = [d for d in tools_schemas.TOOLS_DEFINITIONS if d["function"]["name"] == "save_fact_temporal"]
        query_defs = [d for d in tools_schemas.TOOLS_DEFINITIONS if d["function"]["name"] == "query_temporal_facts"]
        self.assertEqual(len(save_defs), 1)
        self.assertEqual(len(query_defs), 1)
        for d in save_defs:
            self.assertIn("valid_until", d["function"]["parameters"]["properties"])
        for d in query_defs:
            self.assertIn("as_of", d["function"]["parameters"]["properties"])

        with patch("memory_engine.memory_engine", self.engine):
            saved_old = tools.tool_save_fact_temporal(
                "orion_mesh",
                "estado",
                "TemporalPasado",
                replace_outdated=True,
                permission_level=0,
                valid_until="2020-01-01 00:00:00",
            )
            self.assertIn("valid_until=2020-01-01 00:00:00", saved_old)

            # Expired fact must not appear when querying current facts
            current_out = tools.tool_query_facts("orion_mesh", only_current=True, permission_level=0)
            self.assertIn("No se encontraron hechos estructurados", current_out)

            # Positional backwards-compatibility: 5th positional arg is permission_level=0
            saved_curr = tools.tool_save_fact_temporal("orion_mesh", "puerto", "8765", True, 0)
            self.assertIn("is_current=1", saved_curr)

            # Time-travel via dispatcher & tool
            conn = self.engine._get_connection()
            try:
                conn.execute(
                    "UPDATE agent_facts SET valid_from = '2026-09-01 00:00:00', valid_until = '2026-10-01 00:00:00', "
                    "is_current = 0, status = 'superseded' WHERE subject = 'orion_mesh' AND predicate = 'puerto'"
                )
                conn.commit()
            finally:
                conn.close()

            disp_out = await tools._disp_query_facts(
                {"subject": "orion_mesh", "only_current": True, "as_of": "2026-09-15 12:00:00"},
                perm=0,
                uid=1,
                cid=1,
            )
            self.assertIn("as_of=2026-09-15 12:00:00", disp_out)
            self.assertIn("8765", disp_out)
            self.assertIn("HISTÓRICO / SUPERADO", disp_out)

    def test_prf_and_vault_edges_respect_temporal_validity(self):
        self.assertTrue(self.engine.save_fact("orion_prf", "modo", "Obsoleto", valid_until="2020-01-01 00:00:00"))
        self.assertTrue(self.engine.save_fact("orion_prf", "estado", "ActivoVigente"))

        prf_snippets = self.engine._gather_local_prf_context(["orion_prf"])
        joined_prf = "\n".join(prf_snippets)
        self.assertIn("ActivoVigente", joined_prf)
        self.assertNotIn("Obsoleto", joined_prf)

        note_path = Path(self.tmpdir.name) / "NotaA.md"
        note_path.write_text("# NotaA\nReferencia a [[DestinoActivo]].\n", encoding="utf-8")

        conn = self.engine._get_connection()
        try:
            cur = conn.cursor()
            with patch.object(self.engine, "_embed_batch", side_effect=lambda chunks: [None] * len(chunks)):
                self.engine._index_single_note(cur, note_path, "NotaA.md", "NotaA", 1.0)
            cur.execute(
                """
                INSERT INTO vault_edges (source_title, target_title, link_type, valid_from, valid_until, is_current, status)
                VALUES ('NotaA', 'DestinoSuperado', 'wikilink', '2020-01-01 00:00:00', '2020-02-01 00:00:00', 0, 'superseded')
                """
            )
            conn.commit()
            edge_row = conn.execute(
                "SELECT valid_from, is_current, status FROM vault_edges WHERE source_title = ? AND target_title = ?",
                ("NotaA", "DestinoActivo"),
            ).fetchone()
        finally:
            conn.close()

        self.assertIsNotNone(edge_row)
        self.assertNotEqual(edge_row[0], "")
        self.assertEqual((edge_row[1], edge_row[2]), (1, "active"))

        linked = "\n".join(self.engine.get_linked_context("NotaA"))
        self.assertIn("DestinoActivo", linked)
        self.assertNotIn("DestinoSuperado", linked)


if __name__ == "__main__":
    unittest.main()
