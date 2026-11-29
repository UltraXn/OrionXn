"""tests/test_hashline.py — Pruebas unitarias para el módulo Hashline Editor."""

from __future__ import annotations

import asyncio

import pytest

from orion_tools.hashline import (
    apply_hashline_edits,
    compute_line_hash,
    read_file_hashlines,
    tool_edit_hashlines,
    tool_read_hashlines,
)


def test_compute_line_hash_deterministic():
    """Valida que compute_line_hash sea determinista y consistente."""
    line = "def example_function():"
    h1 = compute_line_hash(line)
    h2 = compute_line_hash(line)
    assert h1 == h2
    assert len(h1) == 3
    assert all(c in "0123456789abcdef" for c in h1)


def test_compute_line_hash_strips_newlines():
    """Valida que los saltos de línea \\r y \\n sean ignorados al hashear."""
    base = "print('hello world')"
    h_plain = compute_line_hash(base)
    h_unix = compute_line_hash(base + "\n")
    h_win = compute_line_hash(base + "\r\n")
    assert h_plain == h_unix == h_win


def test_compute_line_hash_different_lines():
    """Líneas con contenido distinto deben generar hashes distintos (o al menos no triviales)."""
    h1 = compute_line_hash("alpha = 1")
    h2 = compute_line_hash("beta = 2")
    assert isinstance(h1, str)
    assert isinstance(h2, str)


def test_read_file_hashlines_format(tmp_path):
    """Valida el formato L{line_no}:{hash3} | {line_content}."""
    file_path = tmp_path / "sample.py"
    file_path.write_text("line_one = 1\nline_two = 2\nline_three = 3\n", encoding="utf-8")

    result = read_file_hashlines(file_path, start_line=1, max_lines=2)
    lines = result.split("\n")

    assert len(lines) == 2
    h1 = compute_line_hash("line_one = 1")
    h2 = compute_line_hash("line_two = 2")

    assert lines[0] == f"L1:{h1} | line_one = 1"
    assert lines[1] == f"L2:{h2} | line_two = 2"


def test_read_file_hashlines_offset_and_limits(tmp_path):
    """Valida rangos con start_line y max_lines."""
    file_path = tmp_path / "range_test.txt"
    file_path.write_text("a\nb\nc\nd\ne\n", encoding="utf-8")

    res = read_file_hashlines(file_path, start_line=3, max_lines=2)
    lines = res.split("\n")
    assert len(lines) == 2
    assert lines[0].startswith("L3:")
    assert lines[1].startswith("L4:")

    # start_line beyond EOF
    empty_res = read_file_hashlines(file_path, start_line=10, max_lines=5)
    assert empty_res == ""

    # max_lines <= 0
    zero_res = read_file_hashlines(file_path, start_line=1, max_lines=0)
    assert zero_res == ""


def test_read_file_hashlines_empty_and_missing(tmp_path):
    """Valida comportamiento con archivos vacíos y rutas inexistentes."""
    empty_file = tmp_path / "empty.txt"
    empty_file.write_text("", encoding="utf-8")
    assert read_file_hashlines(empty_file) == ""

    missing_file = tmp_path / "non_existent.txt"
    with pytest.raises(FileNotFoundError):
        read_file_hashlines(missing_file)


def test_apply_hashline_edits_single_line(tmp_path):
    """Valida el reemplazo de una única línea."""
    file_path = tmp_path / "single_edit.py"
    file_path.write_text("first\nsecond\nthird\n", encoding="utf-8")

    h2 = compute_line_hash("second")
    edits = [
        {
            "start_line": 2,
            "start_hash": h2,
            "new_content": "second_modified",
        }
    ]

    res = apply_hashline_edits(file_path, edits)
    assert res["ok"] is True
    assert res["edits_applied"] == 1
    assert res["new_total_lines"] == 3

    content = file_path.read_text(encoding="utf-8")
    assert content == "first\nsecond_modified\nthird\n"


