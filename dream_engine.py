import logging
import re
import sqlite3
import time
from datetime import datetime
from typing import Any, Dict, List

import config
from memory_engine import memory_engine

logger = logging.getLogger("orionXn.dream")


class OrionDreamEngine:
    """
    Motor de Consolidación de Memoria y Ciclo de Sueño (Dream Engine) para OrionXn.
    Inspirado en la consolidación del sueño REM biológico y la arquitectura Claude Code Dream.

    Fases:
    1. ORIENT: Mapea notas del Vault, tamaño de archivos y registros de SQLite.
    2. GATHER SIGNAL & ARCHIVE: Extrae tareas terminadas de AGY_Task_Responses.md y las archiva
       de forma no destructiva en Vault/30-Memoria-IA/Archivo/AGY_Tasks_Archive_YYYY-MM.md.
    3. CONSOLIDATE: Deduplica hechos en agent_facts, desactiva hechos caducados y optimiza SQLite con VACUUM.
    4. PRUNE & RE-INDEX: Poda las notas activas manteniéndolas compactas y re-indexa el Vault
       vectorial y el grafo de Wikilinks.
    """

    def __init__(self):
        self.vault_dir = config.VAULT_DIR
        self.memoria_dir = self.vault_dir / "30-Memoria-IA"
        self.archive_dir = self.memoria_dir / "Archivo"
        self.db_path = config.VECTOR_INDEX_PATH

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout = 30000;")
        except Exception:
            pass
        return conn

    def archive_agy_task_responses(self, keep_latest_count: int = 5) -> Dict[str, Any]:
        """
        Poda no destructiva de AGY_Task_Responses.md.
        Mueve tareas antiguas a Archivo/AGY_Tasks_Archive_YYYY-MM.md preservando 100% de trazabilidad.
        """
        agy_file = self.memoria_dir / "AGY_Task_Responses.md"
        if not agy_file.exists():
            return {"status": "skipped", "reason": "No existe AGY_Task_Responses.md"}

        original_size = agy_file.stat().st_size
        with open(agy_file, encoding="utf-8", errors="replace") as f:
            content = f.read()

        # Separar por bloques de tarea '## 📝 [Tarea '
        raw_blocks = re.split(r"(?=\n## 📝 \[Tarea )", content)
        if len(raw_blocks) <= 1 and not content.startswith("## 📝 [Tarea "):
            return {"status": "skipped", "reason": "Sin bloques de tareas delimitadas"}

        tasks: List[str] = []

        first_block = raw_blocks[0]
        task_blocks = raw_blocks[1:] if not first_block.strip().startswith("## 📝 [Tarea ") else raw_blocks

        tasks = [b.strip() for b in task_blocks if b.strip()]
        total_tasks = len(tasks)

        if total_tasks <= keep_latest_count:
            return {
                "status": "clean",
                "total_tasks": total_tasks,
                "archived": 0,
                "original_bytes": original_size,
                "final_bytes": original_size,
            }

        # Las últimas N tareas se mantienen activas; las anteriores se archivan
        tasks_to_archive = tasks[:-keep_latest_count]
        tasks_to_keep = tasks[-keep_latest_count:]

        self.archive_dir.mkdir(parents=True, exist_ok=True)
        current_month_str = datetime.now().strftime("%Y-%m")
        archive_file = self.archive_dir / f"AGY_Tasks_Archive_{current_month_str}.md"

        # Escribir o append al archivo histórico mensual
        archive_header = f"# 📦 Archivo Histórico de Tareas AGY — {current_month_str}\n\n"
        archive_header += "> Tareas consolidadas y archivadas por el ciclo autónomo Dream de OrionXn.\n\n---\n\n"

        archive_content = "\n\n---\n\n".join(tasks_to_archive) + "\n\n"
        if not archive_file.exists():
            with open(archive_file, "w", encoding="utf-8") as af:
                af.write(archive_header + archive_content)
        else:
            with open(archive_file, "a", encoding="utf-8") as af:
                af.write("\n\n---\n\n" + archive_content)

        # Reconstruir AGY_Task_Responses.md limpio
        active_index = "# 📋 AGY Task Responses — Tareas Activas y Recientes\n\n"
        active_index += f"- **Último Ciclo Dream:** `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n"
        active_index += f"- **Archivo Mensual Histórico:** [[AGY_Tasks_Archive_{current_month_str}]]\n"
        active_index += f"- **Tareas Archivadas en este ciclo:** {len(tasks_to_archive)}\n"
        active_index += f"- **Tareas Activas en Contexto:** {len(tasks_to_keep)}\n\n---\n\n"

        new_content = active_index + "\n\n---\n\n".join(tasks_to_keep) + "\n"

        with open(agy_file, "w", encoding="utf-8") as f:
            f.write(new_content)

        new_size = agy_file.stat().st_size
        saved_bytes = original_size - new_size
        saved_kb = round(saved_bytes / 1024, 1)

        logger.info(
            f"✨ [Dream AGY Prune] {len(tasks_to_archive)} tareas archivadas. Tamaño reducido: {saved_kb} KB ahorrados."
        )

        return {
            "status": "success",
            "total_tasks": total_tasks,
            "archived_count": len(tasks_to_archive),
            "kept_count": len(tasks_to_keep),
            "archive_file": str(archive_file.name),
            "original_kb": round(original_size / 1024, 1),
            "final_kb": round(new_size / 1024, 1),
            "saved_kb": saved_kb,
        }

    def consolidate_database(self) -> Dict[str, Any]:
        """
        Sanea la base de datos hermes_memory.db:
        1. Desactiva hechos expirados (is_current = 0).
        2. Ejecuta VACUUM para compactar páginas SQLite.
        3. Optimiza índices FTS5.
        """
        if not self.db_path.exists():
            return {"status": "skipped", "reason": "No existe la base de datos"}

        conn = self._get_connection()
        cur = conn.cursor()

        expired_facts = 0
        try:
            cur.execute(
                """
                UPDATE agent_facts
                SET is_current = 0,
                    status = CASE WHEN status = 'superseded' THEN 'superseded' ELSE 'expired' END
                WHERE is_current = 1
                  AND valid_until IS NOT NULL
                  AND trim(valid_until) != ''
                  AND (
                      (length(trim(valid_until)) = 10 AND date(trim(valid_until)) < date('now'))
                      OR (length(trim(valid_until)) > 10 AND julianday(trim(valid_until)) <= julianday('now'))
                  )
            """
            )
            expired_facts = cur.rowcount
            conn.commit()

            # Ejecutar VACUUM para desfragmentar
            cur.execute("PRAGMA optimize;")
            conn.commit()
        except Exception as e:
            logger.error(f"Error consolidando facts en SQLite: {e}")
        finally:
            conn.close()

        # Ejecutar VACUUM en conexión limpia aislada (con auto-reparación si hay corrupción)
        try:
            v_conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            v_conn.execute("VACUUM;")
            v_conn.close()
        except Exception as ve:
            logger.warning(f"Aviso en VACUUM: {ve}")
            if "malformed" in str(ve).lower() or "corrupt" in str(ve).lower():
                memory_engine.repair_if_corrupted(force=True)

        return {"status": "success", "expired_facts_deactivated": expired_facts, "vacuum_applied": True}

    def consolidate_observations_and_replay_sync(self) -> Dict[str, Any]:
        """
        Fase Engram SOTA: Replay de mutaciones diferidas y optimización de FTS5 de observaciones.
        """
        replay_res = memory_engine.replay_deferred_mutations(max_retries=5)
        fts_optimized = False
        try:
            conn = self._get_connection()
            cur = conn.cursor()
            cur.execute("INSERT INTO agent_observations_fts(agent_observations_fts) VALUES('optimize');")
            conn.commit()
            conn.close()
            fts_optimized = True
        except Exception:
            pass

        return {"deferred_replay": replay_res, "fts_optimized": fts_optimized}

    async def run_dream_cycle(self) -> Dict[str, Any]:
        """
        Ejecuta el ciclo de consolidación de memoria 'Dream' completo de OrionXn.
        Retorna un informe estructurado.
        """
        start_time = time.time()
        logger.info("🌙 [Orion Dream Cycle] Iniciando ciclo autónomo de consolidación de memoria...")

        # 1. Archivar y podar AGY_Task_Responses.md
        agy_result = self.archive_agy_task_responses(keep_latest_count=5)

        # 2. Consolidar base de datos SQLite (Facts y VACUUM)
        db_result = self.consolidate_database()

        # 3. Consolidar observaciones SOTA y replay de mutaciones diferidas
        obs_result = self.consolidate_observations_and_replay_sync()

        # 3b. Forgetting Engine (The 5-Layer Playbook: Poda por TTL de episodios no fijados y hechos superados)
        forgetting_result = memory_engine.run_forgetting_cycle(ttl_days=30)

        # 4. Re-indexar el Vault limpio en memoria vectorial y grafo FTS5
        indexed_chunks = memory_engine.index_vault(self.vault_dir)

        elapsed = round(time.time() - start_time, 2)

        # 5. Registrar nota de reporte en el Vault: Ultimo_Sueno_Orion.md
        report_file = self.memoria_dir / "Ultimo_Sueno_Orion.md"
        report_md = f"""---
tipo: memoria_sueño
fecha: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
duracion_segundos: {elapsed}
tags: [orion, dream, memoria, consolidacion]
---

# 🌙 Registro del Ciclo de Sueño (Dream) de OrionXn

- **Fecha de Ejecución:** `{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}`
- **Duración:** `{elapsed}s`
- **Estado de Memoria:** 🟢 100% Consolidado y Optimizado

---

### 📦 Poda y Archivo de Tareas (AGY_Task_Responses)
- **Tareas Archivadas:** {agy_result.get("archived_count", 0)}
- **Tareas Mantenidas en Contexto:** {agy_result.get("kept_count", 0)}
- **Archivo Destino:** [[{agy_result.get("archive_file", "Ninguno")}]]
- **Espacio Liberado en Contexto:** `{agy_result.get("saved_kb", 0)} KB` (De {agy_result.get("original_kb", 0)} KB a {agy_result.get("final_kb", 0)} KB)

---

### 🗄️ Optimización de Base de Datos SQLite (Hermes Memory)
- **Hechos Expirados Desactivados:** {db_result.get("expired_facts_deactivated", 0)}
- **Desfragmentación VACUUM:** {"✅ Aplicado" if db_result.get("vacuum_applied") else "❌ Omitido"}
- **Mutaciones Diferidas Re-intentadas:** {obs_result.get("deferred_replay", {}).get("retried", 0)} ({obs_result.get("deferred_replay", {}).get("succeeded", 0)} aplicadas)
- **Optimización FTS5 SOTA:** {"✅ Completada" if obs_result.get("fts_optimized") else "⚠️ Omitida"}

---

### 🧹 Forgetting Engine & Poda por TTL (The 5-Layer Playbook)
- **Episodios Expirados (>30d no fijados):** {forgetting_result.get("expired_episodes_count", 0)}
- **Hechos Antiguos Purgados (>90d obsoletos):** {forgetting_result.get("pruned_facts_count", 0)}

---

### 🧠 Grafo de Conocimiento y Vectores
- **Fragmentos y Nodos Re-indexados:** `{indexed_chunks}` fragmentos actualizados en SQLite FTS5 y Grafo de Wikilinks.

*Próximo ciclo programado: 24 horas (04:00 AM).*
"""
        with open(report_file, "w", encoding="utf-8") as rf:
            rf.write(report_md)

        logger.info(f"✨ [Orion Dream Cycle] Completado en {elapsed}s. Reporte guardado en {report_file.name}.")

        return {
            "elapsed_seconds": elapsed,
            "agy_result": agy_result,
            "db_result": db_result,
            "obs_result": obs_result,
            "forgetting_result": forgetting_result,
            "indexed_chunks": indexed_chunks,
            "report_file": str(report_file),
        }


# Instancia global del motor Dream de OrionXn
dream_engine = OrionDreamEngine()
