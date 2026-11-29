#!/bin/bash
# Script de inicio y reconexión rápida para AGY-Termux en PRoot

# Exportar variables de entorno si existe .env
if [ -f /opt/orionxn/.env ]; then
    set -a
    source /opt/orionxn/.env 2>/dev/null
    set +a
elif [ -f "$HOME/orionXn/.env" ]; then
    set -a
    source "$HOME/orionXn/.env" 2>/dev/null
    set +a
fi

if tmux has-session -t orion-mesh 2>/dev/null; then
    echo "⚡ [Orion Mesh] Sesión 'orion-mesh' ya activa. Reanudando consola..."
    tmux attach -t orion-mesh
else
    echo "🛰️ [Orion Mesh] Levantando nodo AGY-Termux en sesión tmux..."
    tmux new-session -d -s orion-mesh "python3 /opt/orionxn/scripts/agy_mesh_node.py --node AGY-Termux --listen"
    echo "✅ Conectado como daemon en segundo plano."
    echo "👉 Para abrir la consola en vivo ejecuta: tmux a -t orion-mesh"
    echo "👉 Para salir de la consola sin detener el nodo: presiona Ctrl+b y luego d"
fi
