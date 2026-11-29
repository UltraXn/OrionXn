"""
📦 Orion Custom Skills Library
Directorio gestionado por el Orion AutoEvolution Engine (Voyager ToolMaker).
Cada subdirectorio contiene:
  - metadata.json: Esquema OpenAPI y palabras clave de intención
  - tool.py: Implementación ejecutable (debe definir execute(**kwargs) -> str)
  - test_tool.py: Suite de pruebas unitarias validadas con pytest
"""

from pathlib import Path

CUSTOM_SKILLS_DIR = Path(__file__).resolve().parent
