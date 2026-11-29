import ast
import re
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from typing import List


def _load_orion_bot_helpers():
    bot_path = Path(__file__).resolve().parent.parent / "orion_bot.py"
    source = bot_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(bot_path))
    wanted_names = {
        "RE_MD_HEADING",
        "RE_BOX_TABLE_LINE",
        "_wrap_unboxed_ascii_tables",
        "_MarkdownSplitState",
        "_detach_dangling_heading",
        "_append_overflow_word",
        "_split_words_oversized_line",
        "_check_code_fence_boundary",
        "smart_split_discord_message",
        "LATEX_SUBSCRIPTS",
        "LATEX_SUPERSCRIPTS",
        "LATEX_SYMBOL_REPLACEMENTS",
        "_clean_latex_math_chunk",
        "_replace_inline_latex_match",
        "format_latex_to_discord",
        "_clean_horizontal_dividers",
    }
    selected_nodes = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.ClassDef) and node.name in wanted_names:
            selected_nodes.append(node)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id in wanted_names:
                    selected_nodes.append(node)
                    break
    mod = ast.Module(body=selected_nodes, type_ignores=[])
    ns = {"re": re, "dataclass": dataclass, "field": field, "List": List}
    exec(compile(mod, str(bot_path), "exec"), ns)  # noqa: S102 # nosec
    return ns


_NS = _load_orion_bot_helpers()
smart_split_discord_message = _NS["smart_split_discord_message"]
_wrap_unboxed_ascii_tables = _NS["_wrap_unboxed_ascii_tables"]
format_latex_to_discord = _NS["format_latex_to_discord"]
_clean_horizontal_dividers = _NS["_clean_horizontal_dividers"]


class TestSmartSplitV2(unittest.TestCase):
    def test_dangling_heading_protection(self):
        p1 = "A" * 150
        heading = "### 2. Hallazgos Importantes"
        p2 = "B" * 100
        text = f"{p1}\n{heading}\n{p2}"
        chunks = smart_split_discord_message(text, max_chunk_size=180)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertNotIn(heading, chunks[0].strip().split("\n")[-1])
        self.assertTrue(chunks[1].startswith(heading))

    def test_dangling_bold_numbered_heading_and_divider(self):
        p1 = "A" * 140
        divider = "---"
        bold_heading = "**Nivel Medio (Etiqueta Negra): Invitaciones Web**"
        p2 = "B" * 100
        text = f"{p1}\n{divider}\n{bold_heading}\n{p2}"
        chunks = smart_split_discord_message(text, max_chunk_size=195)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertFalse(chunks[0].strip().endswith(bold_heading))
        self.assertFalse(chunks[0].strip().endswith(divider))
        self.assertIn(bold_heading, chunks[1])

    def test_table_header_reinjection(self):
        header = "| Nivel | Precio | Detalle |\n|---|---|---|"
        rows = [f"| Nivel {i} | ${i * 1000} | Descripción {i} |" for i in range(10)]
        table_text = header + "\n" + "\n".join(rows)
        chunks = smart_split_discord_message(table_text, max_chunk_size=160)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertIn("| Nivel | Precio | Detalle |", chunks[1])
        self.assertIn("|---|---|---|", chunks[1])

    def test_ascii_box_table_auto_wrapped_in_code_fence(self):
        box = (
            "┌──────────────┬──────────────┐\n"
            "│ BÁSICO       │ PREMIUM      │\n"
            "├──────────────┼──────────────┤\n"
            "│ $12.000 CLP  │ $140.000 CLP │\n"
            "└──────────────┴──────────────┘"
        )
        wrapped = _wrap_unboxed_ascii_tables(f"Intro:\n{box}\nOutro.")
        self.assertIn("```text\n┌──────────────┬──────────────┐", wrapped)
        self.assertIn("└──────────────┴──────────────┘\n```", wrapped)

    def test_currency_preserved_in_latex_formatter(self):
        line1 = "• Rango de precios: Chile: $12.000 a $28.000 CLP (promedio $18.000 CLP)."
        line2 = "El costo total en EE.UU. supera los $35.000 USD y la papelería promedia entre $550 y $1.200 USD."
        line3 = "En Chile una boda cuesta entre $9.000.000 y $16.000.000 CLP."
        self.assertEqual(format_latex_to_discord(line1), line1)
        self.assertEqual(format_latex_to_discord(line2), line2)
        self.assertEqual(format_latex_to_discord(line3), line3)

    def test_clean_horizontal_dividers_glued_to_text(self):
        glued = "--- Precios y Categorías\nTexto\n  --- Nivel Medio: Invitaciones"
        cleaned = _clean_horizontal_dividers(glued)
        self.assertIn("### Precios y Categorías", cleaned)
        self.assertIn("### Nivel Medio: Invitaciones", cleaned)

    def test_latex_math_balance(self):
        math_block = "$$\n\\int_{0}^{\\infty} e^{-x^2} dx = \\frac{\\sqrt{\\pi}}{2}\n$$"
        prefix = "Texto previo que ocupa espacio. " * 5
        full_text = f"{prefix}\n{math_block}\nTexto posterior."
        chunks = smart_split_discord_message(full_text, max_chunk_size=180)
        for idx, c in enumerate(chunks):
            count = c.count("$$")
            self.assertEqual(count % 2, 0, f"Chunk {idx} tiene delimitadores $$ desbalanceados ({count}):\n{c}")

    def test_code_fence_balance(self):
        code = "```python\ndef test():\n    print('hello world')\n```"
        prefix = "Texto explicativo largo. " * 8
        full_text = f"{prefix}\n{code}\nFin."
        chunks = smart_split_discord_message(full_text, max_chunk_size=200)
        for idx, c in enumerate(chunks):
            count = c.count("```")
            self.assertEqual(count % 2, 0, f"Chunk {idx} tiene fences de codigo desbalanceados ({count}):\n{c}")

    def test_spoiler_balance(self):
        spoiler = "||este es un secreto clasificado||"
        prefix = "Párrafo introductorio. " * 8
        full_text = f"{prefix}\n{spoiler}\nTexto final."
        chunks = smart_split_discord_message(full_text, max_chunk_size=190)
        for idx, c in enumerate(chunks):
            count = c.count("||")
            self.assertEqual(count % 2, 0, f"Chunk {idx} tiene spoilers desbalanceados ({count}):\n{c}")

    def test_empty_and_short(self):
        self.assertEqual(smart_split_discord_message(""), [])
        self.assertEqual(smart_split_discord_message("Hola"), ["Hola"])


if __name__ == "__main__":
    unittest.main()
