#!/usr/bin/env bash
# 🐉 Script de arranque para AGY-Kali en WSL2
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export AGY_NODE_ID="AGY-Kali"
export ORION_HUB_URL="https://orion.ultraxn.workers.dev"
: "${ORION_SECRET:?Define ORION_SECRET en el entorno; el secreto no se guarda en el repo}"
export ORION_SECRET

echo "🐉 [AGY-Kali] Iniciando Centinela de Malla Federada..."
python3 -u "$SCRIPT_DIR/agy_mesh_node.py" --node AGY-Kali --listen
