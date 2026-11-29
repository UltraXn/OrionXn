#!/usr/bin/env python3
"""
🧠 Reflexion & QLoRA Harvester — OrionXn AutoEvolution Engine
Mina el histórico de conversaciones (Transcripts en Vault/20-Diario y agent_reflections en hermes_memory.db),
identifica correcciones del Creador (Nero) y fallos en tools, destila lecciones aprendidas en Obsidian
y extrae trayectorias de alta calidad hacia data/dataset_harvested.jsonl para fine-tuning continuo.
"""

import json
import os
import re
import sqlite3
import sys
from typing import Any, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import config

TRANSCRIPTS_DIR = os.path.join(config.VAULT_DIR, "20-Diario", "Transcripts")
LECCIONES_FILE = os.path.join(config.VAULT_DIR, "30-Memoria-IA", "Lecciones_Aprendidas.md")
DATASET_FILE = os.path.join(ROOT_DIR, "data", "dataset_harvested.jsonl")
HERMES_DB = str(config.HERMES_DB_PATH)

CORRECTION_PATTERNS = [
    r"(?i)\b(no|así no|asi no|te equivocaste|hazlo de esta forma|corrige|cambia eso|mal|error|está mal|esta mal)\b",
    r"(?i)\b(no hagas eso|no deberías|no debiste|te dije que|no era eso|te falta|falta)\b",
    r"(?i)\b(incorrecto|falso|equivocado|no funciona|falló|fallo)\b",
]

GOLDEN_PATTERNS = [
    r"(?i)\b(excelente|perfecto|buen trabajo|bien hecho|exacto|correcto|muchas gracias|gracias orion|buenísima|buenisima|buena|gran trabajo|me gusta|impecable)\b"
]


def ensure_lecciones_initialized():
    """Inicializa Lecciones_Aprendidas.md si no existe."""
    os.makedirs(os.path.dirname(LECCIONES_FILE), exist_ok=True)
    if not os.path.isfile(LECCIONES_FILE):
        header = """# 🧠 Lecciones Aprendidas y Reglas Preventivas — OrionXn

Este documento consolida las lecciones extraídas automáticamente por el **Reflexion Harvester**
a partir de correcciones del Creador (Nero), fallos en herramientas y auto-reflexión continua.

---

"""
        with open(LECCIONES_FILE, "w", encoding="utf-8") as f:
            f.write(header)


