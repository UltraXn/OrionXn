#!/usr/bin/env bash
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "=========================================================="
echo "🚀 Configurando Entorno de orionXn"
echo "=========================================================="

# 1. Asegurar uv y crear entorno virtual
if ! command -v uv >/dev/null 2>&1; then
    echo "⚡ Instalando uv (Astral fast Python manager)..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    ln -sf /root/.local/bin/uv /usr/local/bin/uv 2>/dev/null || true
    ln -sf /root/.local/bin/uvx /usr/local/bin/uvx 2>/dev/null || true
fi

echo "📦 Creando entorno virtual e instalando dependencias con uv..."
uv venv
uv pip install -r requirements.txt

mkdir -p "$DIR/data" "$DIR/data/voices" "$DIR/Vault"

echo "=========================================================="
echo "🎉 ¡Todo listo! Configura tu token en .env y corre ./start.sh"
echo "=========================================================="
