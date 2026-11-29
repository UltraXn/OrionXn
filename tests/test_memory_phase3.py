"""
🧪 Test Suite: Memoria SOTA Fase 3 — Procedural Playbooks, Reflection Failure Buffer & FactStore Temporal
"""

import asyncio
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import (
    tool_execute_playbook,
    tool_lookup_playbook,
    tool_query_facts,
    tool_query_failure_prevention,
    tool_record_failure_lesson,
    tool_save_fact_temporal,
    tool_save_playbook,
)


async def main():
    print("\n🛠️ [1/3] Probando Memoria de Procedimientos (Playbooks / Recetas Operativas)...")
    pb_res = tool_save_playbook(
        name="reiniciar_stack_orion_oci",
        trigger_pattern="cuando orionxn_bot o un contenedor docker se quede colgado o no responda",
        steps_json=[
            {"paso": 1, "accion": "Verificar contenedores activos con docker ps"},
            {"paso": 2, "accion": "Reiniciar orionxn_bot con docker restart orionxn_bot"},
            {"paso": 3, "accion": "Validar logs con docker logs --tail 20 orionxn_bot"},
        ],
        code_snippet="docker restart orionxn_bot && sleep 3 && docker ps | grep orionxn",
        category="devops",
        permission_level=0,
    )
    print(f"  • Guardado Playbook: {pb_res}")
    assert "guardado con éxito" in pb_res

    # Extraer ID del playbook
    import re

    pb_id_match = re.search(r"`(pb_[^`]+)`", pb_res)
    pb_id = pb_id_match.group(1) if pb_id_match else "pb_reiniciar_stack_orion_oci"

    lookup_res = tool_lookup_playbook("docker colgado oci", permission_level=0)
    print(f"  • Búsqueda Playbook:\n{lookup_res}")
    assert "reiniciar_stack_orion_oci" in lookup_res

    exec_res = tool_execute_playbook(pb_id, success=True, permission_level=0)
    print(f"  • Ejecución Playbook: {exec_res}")
    assert "ejecutado" in exec_res
    print("  ✅ Memoria de Procedimientos (Playbooks) PASÓ con éxito.")

    print("\n🛑 [2/3] Probando Buffer de Reflexión y Errores Previos (Reflection Memory)...")
    ref_res = tool_record_failure_lesson(
        context_intent="Agregar columna de fecha a tabla existente en SQLite",
        failed_action="ALTER TABLE memorias ADD COLUMN last_accessed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
        error_signature="sqlite3.OperationalError: Cannot add a column with non-constant default",
        root_cause="SQLite rechaza DEFAULT CURRENT_TIMESTAMP en ALTER TABLE ADD COLUMN porque requiere valores constantes",
        corrective_fix="Usar TEXT DEFAULT '' o DEFAULT NULL al hacer migraciones de columnas temporales",
        category="sqlite",
        permission_level=0,
    )
    print(f"  • Registro de Lección de Fallo: {ref_res}")
    assert "registrada en el Reflection Buffer" in ref_res

    prev_check = tool_query_failure_prevention("ALTER TABLE memorias ADD COLUMN timestamp", permission_level=0)
    print(f"  • Verificación Preventiva de Errores:\n{prev_check}")
    assert "ADVERTENCIA DE FALLOS PREVIOS" in prev_check
    assert "Cannot add a column" in prev_check
    print("  ✅ Buffer de Reflexión y Auto-Corrección PASÓ con éxito.")

    print("\n⏳ [3/3] Probando Grafo de Conocimiento Temporal (FactStore con Validez)...")
    # 1. Registrar hecho inicial
    f1 = tool_save_fact_temporal("Nacho", "enfoque_actual", "Deadman-Switch", replace_outdated=True, permission_level=0)
    print(f"  • Hecho 1: {f1}")

    # 2. Registrar hecho que actualiza el estado (supera al anterior)
    f2 = tool_save_fact_temporal(
        "Nacho", "enfoque_actual", "OrionXn SOTA Phase 3", replace_outdated=True, permission_level=0
    )
    print(f"  • Hecho 2: {f2}")

    # 3. Consultar hechos actuales
    current_facts = tool_query_facts("Nacho", only_current=True, permission_level=0)
    print(f"  • Hechos Actuales:\n{current_facts}")
    assert "OrionXn SOTA Phase 3" in current_facts
    assert "Deadman-Switch" not in current_facts

    # 4. Consultar historial completo
    all_facts = tool_query_facts("Nacho", only_current=False, permission_level=0)
    print(f"  • Historial Completo (Línea de Tiempo):\n{all_facts}")
    assert "HISTÓRICO / SUPERADO" in all_facts
    assert "Deadman-Switch" in all_facts
    assert "OrionXn SOTA Phase 3" in all_facts
    print("  ✅ Grafo Temporal y Resolución de Contradicciones PASÓ con éxito.")

    print("\n🎉 ¡TODAS LAS PRUEBAS DE LA FASE 3 (PROCEDURAL + REFLECTION + TEMPORAL) PASARON EXITOSAMENTE!")


if __name__ == "__main__":
    asyncio.run(main())
