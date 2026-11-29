"""Tests para reviewer.ai.rules (§4.4 de docs/judgment_day_ai_design.md).

Prueba carga de .judgment.yaml, expansión de llaves y globs (**), perfil por defecto
según stack detectado y extracción de secciones relevantes de AGENTS.md / CLAUDE.md.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from reviewer.ai.rules import (
    JudgmentRules,
    detect_stack,
    expand_braces,
    glob_match,
    load_judgment_rules,
)


def test_expand_braces_simple():
    """Expande llaves simples tipo {a,b,c}."""
    assert expand_braces("{a,b,c}") == ["a", "b", "c"]
    assert expand_braces("file_{1,2}.py") == ["file_1.py", "file_2.py"]
    assert expand_braces("no_braces.py") == ["no_braces.py"]


def test_expand_braces_cartesian():
    """Caso de borde: múltiples grupos de llaves expanden producto cartesiano."""
    result = expand_braces("{cogs,tools}/{a,b}.py")
    assert result == ["cogs/a.py", "cogs/b.py", "tools/a.py", "tools/b.py"]


def test_expand_braces_nested_or_empty():
    """Caso de borde: llaves vacías o desbalanceadas no rompen."""
    assert expand_braces("single_{}.py") == ["single_{}.py"]
    assert expand_braces("unbalanced_{a,b.py") == ["unbalanced_{a,b.py"]


def test_glob_match_basic_and_double_star():
    """Soporta coincidencia exacta, * y ** recursivo."""
    assert glob_match("navigator/sirius_tools.py", "navigator/sirius_tools.py")
    assert not glob_match("navigator/sirius_tools.py", "cogs/voice.py")

    assert glob_match("**/*.py", "tools.py")
    assert glob_match("**/*.py", "cogs/voice.py")
    assert glob_match("**/*.py", "deep/nested/pkg/module.py")
    assert not glob_match("**/*.py", "docs/readme.md")

    assert glob_match("data/**", "data/sub/test.db")
    assert not glob_match("data/**", "cogs/data.py")


def test_glob_match_with_braces_edge_case():
    """Caso de borde: glob con llaves como el usado en .judgment.yaml."""
    pattern = "{tools.py,orion_bot.py,inference.py,sync_oci.py,cogs/api.py}"
    assert glob_match(pattern, "tools.py")
    assert glob_match(pattern, "cogs/api.py")
    assert not glob_match(pattern, "cogs/voice.py")
    assert not glob_match(pattern, "navigator/sirius_tools.py")


def test_glob_match_windows_backslashes():
    """Normaliza separadores de ruta en Windows."""
    assert glob_match("cogs/voice.py", "cogs\\voice.py")
    assert glob_match("**/*.py", "cogs\\voice.py")


def test_detect_stack(tmp_path: Path):
    """Detecta el stack según manifiestos presentes."""
    py_dir = tmp_path / "py_repo"
    py_dir.mkdir()
    (py_dir / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    assert detect_stack(py_dir) == "python"

    ts_dir = tmp_path / "ts_repo"
    ts_dir.mkdir()
    (ts_dir / "package.json").write_text('{"name":"demo"}\n', encoding="utf-8")
    assert detect_stack(ts_dir) == "typescript"

    generic_dir = tmp_path / "empty_repo"
    generic_dir.mkdir()
    assert detect_stack(generic_dir) == "generic"


def test_load_judgment_rules_from_yaml(tmp_path: Path):
    """Carga configuración real de .judgment.yaml con path_instructions e ignore."""
    yaml_content = (
        "language: es\n"
        "path_instructions:\n"
        "  - path: 'navigator/sirius_tools.py'\n"
        "    instructions: 'No cambiar firmas de Rigel.'\n"
        "  - path: '{tools.py,orion_bot.py}'\n"
        "    instructions: 'Archivo CRLF.'\n"
        "  - path: '**/*.py'\n"
        "    instructions: 'SQLite con timeout >= 30.0.'\n"
        "ignore:\n"
        "  - 'mutants/**'\n"
        "  - 'scratch/**'\n"
        "  - 'Vault/**'\n"
    )
    (tmp_path / ".judgment.yaml").write_text(yaml_content, encoding="utf-8")

    rules = load_judgment_rules(tmp_path)
    assert rules.language == "es"

    # Ignorados
    assert rules.is_ignored("mutants/m1.py")
    assert rules.is_ignored("Vault/Logs/Orion.md")
    assert not rules.is_ignored("cogs/voice.py")

    # Instrucciones por ruta
    instr_sirius = rules.get_instructions_for_path("navigator/sirius_tools.py")
    assert "No cambiar firmas de Rigel." in instr_sirius
    assert "SQLite con timeout >= 30.0." in instr_sirius

    instr_tools = rules.get_instructions_for_path("tools.py")
    assert "Archivo CRLF." in instr_tools
    assert "SQLite con timeout >= 30.0." in instr_tools
    assert "No cambiar firmas de Rigel." not in instr_tools


def test_default_rules_when_yaml_missing(tmp_path: Path):
    """Si no existe .judgment.yaml, usa perfil por defecto según stack detectado."""
    (tmp_path / "pyproject.toml").write_text("[project]\nname='orion'\n", encoding="utf-8")

    rules = load_judgment_rules(tmp_path)
    assert rules.language == "es"
    assert rules.is_ignored("mutants/m1.py")
    assert rules.is_ignored(".venv/lib/foo.py")

    instr = rules.get_instructions_for_path("cogs/voice.py")
    assert len(instr) > 0
    assert any("python" in i.lower() or "sqlite" in i.lower() for i in instr)


def test_extract_guidelines_from_agents_and_claude_md(tmp_path: Path):
    """Extrae secciones relevantes de AGENTS.md y CLAUDE.md para una ruta dada."""
    agents_content = (
        "# Protocolo Global\n\n"
        "## 🔀 SmartMerger\n"
        "Regla Zero Blind Overwrites. Uso con python sync_oci.py merge.\n\n"
        "## 🛡️ Inmutabilidad de orion-bridge\n"
        "Prohibido alterar plugins/orion-bridge sin orden de Nero.\n"
    )
    claude_content = (
        "# CLAUDE.md\n\n"
        "## sirius\n"
        "No cambies nombres, firmas ni docstrings en navigator/sirius_tools.py.\n\n"
        "## Convenciones\n"
        "Archivos raíz tools.py, orion_bot.py usan CRLF; el resto de navigator/ usa LF.\n"
    )

    (tmp_path / "AGENTS.md").write_text(agents_content, encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_text(claude_content, encoding="utf-8")

    rules = JudgmentRules(language="es")

    # navigator/sirius_tools.py debe recibir sección de sirius y menciones de navigator
    guidelines_sirius = rules.get_guidelines_for_path("navigator/sirius_tools.py", repo_root=tmp_path)
    joined_sirius = "\n".join(guidelines_sirius)
    assert "sirius_tools.py" in joined_sirius or "sirius" in joined_sirius
    assert "orion-bridge" not in joined_sirius

    # orion_bridge debe recibir la sección de inmutabilidad
    guidelines_bridge = rules.get_guidelines_for_path("plugins/orion-bridge/index.ts", repo_root=tmp_path)
    joined_bridge = "\n".join(guidelines_bridge)
    assert "orion-bridge" in joined_bridge
    assert "sirius_tools" not in joined_bridge


def test_malformed_yaml_syntax_emits_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """Archivo .judgment.yaml con sintaxis YAML corrupta emite warning en orionXn.reviewer y usa perfil por defecto."""
    (tmp_path / ".judgment.yaml").write_text("foo: [bar: 123", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="orionXn.reviewer"):
        rules = load_judgment_rules(tmp_path)

    assert isinstance(rules, JudgmentRules)
    assert rules.language == "es"
    warning_records = [
        r
        for r in caplog.records
        # levelno y no levelname: streamlink (vía twitch/) renombra los niveles a minúsculas al importarse
        if r.name == "orionXn.reviewer" and r.levelno == logging.WARNING
    ]
    assert len(warning_records) >= 1
    assert any("No se pudo parsear" in r.message for r in warning_records)


@pytest.mark.parametrize("non_dict_content", ["- item1\n- item2\n", "string_plano\n", "12345\n"])
def test_malformed_yaml_non_dict_emits_warning(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    non_dict_content: str,
):
    """Archivo .judgment.yaml cuyo contenido parseado no es un diccionario emite warning y usa perfil por defecto."""
    (tmp_path / ".judgment.yaml").write_text(non_dict_content, encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="orionXn.reviewer"):
        rules = load_judgment_rules(tmp_path)

    assert isinstance(rules, JudgmentRules)
    assert rules.language == "es"
    warning_records = [
        r
        for r in caplog.records
        # levelno y no levelname: streamlink (vía twitch/) renombra los niveles a minúsculas al importarse
        if r.name == "orionXn.reviewer" and r.levelno == logging.WARNING
    ]
    assert len(warning_records) >= 1
    assert any("No se pudo parsear" in r.message for r in warning_records)
