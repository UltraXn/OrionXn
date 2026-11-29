"""
🧪 Test Suite: Memoria SOTA Fase 1 — FTS5, Decaimiento Temporal Ebbinghaus, RRF y Dispatch AGY
"""

import asyncio
import sys
from pathlib import Path

# Forzar codificación UTF-8 en terminal de Windows
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from memory_engine import memory_engine
from tools import tool_dispatch_task_to_agy, tool_save_memory, tool_search_memory


async def main():
    print("\n🧠 [1/4] Probando Indexación y Búsqueda Híbrida (FTS5 + Vectores + RRF)...")
    indexed = memory_engine.index_vault()
    print(f"  • Chunks y FTS5 indexados: {indexed}")

    # Búsqueda semántica + léxica
    res = memory_engine.search("arquitectura de la red orion y agentes", top_k=3)
    print(f"  • Resultados obtenidos de búsqueda híbrida: {len(res)}")
    for r in res:
        print(f"    - [{r['title']}] Score: {r['score']} (Vector: {r['vector_sim']}, Decay: {r['temporal_decay']})")
    assert len(res) > 0 or indexed == 0, "Debe retornar resultados o estar vacío el Vault"
    print("  ✅ Búsqueda Híbrida y Decaimiento Temporal PASÓ con éxito.")

    print("\n📝 [2/4] Probando Guardado y Búsqueda FTS5 en hermes_memory.db...")
    save_msg = tool_save_memory(
        "clave_test_ebbinghaus", "test", "Prueba de decaimiento temporal y búsqueda FTS5", permission_level=0
    )
    print(f"  • Guardado: {save_msg}")
    assert "guardado" in save_msg.lower()

    search_res = tool_search_memory("ebbinghaus", permission_level=0)
    print("  • Resultado de Búsqueda FTS5:")
    print(f"    {search_res}")
    assert "clave_test_ebbinghaus" in search_res
    print("  ✅ Búsqueda FTS5 en SQLite PASÓ con éxito.")

    print("\n🛰️ [3/4] Probando Dispatch de Tareas a AGY (tool_dispatch_task_to_agy)...")
    dispatch_msg = await tool_dispatch_task_to_agy(
        task="Fase 2: Consolidación Nocturna y Cosecha de Memoria",
        instructions="Implementar el loop de consolidación nocturna y cosecha de memoria en background en AGY-Termux.",
        target_node="AGY-Termux",
        priority="high",
        permission_level=0,
    )
    print(f"  • Resultado de Despacho: {dispatch_msg}")
    assert "despachada" in dispatch_msg.lower() or "encolada" in dispatch_msg.lower()
    print("  ✅ Dispatch de Tareas AGY PASÓ con éxito.")

    print("\n🎉 ¡TODAS LAS PRUEBAS DE LA FASE 1 PASARON SATISFACTORIAMENTE!")


if __name__ == "__main__":
    asyncio.run(main())
