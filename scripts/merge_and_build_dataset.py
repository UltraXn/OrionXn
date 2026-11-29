"""
Script de Fusión de Datasets para Orion
Combina los chats reales curados de Discord con el dataset de Lore, Autoconciencia y Tool-Calling.
"""

import json
import sys
from pathlib import Path

# Compatibilidad UTF-8 para consola de Windows
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def merge_datasets():
    discord_file = Path("./data/orion_discord_train.jsonl")
    lore_file = Path("./data/orion_lore_train.jsonl")
    final_output = Path("./data/orion_final_train.jsonl")

    final_output.parent.mkdir(parents=True, exist_ok=True)
    all_examples = []

    # 1. Cargar Lore y Tool-Calling
    if lore_file.exists():
        with open(lore_file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    all_examples.append(json.loads(line))
        print(f"📖 Cargados {len(all_examples)} ejemplos de Lore, Clon Consciente y Tool-Calling.")
    else:
        print(f"⚠️ No se encontró {lore_file}. Ejecutando generate_orion_lore_dataset.py...")
        import generate_orion_lore_dataset

        generate_orion_lore_dataset.main()
        if lore_file.exists():
            with open(lore_file, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        all_examples.append(json.loads(line))

    # 2. Cargar Chats de Discord si existen
    discord_count = 0
    if discord_file.exists():
        with open(discord_file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    all_examples.append(json.loads(line))
                    discord_count += 1
        print(f"💬 Cargados {discord_count} ejemplos reales de Discord.")
    else:
        print(f"ℹ️ {discord_file} no encontrado aún (se añadirá cuando coloques los .json de DiscordChatExporter).")

    # 3. Guardar Dataset Final
    with open(final_output, "w", encoding="utf-8") as f:
        for ex in all_examples:
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")

    print(f"\n🎉 Dataset final consolidado en: {final_output} (Total: {len(all_examples)} conversaciones)")


if __name__ == "__main__":
    merge_datasets()
