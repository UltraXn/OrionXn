#!/usr/bin/env python3
"""
Audit script to inventory and inspect all functions and tools in tools.py and core modules.
"""

import ast
import contextlib
import sys
from pathlib import Path

# Force UTF-8 output
if sys.platform.startswith("win"):
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

tools_path = Path("tools.py").resolve()

with open(tools_path, encoding="utf-8", errors="replace") as f:
    tree = ast.parse(f.read(), filename="tools.py")

functions = []
classes = []

for node in tree.body:
    if isinstance(node, ast.FunctionDef):
        functions.append(
            {
                "name": node.name,
                "line": node.lineno,
                "args": [arg.arg for arg in node.args.args],
                "doc": ast.get_docstring(node) or "",
            }
        )
    elif isinstance(node, ast.AsyncFunctionDef):
        functions.append(
            {
                "name": node.name,
                "line": node.lineno,
                "args": [arg.arg for arg in node.args.args],
                "is_async": True,
                "doc": ast.get_docstring(node) or "",
            }
        )
    elif isinstance(node, ast.ClassDef):
        classes.append(
            {
                "name": node.name,
                "line": node.lineno,
                "methods": [m.name for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))],
            }
        )

print(f"TOTAL_TOP_LEVEL_FUNCTIONS: {len(functions)}")
print(f"TOTAL_CLASSES: {len(classes)}")

# Print all functions categorized
tool_prefix_funcs = [f for f in functions if f["name"].startswith("tool_")]
guardrail_funcs = [
    f
    for f in functions
    if "safe" in f["name"] or "check" in f["name"] or "guard" in f["name"] or "validate" in f["name"]
]
other_funcs = [f for f in functions if f not in tool_prefix_funcs and f not in guardrail_funcs]

print(f"\n--- TOOL FUNCTIONS (prefix tool_) [{len(tool_prefix_funcs)}]: ---")
for f in tool_prefix_funcs:
    async_marker = " [async]" if f.get("is_async") else ""
    first_doc = f["doc"].split("\n")[0] if f["doc"] else "No docstring"
    print(f"  • {f['name']}{async_marker} (L{f['line']}): {first_doc[:80]}")

print(f"\n--- GUARDRAILS & SECURITY FUNCTIONS [{len(guardrail_funcs)}]: ---")
for f in guardrail_funcs:
    async_marker = " [async]" if f.get("is_async") else ""
    print(f"  • {f['name']}{async_marker} (L{f['line']})")

print(f"\n--- CORE HELPER FUNCTIONS [{len(other_funcs)}]: ---")
for f in other_funcs[:30]:
    async_marker = " [async]" if f.get("is_async") else ""
    print(f"  • {f['name']}{async_marker} (L{f['line']})")
if len(other_funcs) > 30:
    print(f"  ... y {len(other_funcs) - 30} funciones auxiliares más.")

# Now check runtime registry in tools.py
try:
    import tools

    print("\n--- RUNTIME EXPORTED TOOLS ---")
    if hasattr(tools, "TOOLS_DEFINITIONS"):
        print(f"TOOLS_DEFINITIONS count: {len(tools.TOOLS_DEFINITIONS)}")
        for t in tools.TOOLS_DEFINITIONS:
            name = t.get("name") or t.get("function", {}).get("name")
            desc = t.get("description") or t.get("function", {}).get("description")
            print(f"  - Registry tool: {name}: {desc[:70] if desc else ''}")
    elif hasattr(tools, "TOOL_REGISTRY"):
        print(f"TOOL_REGISTRY count: {len(tools.TOOL_REGISTRY)}")
except Exception as e:
    print(f"Runtime import of tools.py error: {e}")
