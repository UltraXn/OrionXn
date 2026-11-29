#!/usr/bin/env bash
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "=========================================================="
echo "🤖 Iniciando OrionXn Bot..."
echo "=========================================================="

if [ -f "$DIR/.venv/bin/python" ]; then
    PYTHON_EXEC="$DIR/.venv/bin/python"
elif command -v uv >/dev/null 2>&1 && [ -f "$DIR/pyproject.toml" ]; then
    PYTHON_EXEC="uv run python"
else
    PYTHON_EXEC="python3"
fi

exec $PYTHON_EXEC "$DIR/orion_bot.py"
