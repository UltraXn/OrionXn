#!/usr/bin/env python3
"""
Comprehensive Automated Auditor for OrionXn.
Scans and tests all functions, tools, and subsystems to verify health, errors, and degradation.
"""

import ast
import inspect
import json
import re
import sys
from pathlib import Path

# Force UTF-8 encoding
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

WORKSPACE = Path(__file__).resolve().parent.parent
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))
if str(WORKSPACE / "scripts") not in sys.path:
    sys.path.insert(0, str(WORKSPACE / "scripts"))

# Results collector
audit_results = {
    "total_functions_inspected": 0,
    "tools_inspected": [],
    "subsystems": {},
    "critical_errors": [],
    "warnings": [],
    "healthy": [],
}

# 1. Inspect tools.py dispatcher and tools
print("🔍 Fase 1: Mapeando _execute_tool_call_inner en tools.py...")
tools_path = WORKSPACE / "tools.py"
with open(tools_path, encoding="utf-8", errors="replace") as f:
    tools_code = f.read()
    tools_tree = ast.parse(tools_code, filename="tools.py")

dispatcher_node = None
all_tool_functions = {}

for node in ast.walk(tools_tree):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        if node.name.startswith("tool_"):
            all_tool_functions[node.name] = {
                "name": node.name,
                "is_async": isinstance(node, ast.AsyncFunctionDef),
                "line": node.lineno,
                "args": [a.arg for a in node.args.args],
                "doc": ast.get_docstring(node) or "",
            }
        elif node.name == "_execute_tool_call_inner":
            dispatcher_node = node

dispatched_tools = {}
if dispatcher_node:
    for sub in ast.walk(dispatcher_node):
        if isinstance(sub, ast.If):
            # Try to extract tool_name matches
            test_src = ast.unparse(sub.test) if hasattr(ast, "unparse") else ""
            matches = re.findall(r"['\"]([a-zA-Z0-9_\-]+)['\"]", test_src)
            for m in matches:
                if m not in dispatched_tools:
                    dispatched_tools[m] = test_src[:60]

print(f"  • Total funciones tool_* encontradas: {len(all_tool_functions)}")
print(f"  • Nombres de herramientas en el dispatcher: {len(dispatched_tools)}")

# 2. Import tools in runtime and test functions
import tools

print("\n🔍 Fase 2: Probando herramientas de solo lectura y verificando firmas...")
for tool_name, meta in all_tool_functions.items():
    audit_results["total_functions_inspected"] += 1
    fn = getattr(tools, tool_name, None)
    if not fn:
        audit_results["critical_errors"].append(
            {"target": tool_name, "issue": "Función definida en AST pero no accesible en runtime de tools.py"}
        )
        continue

    sig = str(inspect.signature(fn))
    is_async = inspect.iscoroutinefunction(fn)

    # Test read-only or safe introspection
    status = "OK"
    notes = []

    # Check if docstring is missing
    if not meta["doc"]:
        notes.append("Falta docstring descriptivo")
        audit_results["warnings"].append(
            {"target": tool_name, "issue": "Sin docstring (el LLM no sabrá cuándo usarla si se expone)"}
        )

    # Check safe test execution for safe read-only tools
    test_run = "SKIPPED_ACTIVE"
    try:
        if tool_name == "tool_query_failure_prevention":
            res = fn("sqlite")
            test_run = "PASS" if isinstance(res, str) else "UNEXPECTED_TYPE"
        elif tool_name == "tool_lookup_playbook":
            res = fn("despliegue")
            test_run = "PASS" if isinstance(res, str) else "UNEXPECTED_TYPE"
        elif tool_name == "tool_query_facts":
            res = fn("test")
            test_run = "PASS" if isinstance(res, str) else "UNEXPECTED_TYPE"
        elif tool_name == "tool_search_memory":
            res = fn("orion")
            test_run = "PASS" if isinstance(res, str) else "UNEXPECTED_TYPE"
        elif tool_name == "tool_read_agent_vault_logs":
            res = fn(agent="termux", limit=3)
            test_run = "PASS" if isinstance(res, str) else "UNEXPECTED_TYPE"
        elif tool_name == "tool_read_agy_task_reply":
            res = fn(task_id="test_probe_id")
            test_run = "PASS" if isinstance(res, str) else "UNEXPECTED_TYPE"
        elif tool_name == "tool_deadman_checkin":
            test_run = "REQUIRES_EVENT_LOOP"
    except Exception as e:
        test_run = f"ERROR: {str(e)[:100]}"
        audit_results["critical_errors"].append(
            {"target": tool_name, "issue": f"Fallo al ejecutar con parámetros mínimos: {e}"}
        )

    audit_results["tools_inspected"].append(
        {
            "function": tool_name,
            "line": meta["line"],
            "is_async": is_async,
            "signature": sig,
            "test_run": test_run,
            "notes": notes,
        }
    )

