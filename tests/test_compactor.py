import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from compactor import OrionVerbatimCompactor


class TestCompactor(unittest.TestCase):
    def test_compactor_preserves_user_verbatim(self):
        messages = [
            {"role": "user", "content": "Critical directive: Never delete src/database.py and run audit."},
            {
                "role": "assistant",
                "content": "Running file inspection.",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "view_file", "arguments": json.dumps({"AbsolutePath": "src/database.py"})},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "SELECT * FROM users;\n" * 50},
            {
                "role": "assistant",
                "content": "Now editing database.",
                "tool_calls": [
                    {
                        "id": "call_2",
                        "type": "function",
                        "function": {
                            "name": "replace_file_content",
                            "arguments": json.dumps({"TargetFile": "src/database.py"}),
                        },
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_2", "content": "Replaced successfully."},
            {"role": "assistant", "content": "Done."},
        ]

        compactor = OrionVerbatimCompactor(scorer=None, preserve_recent_messages=1)
        res = compactor.compact(messages, use_scorer=False)

        # 1. El texto de usuario debe ser 100% idéntico caracter a caracter
        self.assertEqual(res.messages[0]["content"], "Critical directive: Never delete src/database.py and run audit.")

        # 2. La lectura previa debe estar podada con stub determinista
        tool_1_res = res.messages[2]["content"]
        self.assertIn("[Deterministic Pruning: File", tool_1_res)
        self.assertIn("superseded by", tool_1_res)

        # 3. La edición más reciente debe permanecer intacta
        self.assertEqual(res.messages[4]["content"], "Replaced successfully.")

        # 4. Reducción debe ser positiva
        self.assertGreater(res.stats.reduction_percentage, 30.0)
        self.assertEqual(res.stats.stage1_deterministic_pruned, 1)

    def test_b1_lifecycle_rules_new_tools(self):
        from compactor.lifecycle_rules import (
            CommandLifecycleAnalyzer,
            FileLifecycleAnalyzer,
            ToolInvocation,
            WebDOMNavigationLifecycleAnalyzer,
        )

        # 1. WRITE_TOOLS contains write_file and edit_hashlines
        self.assertIn("write_file", FileLifecycleAnalyzer.WRITE_TOOLS)
        self.assertIn("edit_hashlines", FileLifecycleAnalyzer.WRITE_TOOLS)

        # Test FileLifecycleAnalyzer with write_file
        invs = [
            ToolInvocation(
                index=1,
                tool_use_id="r1",
                tool_name="read_file",
                tool_input={"path": "main.py"},
                tool_result="content_old" * 20,
            ),
            ToolInvocation(
                index=2, tool_use_id="w1", tool_name="write_file", tool_input={"path": "main.py"}, tool_result="ok"
            ),
        ]
        pruned = FileLifecycleAnalyzer.apply(invs)
        self.assertEqual(pruned, 1)
        self.assertTrue(invs[0].superseded)
        self.assertIn("write_file", invs[0].pruned_result)

        # 2. COMMAND_TOOLS contains execute_bash
        self.assertIn("execute_bash", CommandLifecycleAnalyzer.COMMAND_TOOLS)
        cmd_invs = [
            ToolInvocation(
                index=1,
                tool_use_id="c1",
                tool_name="execute_bash",
                tool_input={"command": "cat missing"},
                tool_result="error: file not found\nTraceback (most recent call last):\n" + "x" * 400,
            ),
            ToolInvocation(
                index=2,
                tool_use_id="c2",
                tool_name="execute_bash",
                tool_input={"command": "ls"},
                tool_result="all good",
            ),
        ]
        cmd_pruned = CommandLifecycleAnalyzer.apply(cmd_invs)
        self.assertEqual(cmd_pruned, 1)
        self.assertTrue(cmd_invs[0].superseded)

        # 3. WEB_TOOLS contains web_render_dynamic and web_browse_markdown
        self.assertIn("web_render_dynamic", WebDOMNavigationLifecycleAnalyzer.WEB_TOOLS)
        self.assertIn("web_browse_markdown", WebDOMNavigationLifecycleAnalyzer.WEB_TOOLS)
        web_invs = [
            ToolInvocation(
                index=1,
                tool_use_id="web1",
                tool_name="web_render_dynamic",
                tool_input={"url": "https://example.com"},
                tool_result="<html>body content</html>\n" + "y" * 600,
            ),
            ToolInvocation(
                index=2,
                tool_use_id="web2",
                tool_name="web_browse_markdown",
                tool_input={"url": "https://example.com/next"},
                tool_result="# Next Page\nClean text",
            ),
        ]
        web_pruned = WebDOMNavigationLifecycleAnalyzer.apply(web_invs)
        self.assertEqual(web_pruned, 1)
        self.assertTrue(web_invs[0].superseded)


if __name__ == "__main__":
    unittest.main()
