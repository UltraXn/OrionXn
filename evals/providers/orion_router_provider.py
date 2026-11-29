"""Promptfoo custom Python provider for OrionXn Tool Routing & Intent Evaluation.

Tests whether Orion's dynamic tool retrieval (orion_tools.tool_router.retrieve_relevant_tools)
correctly selects the expected tools for various user intents offline without SQLite initialization.
"""

import json
import sys
from pathlib import Path

# Ensure repo root is on sys.path
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from orion_tools.tool_router import retrieve_relevant_tools

    _import_err = ""
except ImportError as err:
    retrieve_relevant_tools = None  # type: ignore[assignment]
    _import_err = str(err)


def call_api(prompt, options, context):
    if _import_err:
        return {"error": f"Failed to import orion_tools.tool_router: {_import_err}"}

    vars_dict = context.get("vars", {}) if context else {}
    query = vars_dict.get("query", prompt)
    perm_level = int(vars_dict.get("perm_level", 0))
    top_k = int(vars_dict.get("top_k", 6))

    selected = retrieve_relevant_tools(query=query, perm_level=perm_level, top_k=top_k)
    tool_names = [t.get("function", {}).get("name", "") for t in (selected or [])]

    return {
        "output": json.dumps(tool_names),
        "metadata": {
            "query": query,
            "perm_level": perm_level,
            "tool_names": tool_names,
            "count": len(tool_names),
            "top_tool": tool_names[0] if tool_names else None,
        },
    }