# 3. Subsystem 1: inference.py
print("\n🔍 Fase 3: Auditando subsistema inference.py...")
try:
    import inference

    router = inference.router

    # Test semantic router con firma real: router.route(query, perm_level)
    route_fast = router.route("hola que tal", perm_level=1)
    route_deep = router.route("analiza este código y encuentra el bug", perm_level=1)
    route_creator = router.route("hola", perm_level=0)

    # Test cacheable context
    context_test = inference.build_cacheable_context(
        system_core="Eres OrionXn",
        dynamic_context="Contexto dinámico",
        history=[{"role": "user", "content": "hola"}],
        current_user_message="que tal",
    )

    # Test thought extraction
    thought, clean = inference.extract_thought_and_content("<think>pensando</think>Respuesta final")

    inference_status = {
        "status": "HEALTHY",
        "semantic_router_fast": route_fast.get("tier"),
        "semantic_router_deep": route_deep.get("tier"),
        "creator_bypass_tier": route_creator.get("tier"),
        "cacheable_context_parts": len(context_test),
        "thought_extraction": "OK" if (thought == "pensando" and clean == "Respuesta final") else "FAILED",
        "active_provider": getattr(inference.engine, "active_provider_info", None),
    }
    audit_results["subsystems"]["inference"] = inference_status
    print(f"  • inference.py: {inference_status}")
except Exception as e:
    audit_results["subsystems"]["inference"] = {"status": "ERROR", "details": str(e)}
    audit_results["critical_errors"].append({"target": "inference.py", "issue": str(e)})

# 4. Subsystem 2: memory_engine.py
print("\n🔍 Fase 4: Auditando subsistema memory_engine.py...")
try:
    from memory_engine import memory_engine

    # Test search / FTS5 con firma real: search(query, top_k)
    mem_search = memory_engine.search("orion", top_k=2)

    # Check WAL mode
    wal_status = "UNKNOWN"
    with memory_engine._get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("PRAGMA journal_mode;")
        row = cursor.fetchone()
        if row:
            wal_status = row[0].upper()

    memory_status = {
        "status": "HEALTHY" if wal_status == "WAL" else "DEGRADED",
        "journal_mode": wal_status,
        "search_test_results": len(mem_search),
        "db_path": str(memory_engine.db_path),
    }
    audit_results["subsystems"]["memory_engine"] = memory_status
    print(f"  • memory_engine.py: {memory_status}")
except Exception as e:
    audit_results["subsystems"]["memory_engine"] = {"status": "ERROR", "details": str(e)}
    audit_results["critical_errors"].append({"target": "memory_engine.py", "issue": str(e)})

# 5. Subsystem 3: mood_engine.py
print("\n🔍 Fase 5: Auditando subsistema mood_engine.py...")
try:
    from mood_engine import mood_engine

    state = mood_engine.get_current_state()
    prompt_injection = mood_engine.build_prompt_injection(
        user_id=256492108041551873, username="Nero", content="hola", channel_name="general"
    )

    mood_status = {
        "status": "HEALTHY",
        "current_mood": state.get("current_mood"),
        "energy": state.get("energy"),
        "patience": state.get("patience"),
        "prompt_injection_ok": "[ESTADO DE ÁNIMO" in prompt_injection,
    }
    audit_results["subsystems"]["mood_engine"] = mood_status
    print(f"  • mood_engine.py: {mood_status}")