def parse_transcript_turns(file_path: str) -> List[Dict[str, Any]]:
    """Parsea un archivo markdown de transcripción en una secuencia cronológica de turnos."""
    turns = []
    current_sender = None
    current_text = []
    current_time = ""

    header_pattern = re.compile(r"^### `\[([^\]]+)\]` \*\*([^*]+)\*\*:")

    with open(file_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = header_pattern.match(line.strip())
            if m:
                if current_sender and current_text:
                    turns.append(
                        {"sender": current_sender, "time": current_time, "content": "\n".join(current_text).strip()}
                    )
                current_time = m.group(1).strip()
                current_sender = m.group(2).strip()
                current_text = []
            else:
                if current_sender is not None:
                    current_text.append(line.rstrip())

    if current_sender and current_text:
        turns.append({"sender": current_sender, "time": current_time, "content": "\n".join(current_text).strip()})

    return turns


def harvest_reflections(verbose: bool = True) -> Dict[str, Any]:
    """
    Analiza transcripciones y base de datos para extraer reflexiones y lecciones aprendidas.
    """
    ensure_lecciones_initialized()
    new_lessons = []
    existing_content = ""
    if os.path.isfile(LECCIONES_FILE):
        with open(LECCIONES_FILE, encoding="utf-8") as f:
            existing_content = f.read()

    # 1. Minar transcripciones
    if os.path.isdir(TRANSCRIPTS_DIR):
        for fname in sorted(os.listdir(TRANSCRIPTS_DIR)):
            if not fname.endswith(".md"):
                continue
            fpath = os.path.join(TRANSCRIPTS_DIR, fname)
            turns = parse_transcript_turns(fpath)

            for i in range(len(turns)):
                turn = turns[i]
                sender = turn["sender"].lower()

                # Es un turno del Creador (Nero)
                if any(k in sender for k in ["nero", "creador", "256492108041551873"]):
                    text = turn["content"]
                    is_correction = any(re.search(pat, text) for pat in CORRECTION_PATTERNS)

                    if is_correction and i > 0:
                        prev_bot_turn = turns[i - 1]
                        # Si el bot dijo algo antes
                        if "orion" in prev_bot_turn["sender"].lower():
                            bot_response = prev_bot_turn["content"]
                            lesson_id = f"REF-{turn['time'].replace(':', '').replace('-', '').replace(' ', '_')}"

                            if lesson_id not in existing_content:
                                summary = {
                                    "id": lesson_id,
                                    "time": turn["time"],
                                    "source": fname,
                                    "bot_prior": bot_response[:200] + "..."
                                    if len(bot_response) > 200
                                    else bot_response,
                                    "user_correction": text[:250],
                                    "category": "Interacción / Comportamiento",
                                }
                                new_lessons.append(summary)

                # Detección de errores explícitos del bot
                elif "orion" in sender and "❌ Error en OrionXn:" in turn["content"]:
                    err_match = re.search(r"❌ Error en OrionXn:\s*`([^`]+)`", turn["content"])
                    err_sig = err_match.group(1) if err_match else turn["content"][:100]
                    lesson_id = f"ERR-{turn['time'].replace(':', '').replace('-', '').replace(' ', '_')}"

                    if lesson_id not in existing_content:
                        new_lessons.append(
                            {
                                "id": lesson_id,
                                "time": turn["time"],
                                "source": fname,
                                "bot_prior": "Ejecución interna",
                                "user_correction": f"Excepción capturada: `{err_sig}`",
                                "category": "Fallo de Sistema / Tool",
                            }
                        )

    # 2. Minar SQLite agent_reflections si hay registradas
    try:
        conn = sqlite3.connect(HERMES_DB, timeout=30.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        cur = conn.cursor()
        cur.execute(
            "SELECT reflection_id, category, context_intent, failed_action, error_signature, root_cause, corrective_fix, created_at FROM agent_reflections"
        )
        for row in cur.fetchall():
            ref_id = f"DB-{row[0]}"
            if ref_id not in existing_content:
                new_lessons.append(
                    {
                        "id": ref_id,
                        "time": str(row[7]),
                        "source": "hermes_memory.db:agent_reflections",
                        "bot_prior": f"Acción fallida: {row[3]} ({row[4]})",
                        "user_correction": f"Causa raíz: {row[5]} | Corrección: {row[6]}",
                        "category": row[1] or "Agente Autónomo",
                    }
                )
        conn.close()
    except Exception as e:
        if verbose:
            print(f"⚠️ Nota: No se pudo consultar agent_reflections de SQLite: {e}")

    # 3. Guardar nuevas lecciones en Lecciones_Aprendidas.md
    if new_lessons:
        with open(LECCIONES_FILE, "a", encoding="utf-8") as f:
            for l in new_lessons:
                f.write(f"### `[{l['id']}]` — {l['category']} ({l['time']})\n")
                f.write(f"- **Origen:** `{l['source']}`\n")
                f.write(f"- **Contexto Previo:** {l['bot_prior']}\n")
                f.write(f"- **Corrección / Lección:** {l['user_correction']}\n")
                f.write(
                    "- **Regla Preventiva:** Validar precondiciones y preservar determinismo según feedback del Creador.\n\n"
                )

    if verbose:
        print(f"🧠 [Reflexion Harvester] {len(new_lessons)} lecciones aprendidas cosechadas y archivadas en Obsidian.")

    return {"harvested_count": len(new_lessons), "lessons": new_lessons, "target_file": LECCIONES_FILE}


def _extract_dataset_line_hash(line: str) -> Optional[str]:
    try:
        obj = json.loads(line)
        msgs = obj.get("messages", [])
        if len(msgs) >= 2:
            return f"{msgs[-2].get('content', '')[:50]}_{msgs[-1].get('content', '')[:50]}"
    except Exception:
        pass
    return None


def harvest_qlora_dataset(max_samples: int = 500, verbose: bool = True) -> Dict[str, Any]:
    """
    Cosecha trayectorias de alta calidad (turnos afirmados o exitosos)
    y las exporta a data/dataset_harvested.jsonl para fine-tuning continuo.
    """
    os.makedirs(os.path.dirname(DATASET_FILE), exist_ok=True)
    existing_hashes = set()

    if os.path.isfile(DATASET_FILE):
        with open(DATASET_FILE, encoding="utf-8") as f:
            for line in f:
                h = _extract_dataset_line_hash(line)
                if h:
                    existing_hashes.add(h)

    harvested = []

    if os.path.isdir(TRANSCRIPTS_DIR):
        for fname in sorted(os.listdir(TRANSCRIPTS_DIR)):
            if not fname.endswith(".md"):
                continue
            turns = parse_transcript_turns(os.path.join(TRANSCRIPTS_DIR, fname))

            for i in range(1, len(turns)):
                user_turn = turns[i - 1]
                bot_turn = turns[i]

                # Validar par User -> Bot
                is_user = any(k in user_turn["sender"].lower() for k in ["nero", "creador", "user"])
                is_bot = "orion" in bot_turn["sender"].lower()

                if is_user and is_bot:
                    u_text = user_turn["content"].strip()
                    b_text = bot_turn["content"].strip()

                    # Descartar respuestas con error o muy cortas
                    if "❌ Error en OrionXn:" in b_text or len(b_text) < 15 or len(u_text) < 5:
                        continue

                    # Verificar si la siguiente respuesta del usuario fue positiva o si la respuesta es de alta calidad
                    is_golden = False
                    if i + 1 < len(turns):
                        next_turn = turns[i + 1]
                        if any(re.search(pat, next_turn["content"]) for pat in GOLDEN_PATTERNS):
                            is_golden = True

                    # O si tiene estructura de alta calidad (Markdown, listas, código o tools útiles)
                    if not is_golden and (len(b_text) > 100 and ("•" in b_text or "```" in b_text or "✅" in b_text)):
                        is_golden = True

                    pair_hash = f"{u_text[:50]}_{b_text[:50]}"
                    if is_golden and pair_hash not in existing_hashes:
                        sample = {
                            "messages": [
                                {
                                    "role": "system",
                                    "content": "Eres OrionXn, una IA autónoma de ciberseguridad, administración de sistemas y compañero personal de Nero.",
                                },
                                {"role": "user", "content": u_text},
                                {"role": "assistant", "content": b_text},
                            ],
                            "metadata": {
                                "source": fname,
                                "timestamp": bot_turn["time"],
                                "quality_score": 1.0 if is_golden else 0.85,
                            },
                        }
                        harvested.append(sample)
                        existing_hashes.add(pair_hash)
                        if len(harvested) >= max_samples:
                            break

    # Escribir dataset en JSONL
    os.makedirs(os.path.dirname(DATASET_FILE), exist_ok=True)
    if not os.path.exists(DATASET_FILE):
        with open(DATASET_FILE, "a", encoding="utf-8"):
            pass
    if harvested:
        with open(DATASET_FILE, "a", encoding="utf-8") as df:
            for s in harvested:
                df.write(json.dumps(s, ensure_ascii=False) + "\n")

    if verbose:
        print(
            f"📦 [QLoRA Harvester] {len(harvested)} ejemplos dorados exportados a '{os.path.relpath(DATASET_FILE, ROOT_DIR)}'."
        )

    return {"samples_count": len(harvested), "dataset_file": DATASET_FILE}


def main():
    import argparse

    parser = argparse.ArgumentParser(description="🧠 OrionXn Reflexion & QLoRA Harvester")
    parser.add_argument("--reflexions", action="store_true", help="Cosechar solo reflexiones y lecciones aprendidas")
    parser.add_argument("--qlora", action="store_true", help="Cosechar solo dataset QLoRA")
    args = parser.parse_args()

    run_all = not args.reflexions and not args.qlora

    if run_all or args.reflexions:
        print("🔍 Ejecutando Reflexion Harvester...")
        r = harvest_reflections(verbose=True)
        print(f"   -> Lecciones cosechadas: {r['harvested_count']}")

    if run_all or args.qlora:
        print("🔍 Ejecutando Continuous QLoRA Harvester...")
        q = harvest_qlora_dataset(verbose=True)
        print(f"   -> Ejemplos añadidos al dataset: {q['samples_count']}")


if __name__ == "__main__":
    main()