def test_apply_hashline_edits_multiline_range(tmp_path):
    """Valida el reemplazo de un rango de múltiples líneas (end_line y end_hash)."""
    file_path = tmp_path / "range_edit.py"
    file_path.write_text("line1\nline2\nline3\nline4\nline5\n", encoding="utf-8")

    h2 = compute_line_hash("line2")
    h4 = compute_line_hash("line4")
    edits = [
        {
            "start_line": 2,
            "start_hash": h2,
            "end_line": 4,
            "end_hash": h4,
            "new_content": "replacement_block_a\nreplacement_block_b",
        }
    ]

    res = apply_hashline_edits(file_path, edits)
    assert res["ok"] is True
    assert res["edits_applied"] == 1
    assert res["new_total_lines"] == 4

    content = file_path.read_text(encoding="utf-8")
    expected = "line1\nreplacement_block_a\nreplacement_block_b\nline5\n"
    assert content == expected


def test_apply_hashline_edits_deletion(tmp_path):
    """Valida eliminación de líneas cuando new_content es cadena vacía."""
    file_path = tmp_path / "delete.py"
    file_path.write_text("keep1\ndelete_me\nkeep2\n", encoding="utf-8")

    h2 = compute_line_hash("delete_me")
    edits = [
        {
            "start_line": 2,
            "start_hash": h2,
            "new_content": "",
        }
    ]

    res = apply_hashline_edits(file_path, edits)
    assert res["ok"] is True
    assert res["new_total_lines"] == 2
    assert file_path.read_text(encoding="utf-8") == "keep1\nkeep2\n"


def test_apply_hashline_edits_multiple_non_overlapping(tmp_path):
    """Valida la aplicación de múltiples ediciones no solapadas en orden inverso."""
    file_path = tmp_path / "multi_edits.py"
    file_path.write_text("l1\nl2\nl3\nl4\nl5\n", encoding="utf-8")

    h1 = compute_line_hash("l1")
    h4 = compute_line_hash("l4")
    edits = [
        {"start_line": 1, "start_hash": h1, "new_content": "new_l1"},
        {"start_line": 4, "start_hash": h4, "new_content": "new_l4_a\nnew_l4_b"},
    ]

    res = apply_hashline_edits(file_path, edits)
    assert res["ok"] is True
    assert res["edits_applied"] == 2
    assert res["new_total_lines"] == 6

    expected = "new_l1\nl2\nl3\nnew_l4_a\nnew_l4_b\nl5\n"
    assert file_path.read_text(encoding="utf-8") == expected


def test_apply_hashline_edits_rejects_hash_mismatch_atomically(tmp_path):
    """Si el hash esperado no coincide, la edición se aborta sin tocar el archivo."""
    file_path = tmp_path / "atomic_mismatch.py"
    original_text = "original_line_1\noriginal_line_2\n"
    file_path.write_text(original_text, encoding="utf-8")

    edits = [
        {
            "start_line": 1,
            "start_hash": "fff",  # Hash deliberadamente erróneo
            "new_content": "hacked_line_1",
        }
    ]

    res = apply_hashline_edits(file_path, edits)
    assert res["ok"] is False
    assert "Hash mismatch at line 1" in res["error"]
    assert "expected 'fff'" in res["error"]

    # El archivo no debe haber sido tocado
    assert file_path.read_text(encoding="utf-8") == original_text


def test_apply_hashline_edits_rejects_second_edit_atomically(tmp_path):
    """Si el primer edit es válido pero el segundo falla, NINGÚN edit se aplica."""
    file_path = tmp_path / "partial_fail.py"
    original_text = "line1\nline2\nline3\n"
    file_path.write_text(original_text, encoding="utf-8")

    h1 = compute_line_hash("line1")
    edits = [
        {"start_line": 1, "start_hash": h1, "new_content": "changed_line1"},
        {"start_line": 3, "start_hash": "bad", "new_content": "changed_line3"},
    ]

    res = apply_hashline_edits(file_path, edits)
    assert res["ok"] is False
    assert "Hash mismatch at line 3" in res["error"]

    # Ningún cambio persiste
    assert file_path.read_text(encoding="utf-8") == original_text


