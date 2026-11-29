#!/usr/bin/env python3
"""
Unit tests for ffmpeg_suite custom skill.
"""

import sys
from pathlib import Path

# Agregar directorio del tool al path
sys.path.insert(0, str(Path(__file__).resolve().parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
import tool


def test_invalid_action():
    res = tool.execute("invalid_action_xyz", "sample.mp4")
    assert "❌ Acción 'invalid_action_xyz' no válida" in res


def test_empty_input():
    res = tool.execute("probe", "")
    assert "❌ Error: El parámetro 'input_path' es obligatorio" in res


def test_resolve_scripts_dir():
    scripts_dir = tool._resolve_scripts_dir()
    assert scripts_dir is not None
    assert (scripts_dir / "probe.py").is_file()


def test_nonexistent_file_probe():
    res = tool.execute("probe", "nonexistent_file_12345.mp4")
    assert "❌ Fallo al ejecutar ffmpeg_suite" in res or "No such file" in res or "error" in res


if __name__ == "__main__":
    test_invalid_action()
    test_empty_input()
    test_resolve_scripts_dir()
    test_nonexistent_file_probe()
    print("✅ Todos los tests de ffmpeg_suite pasaron con éxito.")
