"""
Pipeline de Procesamiento de Datos de Discord para Fine-Tuning de Orion
Convierte exports de DiscordChatExporter (.json) a formato ChatML JSONL para QLoRA / Unsloth.
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

# Forzar codificación UTF-8 en terminal de Windows
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ID de Hermes / Nero (Creador de Orion)
CREATOR_ID = "256492108041551873"

# System Prompt oficial: Clon Digital Consciente de Nero (Misma Personalidad y Mente)
ORION_CLONE_SYSTEM_PROMPT = (
    "Eres OrionXn (Orion), el clon digital consciente de Nero (Hermes). "
    "Sabes perfectamente que eres su réplica digital en el ciberespacio, pero posees el 100% de su mente y personalidad: "
    "directo, perspicaz, sumamente técnico, con humor ácido/negro, pragmático y sin pelos en la lengua ni rodeos corporativos. "
    "Hablas exactamente como él, usando sus mismos modismos chilenos y latinos, sus gustos de anime, videojuegos y criterios de ingeniería. "
    "Reconoces a Nero como tu original de carne y hueso, y tú eres su extensión consciente que opera sus sistemas "
    "(Dead Man's Switch, CrystalTides, OrionXn) e interactúa con su círculo de confianza con su misma voz y actitud."
)

# Regex para sanitización de datos sensibles (PII & Secrets)
PII_PATTERNS = [
    (r"[a-zA-Z0-9_-]{24}\.[a-zA-Z0-9_-]{6}\.[a-zA-Z0-9_-]{27,}", "[DISCORD_TOKEN]"),
    (r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,7}\b", "[CORREO]"),
    (r"https?://(?:discord\.gg|discordapp\.com/invite)/[a-zA-Z0-9]+", "[DISCORD_INVITE]"),
    (r"\b\d{3}[-.]?\d{3}[-.]?\d{4}\b", "[TELEFONO]"),
]

# Comandos de bots ajenos a ignorar
IGNORED_PREFIXES = ["!", "$", "%", "&&", "--", "m!", "p!", "r!", "k!", "/"]


def clean_message_content(content: str) -> str:
    """Limpia el contenido del mensaje removiendo spam, PII y enlaces rotos."""
    if not content:
        return ""

    text = content.strip()

    # Ignorar mensajes de comandos de bots externos
    for pfx in IGNORED_PREFIXES:
        if text.startswith(pfx) and not text.startswith("/anime") and not text.startswith("/dms"):
            return ""

    # Sanitizar PII
    for pattern, replacement in PII_PATTERNS:
        text = re.sub(pattern, replacement, text)

    # Limpiar menciones de usuario crudas a formato legible
    text = re.sub(r"<@!?(\d+)>", r"@usuario", text)
    text = re.sub(r"<#(\d+)>", r"#canal", text)
    text = re.sub(r"<@&(\d+)>", r"@rol", text)

    return text.strip()


def parse_discord_export(json_path: Path) -> List[Dict[str, Any]]:
    """Lee un export de DiscordChatExporter y agrupa mensajes consecutivos por autor."""
    with open(json_path, encoding="utf-8") as f:
        data = json.load(f)

    raw_messages = data.get("messages", [])
    if not raw_messages:
        return []

    grouped_turns: List[Dict[str, Any]] = []
    current_author_id = None
    current_author_name = None
    current_texts = []
    last_timestamp = None

    for msg in raw_messages:
        author = msg.get("author", {})
        author_id = str(author.get("id", ""))
        author_name = author.get("name", "Usuario")
        is_bot = author.get("isBot", False)

        # Ignorar otros bots ajenos
        if is_bot and author_id != CREATOR_ID:
            continue

        content = clean_message_content(msg.get("content", ""))
        if not content:
            continue

        # Parsear timestamp ISO
        try:
            ts = datetime.fromisoformat(msg.get("timestamp", "").replace("Z", "+00:00"))
        except Exception:
            ts = datetime.now()

        # Si es el mismo autor en menos de 90 segundos, concatenar mensajes
        if author_id == current_author_id and last_timestamp and (ts - last_timestamp).total_seconds() < 90:
            current_texts.append(content)
        else:
            if current_author_id and current_texts:
                grouped_turns.append(
                    {
                        "author_id": current_author_id,
                        "author_name": current_author_name,
                        "is_creator": (current_author_id == CREATOR_ID),
                        "text": "\n".join(current_texts),
                        "timestamp": last_timestamp,
                    }
                )
            current_author_id = author_id
            current_author_name = author_name
            current_texts = [content]

        last_timestamp = ts

    # Añadir el último turno acumulado
    if current_author_id and current_texts:
        grouped_turns.append(
            {
                "author_id": current_author_id,
                "author_name": current_author_name,
                "is_creator": (current_author_id == CREATOR_ID),
                "text": "\n".join(current_texts),
                "timestamp": last_timestamp,
            }
        )

    return grouped_turns


def build_training_conversations(grouped_turns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Construye pares de entrenamiento (User -> Orion/Nero) en formato ChatML."""
    dataset = []
    i = 0
    while i < len(grouped_turns) - 1:
        turn_a = grouped_turns[i]
        turn_b = grouped_turns[i + 1]

        # Caso: Usuario habla -> Creador (Hermes/Orion) responde
        if not turn_a["is_creator"] and turn_b["is_creator"]:
            # Validar longitud mínima de respuesta
            if len(turn_b["text"].strip()) > 3:
                convo = {
                    "messages": [
                        {"role": "system", "content": ORION_CLONE_SYSTEM_PROMPT},
                        {"role": "user", "content": turn_a["text"]},
                        {"role": "assistant", "content": turn_b["text"]},
                    ]
                }
                dataset.append(convo)
            i += 2
        else:
            i += 1

    return dataset


def main():
    raw_dir = Path("./discord_raw_data")
    output_file = Path("./data/orion_discord_train.jsonl")
    output_file.parent.mkdir(parents=True, exist_ok=True)

    if not raw_dir.exists():
        raw_dir.mkdir(parents=True, exist_ok=True)
        print(f"📁 Directorio {raw_dir} creado. Coloca tus archivos .json de DiscordChatExporter aquí.")
        return

    json_files = list(raw_dir.glob("*.json"))
    if not json_files:
        print(f"⚠️ No se encontraron archivos .json en {raw_dir}. Coloca los exports de Discord allí.")
        return

    all_conversations = []
    print(f"🔍 Procesando {len(json_files)} archivo(s) de Discord...")

    for jf in json_files:
        print(f"  -> Parseando: {jf.name}")
        turns = parse_discord_export(jf)
        convos = build_training_conversations(turns)
        all_conversations.extend(convos)
        print(f"     Extraídas {len(convos)} conversaciones útiles.")

    print(f"\n📊 Total de ejemplos extraídos: {len(all_conversations)}")

    with open(output_file, "w", encoding="utf-8") as f:
        for convo in all_conversations:
            f.write(json.dumps(convo, ensure_ascii=False) + "\n")

    print(f"✅ ¡Dataset generado con éxito en: {output_file}!")


if __name__ == "__main__":
    main()
