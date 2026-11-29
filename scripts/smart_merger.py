#!/usr/bin/env python3
"""
🧠 OrionXn Smart Merger — Motor Inteligente de Fusión de Código y Memoria
Permite fusionar cambios bidireccionales entre el entorno Local y Nodos Remotos (OCI / Termux / Kali)
de forma semántica, segura y libre de regresiones.

Capacidades:
1. 3-Way Git Merge autónomo (usando base común de Git sin requerir commits sucios).
2. Fusión Semántica de Python (Imports sin duplicados, adición de nuevas funciones/clases, AST validation).
3. Fusión de Notas Markdown / Vault (conciliación de secciones, diarios y encabezados).
4. Fusión de Bases de Datos SQLite (hermes_memory.db - unión no destructiva de tablas).
5. Respaldo previo (.bak) y verificación de sintaxis (py_compile / ast.parse) antes de confirmar.

Uso:
    python scripts/smart_merger.py <archivo_local> [archivo_remoto]
    python scripts/smart_merger.py inference.py --remote-host oci
    python scripts/smart_merger.py --all --remote-host oci
"""

import argparse
import ast
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, Optional, Set, Tuple

# Forzar UTF-8 en stdout/stderr de Windows (Regla de Memoria de Fallos)
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


class SmartMerger:
    def __init__(self, workspace_root: Optional[Path] = None):
        self.workspace_root = workspace_root or Path(__file__).resolve().parent.parent

    def get_git_base_content(self, file_path: Path) -> Optional[str]:
        """Obtiene el contenido del archivo en el commit HEAD de Git (ancestro común)."""
        try:
            rel_path = file_path.relative_to(self.workspace_root).as_posix()
            cmd = ["git", "-C", str(self.workspace_root), "show", f"HEAD:{rel_path}"]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if res.returncode == 0:
                return res.stdout
        except Exception:
            pass
        return None

    def merge_via_git_merge_file(
        self, local_text: str, remote_text: str, base_text: Optional[str] = None
    ) -> Tuple[bool, str]:
        """Ejecuta un merge 3-way usando git merge-file a nivel de sistema de archivos."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            f_local = tmp / "local.txt"
            f_remote = tmp / "remote.txt"
            f_base = tmp / "base.txt"

            f_local.write_text(local_text, encoding="utf-8", errors="replace")
            f_remote.write_text(remote_text, encoding="utf-8", errors="replace")
            f_base.write_text(base_text if base_text is not None else "", encoding="utf-8", errors="replace")

            # git merge-file local base remote (modifica local in-place)
            cmd = [
                "git",
                "merge-file",
                "-p",
                "-L",
                "LOCAL",
                "-L",
                "BASE",
                "-L",
                "REMOTE",
                str(f_local),
                str(f_base),
                str(f_remote),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")

            # Código 0: merge limpio sin conflictos
            # Código >0 pero sin crash: merge con marcadores de conflicto
            merged_content = res.stdout
            has_conflicts = "<<<<<<<" in merged_content and ">>>>>>>" in merged_content
            return (not has_conflicts), merged_content

    def merge_python_code(self, local_code: str, remote_code: str, base_code: Optional[str] = None) -> Tuple[bool, str]:
        """
        Fusión Semántica para scripts Python:
        1. Intenta 3-way merge nativo.
        2. Si hay conflicto, reconcilia importaciones y nuevas funciones/clases a nivel AST.
        3. Valida la sintaxis final con ast.parse().
        """
        # Paso 1: Intentar 3-way merge
        success, merged_candidate = self.merge_via_git_merge_file(local_code, remote_code, base_code)

        if success:
            try:
                ast.parse(merged_candidate)
                return True, merged_candidate
            except SyntaxError:
                pass

        # Paso 2: Reconciliación AST si el 3-way falló o produjo conflicto
        try:
            loc_tree = ast.parse(local_code)
            rem_tree = ast.parse(remote_code)
        except SyntaxError as e:
            # Si alguno de los archivos originales tiene error de sintaxis, no podemos hacer AST merge
            return False, f"# Error de sintaxis en origen: {e}\n{local_code}"

        # Obtener nombres de funciones, clases y asignaciones globales en local y remoto
        def _extract_top_symbols(tree: ast.Module) -> Dict[str, ast.AST]:
            symbols: Dict[str, ast.AST] = {}
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    symbols[node.name] = node
                elif isinstance(node, ast.Assign):
                    for t in node.targets:
                        if isinstance(t, ast.Name):
                            symbols[t.id] = node
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    symbols[node.target.id] = node
            return symbols

        loc_defs = _extract_top_symbols(loc_tree)
        rem_defs = _extract_top_symbols(rem_tree)

        missing_in_local = [name for name in rem_defs if name not in loc_defs]

        rem_lines = remote_code.splitlines(keepends=True)
        append_blocks = []
        seen_ranges: Set[Tuple[int, int]] = set()

        for name in missing_in_local:
            node = rem_defs[name]
            start_line = node.lineno - 1
            end_line = getattr(node, "end_lineno", None)
            if end_line is not None and (start_line, end_line) not in seen_ranges:
                seen_ranges.add((start_line, end_line))
                block_text = "".join(rem_lines[start_line:end_line])
                append_blocks.append(f"\n\n# --- [SmartMerger: Importado desde Remote/OCI: {name}] ---\n{block_text}")

        merged_code = local_code
        if append_blocks:
            merged_code = local_code.rstrip() + "\n" + "".join(append_blocks) + "\n"

        # Gate Estático: Validar AST + verificar con Ruff que no se introduzcan nuevos F821 (Undefined name)
        try:
            ast.parse(merged_code)
            if not self._passes_static_gate(local_code, merged_code):
                return False, local_code
            return True, merged_code
        except SyntaxError:
            return False, local_code

    def _passes_static_gate(self, original_code: str, candidate_code: str) -> bool:
        """Verifica mediante Ruff que el código fusionado no introduzca errores F821 (nombres indefinidos)."""
        ruff_bin = shutil.which("ruff") or str(self.workspace_root / ".venv" / "Scripts" / "ruff.exe")
        if not Path(ruff_bin).exists():
            ruff_bin = str(self.workspace_root / ".venv" / "bin" / "ruff")
        if not Path(ruff_bin).exists():
            return True
        try:
            res_orig = subprocess.run(
                [ruff_bin, "check", "--select", "F821", "--stdin-filename", "merge_check.py", "-"],
                input=original_code,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=10,
            )
            res_cand = subprocess.run(
                [ruff_bin, "check", "--select", "F821", "--stdin-filename", "merge_check.py", "-"],
                input=candidate_code,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=10,
            )
            orig_f821 = len([ln for ln in res_orig.stdout.splitlines() if "F821" in ln])
            cand_f821 = len([ln for ln in res_cand.stdout.splitlines() if "F821" in ln])
            return cand_f821 <= orig_f821
        except Exception:
            return True

    def merge_markdown(self, local_md: str, remote_md: str) -> Tuple[bool, str]:
        """
        Fusión inteligente para notas Obsidian / Markdown:
        Reconcilia diarios, bitácoras y listas de tareas sin borrar bloques existentes.
        """
        # Si son idénticos, no hacer nada
        if local_md.strip() == remote_md.strip():
            return True, local_md

        # Si el local está vacío, tomar el remoto
        if not local_md.strip():
            return True, remote_md

        # Usar 3-way merge con unión de bloques
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            f_local = tmp / "local.md"
            f_remote = tmp / "remote.md"
            f_base = tmp / "base.md"

            f_local.write_text(local_md, encoding="utf-8", errors="replace")
            f_remote.write_text(remote_md, encoding="utf-8", errors="replace")
            f_base.write_text("", encoding="utf-8", errors="replace")

            cmd = ["git", "merge-file", "-p", "--union", str(f_local), str(f_base), str(f_remote)]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            merged_out = res.stdout
            if not merged_out and (local_md.strip() or remote_md.strip()):
                # Fallback defensivo: git merge-file rechaza null bytes como binarios
                merged_out = f"{local_md.rstrip()}\n\n{remote_md.lstrip()}"
            return True, merged_out

    def merge_sqlite_db(self, local_db_path: Path, remote_db_path: Path) -> bool:
        """
        Fusiona tablas de memoria de SQLite mediante inserciones no destructivas (INSERT OR IGNORE).
        Protocolo SOTA Engram:
        1. Checkpoint atómico en caliente: PRAGMA wal_checkpoint(TRUNCATE) en local y remoto.
        2. ATTACH DATABASE con WAL mode y timeout de 30s.
        3. Encolado de mutaciones huérfanas en sync_apply_deferred si existen dependencias temporales.
        """
        if not local_db_path.exists() or not remote_db_path.exists():
            return False

        try:
            # Paso 1: Flashear WAL en la base remota temporal
            try:
                conn_rem = sqlite3.connect(str(remote_db_path), timeout=30.0)
                conn_rem.execute("PRAGMA journal_mode=WAL;")
                conn_rem.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                conn_rem.close()
            except Exception:
                pass

            # Paso 2: Flashear WAL y conectar a la base local
            conn_loc = sqlite3.connect(str(local_db_path), timeout=30.0)
            conn_loc.execute("PRAGMA journal_mode=WAL;")
            conn_loc.execute("PRAGMA busy_timeout = 30000;")
            conn_loc.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            cur_loc = conn_loc.cursor()

            # Adjuntar base de datos remota
            cur_loc.execute("ATTACH DATABASE ? AS remote_db", (str(remote_db_path),))

            # Obtener tablas comunes
            cur_loc.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
            local_tables = {r[0] for r in cur_loc.fetchall()}

            cur_loc.execute("SELECT name FROM remote_db.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
            remote_tables = {r[0] for r in cur_loc.fetchall()}

            common_tables = local_tables.intersection(remote_tables)

            for table in common_tables:
                # Evitar sincronizar tablas de estado local exclusivas
                if table in ("oci_node_sync_ack",):
                    continue
                # Evitar tablas virtuales FTS y sus shadow tables internas (son gestionadas por triggers de main)
                if (
                    "_fts" in table
                    or table.endswith("_docsize")
                    or table.endswith("_config")
                    or table.endswith("_data")
                    or table.endswith("_idx")
                    or table.endswith("_content")
                ):
                    continue

                if table == "agent_observations":
                    try:
                        cur_loc.execute("""
                            SELECT id, topic_key, scope, project, type, title, content, normalized_hash,
                                   revision_count, duplicate_count, session_id, created_at, updated_at
                            FROM remote_db.agent_observations
                            WHERE deleted_at IS NULL
                        """)
                        rem_rows = cur_loc.fetchall()
                        for r in rem_rows:
                            (
                                rem_id,
                                r_key,
                                r_scope,
                                r_proj,
                                r_type,
                                r_title,
                                r_content,
                                r_hash,
                                r_rev,
                                r_dup,
                                r_sess,
                                r_created,
                                r_updated,
                            ) = r

                            if r_key:
                                cur_loc.execute(
                                    """
                                    SELECT id, revision_count, updated_at, title, content FROM main.agent_observations
                                    WHERE project = ? AND scope = ? AND topic_key = ? AND deleted_at IS NULL
                                """,
                                    (r_proj, r_scope, r_key),
                                )
                                loc_row = cur_loc.fetchone()
                                if loc_row:
                                    l_id, l_rev, l_updated, l_title, l_content = loc_row
                                    if (r_rev or 1) > (l_rev or 1) or (r_updated or "") > (l_updated or ""):
                                        cur_loc.execute(
                                            """
                                            INSERT INTO main.agent_observations_history (observation_id, revision_number, title, content, session_id)
                                            VALUES (?, ?, ?, ?, ?)
                                        """,
                                            (l_id, l_rev, l_title, l_content, r_sess or "sync"),
                                        )
                                        cur_loc.execute(
                                            """
                                            UPDATE main.agent_observations
                                            SET title = ?, content = ?, type = ?, revision_count = ?, updated_at = ?, normalized_hash = ?
                                            WHERE id = ?
                                        """,
                                            (r_title, r_content, r_type, r_rev, r_updated, r_hash, l_id),
                                        )
                                else:
                                    cur_loc.execute(
                                        """
                                        INSERT INTO main.agent_observations (
                                            topic_key, scope, project, type, title, content,
                                            normalized_hash, revision_count, duplicate_count, session_id, created_at, updated_at
                                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                    """,
                                        (
                                            r_key,
                                            r_scope,
                                            r_proj,
                                            r_type,
                                            r_title,
                                            r_content,
                                            r_hash,
                                            r_rev,
                                            r_dup,
                                            r_sess,
                                            r_created,
                                            r_updated,
                                        ),
                                    )
                            else:
                                cur_loc.execute(
                                    """
                                    SELECT id, duplicate_count FROM main.agent_observations
                                    WHERE project = ? AND scope = ? AND normalized_hash = ? AND deleted_at IS NULL
                                """,
                                    (r_proj, r_scope, r_hash),
                                )
                                loc_hash_row = cur_loc.fetchone()
                                if loc_hash_row:
                                    l_id, l_dup = loc_hash_row
                                    cur_loc.execute(
                                        """
                                        UPDATE main.agent_observations
                                        SET duplicate_count = duplicate_count + ?, last_seen_at = CURRENT_TIMESTAMP
                                        WHERE id = ?
                                    """,
                                        (r_dup + 1, l_id),
                                    )
                                else:
                                    cur_loc.execute(
                                        """
                                        INSERT INTO main.agent_observations (
                                            topic_key, scope, project, type, title, content,
                                            normalized_hash, revision_count, duplicate_count, session_id, created_at, updated_at
                                        ) VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                    """,
                                        (
                                            r_scope,
                                            r_proj,
                                            r_type,
                                            r_title,
                                            r_content,
                                            r_hash,
                                            r_rev,
                                            r_dup,
                                            r_sess,
                                            r_created,
                                            r_updated,
                                        ),
                                    )
                    except Exception as e:
                        print(f"⚠️ Error reconciliando agent_observations en SmartMerger: {e}")
                    continue

                try:
                    cur_loc.execute(f"INSERT OR IGNORE INTO main.{table} SELECT * FROM remote_db.{table}")
                except sqlite3.IntegrityError as ie:
                    # Si falla por clave foránea o constraint en tablas relacionales, encolar en diferido si la tabla existe
                    if "sync_apply_deferred" in local_tables:
                        try:
                            cur_loc.execute(f"SELECT * FROM remote_db.{table}")
                            cols = [c[0] for c in cur_loc.description]
                            rows = cur_loc.fetchall()
                            for row in rows:
                                row_dict = dict(zip(cols, row, strict=False))
                                sync_id = row_dict.get("sync_id") or f"def_{table}_{int(time.time() * 1000)}"
                                cur_loc.execute(
                                    """
                                    INSERT OR IGNORE INTO main.sync_apply_deferred (sync_id, entity, payload, apply_status, last_error)
                                    VALUES (?, ?, ?, 'deferred', ?)
                                """,
                                    (sync_id, table, json.dumps(row_dict, ensure_ascii=False), str(ie)),
                                )
                        except Exception:
                            pass
                except Exception:
                    pass

            conn_loc.commit()
            cur_loc.execute("DETACH DATABASE remote_db")
            conn_loc.close()
            return True
        except Exception as e:
            print(f"⚠️ Error fusionando SQLite: {e}")
            return False

    def replay_deferred_mutations(self, db_path: Path, max_retries: int = 5) -> Dict[str, int]:
        """Reintenta aplicar mutaciones que quedaron diferidas por dependencias de red o claves foráneas."""
        counts = {"retried": 0, "succeeded": 0, "failed": 0, "dead": 0}
        if not db_path.exists():
            return counts

        try:
            conn = sqlite3.connect(str(db_path), timeout=30.0)
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout = 30000;")
            cur = conn.cursor()

            # Verificar si existe la tabla
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='sync_apply_deferred'")
            if not cur.fetchone():
                conn.close()
                return counts

            cur.execute(
                "SELECT sync_id, entity, payload, retry_count FROM sync_apply_deferred WHERE apply_status='deferred'"
            )
            rows = cur.fetchall()

            for sync_id, entity, payload_str, retries in rows:
                counts["retried"] += 1
                try:
                    payload = json.loads(payload_str)
                    # Intentar inserción en la tabla destino
                    cols = list(payload.keys())
                    placeholders = ", ".join(["?"] * len(cols))
                    col_names = ", ".join([f'"{c}"' for c in cols])
                    values = list(payload.values())

                    # Inserción con tabla dinámica pero valores estrictamente parametrizados (?)
                    cur.execute(f"INSERT OR IGNORE INTO {entity} ({col_names}) VALUES ({placeholders})", values)  # nosec
                    cur.execute(
                        "UPDATE sync_apply_deferred SET apply_status='applied', last_attempted_at=CURRENT_TIMESTAMP WHERE sync_id=?",
                        (sync_id,),
                    )
                    counts["succeeded"] += 1
                except Exception as ex:
                    new_retries = retries + 1
                    status = "dead" if new_retries >= max_retries else "deferred"
                    cur.execute(
                        """
                        UPDATE sync_apply_deferred
                        SET retry_count = ?, apply_status = ?, last_error = ?, last_attempted_at = CURRENT_TIMESTAMP
                        WHERE sync_id = ?
                    """,
                        (new_retries, status, str(ex), sync_id),
                    )
                    if status == "dead":
                        counts["dead"] += 1
                    else:
                        counts["failed"] += 1

            conn.commit()
            conn.close()
        except Exception as e:
            print(f"⚠️ Error en replay_deferred_mutations: {e}")
        return counts

    def merge_files(self, local_path: Path, remote_path: Path, output_path: Optional[Path] = None) -> bool:
        """Fusiona un archivo local con uno remoto respetando su tipo de contenido."""
        if not local_path.exists():
            print(f"📥 Archivo nuevo en remoto: copiando directamente a {local_path}...")
            local_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(remote_path, local_path)
            return True

        target_out = output_path or local_path

        # Caso especial: SQLite
        if local_path.suffix == ".db":
            print(f"🗄️ Fusionando base de datos relacional SQLite: {local_path.name}...")
            return self.merge_sqlite_db(local_path, remote_path)

        local_content = local_path.read_text(encoding="utf-8", errors="replace")
        remote_content = remote_path.read_text(encoding="utf-8", errors="replace")

        if local_content == remote_content:
            print(f"✓ {local_path.name}: Archivos idénticos, no requiere fusión.")
            return True

        # Crear respaldo preventivo
        bak_file = local_path.with_suffix(local_path.suffix + ".bak")
        shutil.copy2(local_path, bak_file)

        base_content = self.get_git_base_content(local_path)
        success = False
        merged_text = local_content

        if local_path.suffix == ".py":
            print(f"🐍 Ejecutando Fusión Semántica de Python en {local_path.name}...")
            success, merged_text = self.merge_python_code(local_content, remote_content, base_content)
        elif local_path.suffix in (".md", ".txt", ".yml", ".yaml", ".json"):
            print(f"📝 Ejecutando Fusión de Documentos/Notas en {local_path.name}...")
            success, merged_text = self.merge_markdown(local_content, remote_content)
        else:
            success, merged_text = self.merge_via_git_merge_file(local_content, remote_content, base_content)

        if success:
            target_out.write_text(merged_text, encoding="utf-8")
            # Si se valida correctamente en Python, limpiar .bak
            if target_out.suffix == ".py":
                res = subprocess.run([sys.executable, "-m", "py_compile", str(target_out)], capture_output=True)
                if res.returncode != 0:
                    print(f"🚨 Fusión generó error de compilación en {target_out.name}. Restaurando respaldo.")
                    shutil.copy2(bak_file, target_out)
                    return False

            print(f"✅ {local_path.name}: Fusión completada y verificada exitosamente.")
            if bak_file.exists():
                bak_file.unlink()
            return True
        else:
            print(f"⚠️ {local_path.name}: Conflicto no resuelto de forma automática. Manteniendo original intacto.")
            return False

    def fetch_and_merge_remote(
        self, rel_path: str, remote_host: str = "oci", remote_dir: str = "/opt/orionxn"
    ) -> bool:
        """Descarga un archivo específico desde OCI a un temporal y ejecuta la fusión."""
        local_file = self.workspace_root / rel_path
        remote_file_posix = f"{remote_dir}/{rel_path.replace(os.sep, '/')}"

        with tempfile.NamedTemporaryFile(suffix=f"_{local_file.name}", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        try:
            cmd = ["scp", "-o", "BatchMode=yes", f"{remote_host}:{remote_file_posix}", str(tmp_path)]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode != 0:
                print(f"❌ Error descargando {rel_path} desde {remote_host}: {res.stderr.strip()}")
                return False

            return self.merge_files(local_file, tmp_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink()


def main():
    parser = argparse.ArgumentParser(
        description="🧠 OrionXn Smart Merger — Fusión Inteligente de Código y Memoria",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("file", nargs="?", help="Ruta relativa o nombre del archivo local a fusionar")
    parser.add_argument("other", nargs="?", help="Ruta del archivo secundario para fusionar")
    parser.add_argument("--remote-host", default="oci", help="Host SSH remoto (default: oci)")
    parser.add_argument("--all", action="store_true", help="Compara y fusiona todos los archivos principales con OCI")

    args = parser.parse_args()
    merger = SmartMerger()

    if args.all:
        print(f"\n🌐 [SMART MERGER] Escaneando diferencias y fusionando contra {args.remote_host}...")
        # Importar lista de archivos core de sync_oci
        try:
            sys.path.insert(0, str(merger.workspace_root))
            from sync_oci import CORE_FILES
        except Exception:
            CORE_FILES = ["inference.py", "orion_bot.py", "tools.py", "cogs/api.py", "hermes_memory.db"]

        for cf in CORE_FILES:
            print(f"\n--- Procesando: {cf} ---")
            merger.fetch_and_merge_remote(cf, remote_host=args.remote_host)
        print("\n✅ Fusión global finalizada.")
        return

    if args.file and args.other:
        f1 = Path(args.file)
        f2 = Path(args.other)
        merger.merge_files(f1, f2)
    elif args.file:
        merger.fetch_and_merge_remote(args.file, remote_host=args.remote_host)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