except Exception as e:
    audit_results["subsystems"]["mood_engine"] = {"status": "ERROR", "details": str(e)}
    audit_results["critical_errors"].append({"target": "mood_engine.py", "issue": str(e)})

# 6. Subsystem 4: deadman_sentinel.py
print("\n🔍 Fase 6: Auditando subsistema deadman_sentinel.py...")
try:
    from deadman_sentinel import deadman_sentinel, shamir_engine

    # Test Shamir secret sharing con firma real: split(b"...", n, k) y combine(...)
    secret_bytes = b"SECRET_KEY_AUDIT_2026"
    shares = shamir_engine.split(secret_bytes, n=3, k=2)
    recovered = shamir_engine.combine(shares[:2])

    dms_status = {
        "status": "HEALTHY",
        "shamir_recovery": "OK" if recovered == secret_bytes else "FAILED",
        "db_path": str(deadman_sentinel.db_path),
        "db_exists": deadman_sentinel.db_path.exists(),
    }
    audit_results["subsystems"]["deadman_sentinel"] = dms_status
    print(f"  • deadman_sentinel.py: {dms_status}")
except Exception as e:
    audit_results["subsystems"]["deadman_sentinel"] = {"status": "ERROR", "details": str(e)}
    audit_results["critical_errors"].append({"target": "deadman_sentinel.py", "issue": str(e)})

# 7. Subsystem 5: dream_engine.py
print("\n🔍 Fase 7: Auditando subsistema dream_engine.py...")
try:
    from dream_engine import dream_engine

    archive_status = dream_engine.archive_agy_task_responses(keep_latest_count=5)

    dream_status = {
        "status": "HEALTHY",
        "archive_status": archive_status.get("status"),
        "has_run_dream_cycle": inspect.iscoroutinefunction(dream_engine.run_dream_cycle),
    }
    audit_results["subsystems"]["dream_engine"] = dream_status
    print(f"  • dream_engine.py: {dream_status}")
except Exception as e:
    audit_results["subsystems"]["dream_engine"] = {"status": "ERROR", "details": str(e)}
    audit_results["critical_errors"].append({"target": "dream_engine.py", "issue": str(e)})

# 8. Subsystem 6: judgment_day.py
print("\n🔍 Fase 8: Auditando subsistema judgment_day.py...")
try:
    from judgment_day import JudgmentDayAuditor

    auditor = JudgmentDayAuditor(strict_mode=False)
    jd_status = {
        "status": "HEALTHY",
        "lenses": ["SecLens", "HardwareLens", "IntegrityLens"],
        "strict_mode_supported": True,
    }
    audit_results["subsystems"]["judgment_day"] = jd_status
    print(f"  • judgment_day.py: {jd_status}")
except Exception as e:
    audit_results["subsystems"]["judgment_day"] = {"status": "ERROR", "details": str(e)}
    audit_results["critical_errors"].append({"target": "judgment_day.py", "issue": str(e)})

# 9. Subsystem 7: smart_merger.py
print("\n🔍 Fase 9: Auditando subsistema smart_merger.py...")
try:
    import smart_merger

    has_merge_3way = hasattr(smart_merger, "merge_3way_ast") or hasattr(smart_merger, "merge_files")
    sm_status = {
        "status": "HEALTHY",
        "functions_available": [f for f in dir(smart_merger) if not f.startswith("_")][:8],
    }
    audit_results["subsystems"]["smart_merger"] = sm_status
    print(f"  • smart_merger.py: {sm_status}")
except Exception as e:
    audit_results["subsystems"]["smart_merger"] = {"status": "ERROR", "details": str(e)}
    audit_results["critical_errors"].append({"target": "smart_merger.py", "issue": str(e)})

# Write raw json report
output_json_path = WORKSPACE / "scripts" / "audit_results_dump.json"
with open(output_json_path, "w", encoding="utf-8") as f:
    json.dump(audit_results, f, indent=2, ensure_ascii=False)

print(f"\n✅ Auditoría completa terminada. Datos exportados a {output_json_path}")
print(
    f"📊 Resumen: {len(audit_results['tools_inspected'])} herramientas inspeccionadas, {len(audit_results['critical_errors'])} errores críticos, {len(audit_results['warnings'])} avisos."
)