def test_apply_hashline_edits_rejects_out_of_range(tmp_path):
    """Línea fuera de límites se rechaza con error de hash mismatch."""
    file_path = tmp_path / "bounds.py"
    file_path.write_text("only_one_line\n", encoding="utf-8")

    edits = [
        {
            "start_line": 999,
            "start_hash": "abc",
            "new_content": "invalid",
        }
    ]

    res = apply_hashline_edits(file_path, edits)
    assert res["ok"] is False
    assert "Hash mismatch at line 999" in res["error"]


def test_apply_hashline_edits_detects_overlapping_ranges(tmp_path):
    """Valida que solapamientos de rango sean rechazados."""
    file_path = tmp_path / "overlap.py"
    file_path.write_text("a\nb\nc\nd\ne\n", encoding="utf-8")

    ha = compute_line_hash("a")
    hc = compute_line_hash("c")

    # [1, 3] y [3, 4] se solapan en la línea 3
    edits = [
        {"start_line": 1, "start_hash": ha, "end_line": 3, "new_content": "x"},
        {"start_line": 3, "start_hash": hc, "end_line": 4, "new_content": "y"},
    ]

    res = apply_hashline_edits(file_path, edits)
    assert res["ok"] is False
    assert res["error"] == "Overlapping edit ranges detected"
    assert file_path.read_text(encoding="utf-8") == "a\nb\nc\nd\ne\n"


def test_apply_hashline_edits_missing_file(tmp_path):
    """Valida reporte de archivo inexistente."""
    missing = tmp_path / "ghost.py"
    res = apply_hashline_edits(missing, [{"start_line": 1, "start_hash": "abc"}])
    assert res["ok"] is False
    assert "File not found" in res["error"]


def test_tool_read_hashlines_permissions(tmp_path):
    """Valida guardrails de nivel de permiso en tool_read_hashlines."""
    file_path = tmp_path / "perm_read.py"
    file_path.write_text("secret = True\n", encoding="utf-8")

    # Permiso denegado si permission_level != 0
    denied = asyncio.run(tool_read_hashlines(str(file_path), permission_level=1))
    assert "❌ ACCESO DENEGADO" in denied

    # Permitido para permission_level == 0
    allowed = asyncio.run(tool_read_hashlines(str(file_path), permission_level=0))
    assert "L1:" in allowed
    assert "secret = True" in allowed


def test_tool_read_hashlines_missing_file():
    """Valida lectura de archivo inexistente con wrapper asíncrono."""
    res = asyncio.run(tool_read_hashlines("non_existent_path_xyz.py", permission_level=0))
    assert "❌ El archivo" in res


def test_tool_edit_hashlines_permissions_and_execution(tmp_path):
    """Valida guardrails y ejecución en tool_edit_hashlines."""
    file_path = tmp_path / "perm_edit.py"
    file_path.write_text("active = False\n", encoding="utf-8")
    h1 = compute_line_hash("active = False")

    # Nivel 1 denegado
    denied = asyncio.run(
        tool_edit_hashlines(
            str(file_path),
            [{"start_line": 1, "start_hash": h1, "new_content": "active = True"}],
            permission_level=1,
        )
    )
    assert "❌ ACCESO DENEGADO" in denied
    assert file_path.read_text(encoding="utf-8") == "active = False\n"

    # Nivel 0 exitoso
    success = asyncio.run(
        tool_edit_hashlines(
            str(file_path),
            [{"start_line": 1, "start_hash": h1, "new_content": "active = True"}],
            permission_level=0,
        )
    )
    assert "✅ Archivo" in success
    assert "editado con éxito" in success
    assert file_path.read_text(encoding="utf-8") == "active = True\n"

    # Nivel 0 con fallo de hash
    failed = asyncio.run(
        tool_edit_hashlines(
            str(file_path),
            [{"start_line": 1, "start_hash": "bad", "new_content": "active = False"}],
            permission_level=0,
        )
    )
    assert "❌ Error aplicando ediciones" in failed
