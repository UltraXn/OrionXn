import sqlite3
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from memory_engine import memory_engine
from tools import HERMES_DB_PATH


def check_orchestration():
    print("=" * 60)
    print("🛰️ [AUDITORÍA DE ORQUESTACIÓN ORIONXN • ESTADO EN VIVO]")
    print(f"📁 Hermes DB: {HERMES_DB_PATH} | Vector DB: {memory_engine.db_path}")
    print("=" * 60)

    if not HERMES_DB_PATH.exists():
        print(f"❌ No se encontró {HERMES_DB_PATH}")
        return

    conn = sqlite3.connect(str(HERMES_DB_PATH), timeout=30.0)
    cur = conn.cursor()

    # 1. Respuestas de Tareas Registradas
    print("\n📋 1. Respuestas recibidas de nodos federados (agy_task_replies):")
    try:
        cur.execute(
            "SELECT task_id, node_id, output, completed_at FROM agy_task_replies ORDER BY completed_at DESC LIMIT 6"
        )
        replies = cur.fetchall()
        if replies:
            for tid, node, out, comp_at in replies:
                out_snippet = out[:120].replace("\n", " ")
                print(f"  • [{comp_at}] 🟢 Nodo: {node} | Task: `{tid}`\n    └─ Resumen: {out_snippet}...")
        else:
            print("  ℹ️ No hay respuestas en agy_task_replies.")
    except Exception as e:
        print(f"  ❌ Error consultando replies: {e}")

    # 2. Playbooks Procedurales Registrados
    print("\n🛠️ 2. Playbooks Procedurales Activos (agent_playbooks):")
    try:
        cur.execute(
            "SELECT playbook_id, name, category, success_count, created_at FROM agent_playbooks ORDER BY created_at DESC LIMIT 5"
        )
        pbs = cur.fetchall()
        for pid, name, cat, succ, cat_time in pbs:
            print(f"  • [{cat_time}] 📖 `{name}` [{cat}] (ID: `{pid}` | Éxitos: {succ})")
    except Exception as e:
        print(f"  ❌ Error consultando playbooks: {e}")

    # 3. Buffer de Reflexión de Errores (agent_reflections)
    print("\n🛑 3. Lecciones en Buffer de Reflexión (agent_reflections):")
    try:
        cur.execute(
            "SELECT reflection_id, category, error_signature, corrective_fix, created_at FROM agent_reflections ORDER BY created_at DESC LIMIT 5"
        )
        refs = cur.fetchall()
        for rid, cat, err, fix, rtime in refs:
            print(f"  • [{rtime}] ⚠️ `{rid}` [{cat}]:\n    └─ Error: {err[:60]}...\n    └─ Solución: {fix[:80]}...")
    except Exception as e:
        print(f"  ❌ Error consultando reflections: {e}")

    # 4. FactStore con Validez Temporal (en Vector/Memory Engine DB)
    print(f"\n⏳ 4. Hechos y Validez Temporal (agent_facts en {memory_engine.db_path.name}):")
    try:
        conn_facts = sqlite3.connect(str(memory_engine.db_path), timeout=30.0)
        cur_f = conn_facts.cursor()
        cur_f.execute(
            "SELECT subject, predicate, object_val, is_current, valid_from, valid_until FROM agent_facts ORDER BY id DESC LIMIT 6"
        )
        facts = cur_f.fetchall()
        for subj, pred, obj, curr, v_from, v_until in facts:
            st = "🟢 VIGENTE" if curr else "⚪ SUPERADO"
            print(f"  • {st} | `{subj}` **{pred}** `{obj}` (Desde: {v_from}{f' Hasta: {v_until}' if v_until else ''})")
        conn_facts.close()
    except Exception as e:
        print(f"  ❌ Error consultando facts: {e}")

    conn.close()
    print("\n" + "=" * 60)


if __name__ == "__main__":
    check_orchestration()
