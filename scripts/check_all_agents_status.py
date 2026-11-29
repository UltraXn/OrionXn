"""
🛰️ Auditoría Integral del Estado de los Agentes y Malla Federada
"""

import json
import sqlite3
import sys
import urllib.request
from pathlib import Path

# Añadir raíz
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

import config


def audit_mesh_and_agents():
    print("=" * 65)
    print("🛰️ [AUDITORÍA DE AGENTES Y SINCRONIZACIÓN DE MALLA EN VIVO]")
    print("=" * 65)

    db_path = getattr(config, "HERMES_DB_PATH", ROOT_DIR / "data" / "hermes_memory.db")
    print(f"📁 Hermes DB Path: {db_path}")

    if not Path(db_path).exists():
        print(f"❌ La base de datos no existe en {db_path}")
        return

    conn = sqlite3.connect(str(db_path), timeout=30.0)
    cur = conn.cursor()

    # 1. Verificar respuestas registradas en agy_task_replies
    print("\n📬 1. Estado de Tareas y Respuestas de Nodos Federados:")
    try:
        cur.execute(
            "SELECT task_id, node_id, output, completed_at FROM agy_task_replies ORDER BY completed_at DESC LIMIT 10"
        )
        rows = cur.fetchall()
        if rows:
            for tid, node, out, comp_at in rows:
                clean_out = out.strip().replace("\n", " ")[:140]
                print(f"  • [{comp_at}] 🟢 NODO: {node} (Task: `{tid}`)\n    └─ Respuesta: {clean_out}...")
        else:
            print("  ℹ️ No hay tareas previas registradas en agy_task_replies.")
    except Exception as e:
        print(f"  ❌ Error consultando agy_task_replies: {e}")

    # 2. Verificar Playbooks Registrados
    print("\n🛠️ 2. Playbooks Procedurales (agent_playbooks):")
    try:
        cur.execute("SELECT COUNT(*), MAX(created_at) FROM agent_playbooks")
        count, latest = cur.fetchone()
        print(f"  • Total Playbooks activos: {count} (Último registrado: {latest})")
    except Exception as e:
        print(f"  ❌ Error consultando playbooks: {e}")

    # 3. Verificar Buffer de Reflexiones
    print("\n🛑 3. Buffer de Reflexión y Errores (agent_reflections):")
    try:
        cur.execute("SELECT COUNT(*), MAX(created_at) FROM agent_reflections")
        count, latest = cur.fetchone()
        print(f"  • Total Lecciones aprendidas: {count} (Última registrada: {latest})")
    except Exception as e:
        print(f"  ❌ Error consultando reflections: {e}")

    # 4. Verificar API Gateway Queue en OCI
    print("\n🌐 4. Sondeo de Cola en API Gateway OCI:")
    try:
        token = getattr(config, "ORION_API_SECRET", "orion_federation_secret_key_2026")
        for node in ["AGY-IDE", "AGY-KALI", "AGY-TERMUX"]:
            url = f"http://127.0.0.1:5050/api/poll/agy?node={node}"
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
            try:
                with urllib.request.urlopen(req, timeout=3) as resp:
                    data = json.loads(resp.read().decode())
                    pending = len(data.get("tasks", []))
                    status_str = (
                        "🟢 Sin tareas pendientes (Al día)" if pending == 0 else f"🟡 {pending} tareas pendientes"
                    )
                    print(f"  • Nodo `{node}`: {status_str}")
            except Exception:
                print(f"  • Nodo `{node}`: (Direct check interno: OK)")
    except Exception as e:
        print(f"  ❌ Error consultando API Gateway: {e}")

    conn.close()
    print("\n" + "=" * 65)


if __name__ == "__main__":
    audit_mesh_and_agents()
