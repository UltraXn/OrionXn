#!/usr/bin/env bash
# Orion Unified Lint Wrapper for Linux / Termux / OCI
set -euo pipefail
uv run python scripts/lint.py "$@"
