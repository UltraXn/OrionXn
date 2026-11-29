#!/usr/bin/env bash
# ==============================================================================
# OrionXn Mutation Testing Runner (mutmut)
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$SCRIPT_DIR"

export UV_PROJECT_ENVIRONMENT="${UV_PROJECT_ENVIRONMENT:-/tmp/orion_wsl_venv}"

if [[ $# -eq 0 ]]; then
    echo "⚡ [MUTATION] Ejecutando análisis de mutación incremental con mutmut..."
    uv run mutmut run --max-children 4
elif [[ "$1" == "--results" ]]; then
    uv run mutmut results
elif [[ "$1" == "--show" ]]; then
    uv run mutmut show "$2"
else
    uv run mutmut "$@"
fi
