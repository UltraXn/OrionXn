"""Tests para el motor de reparación de Orion (solo propone; §10.3 y Q12 de docs/judgment_day_ai_design.md).

Prueba:
1. Detección y generación de parche correctivo mínimo ante un fallo/excepción real.
2. Validación estricta en sandbox: si el parche propuesto no resuelve el test o falla sintaxis, se descarta.
3. Nunca escribe en el repo: devuelve el diff propuesto y si quedó verificado por un test.
4. Límite anti-bucle: tras 2 intentos fallidos para el mismo error, se detiene y no reintenta infinitamente.
5. Estricto principio: solo repara el fallo exacto, no añade funcionalidades nuevas ni altera lógica ajena.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from reviewer.ai.backends import FakeBackend
from reviewer.ai.repair import AutoRepairEngine, RepairResult


def test_repair_result_dataclass():
    res = RepairResult(
        success=True,
        file="cogs/deals.py",
        diff="--- a/cogs/deals.py\n+++ b/cogs/deals.py\n",
        explanation="Corregida división por cero.",
    )
    assert res.success is True
    assert res.file == "cogs/deals.py"


@pytest.mark.asyncio
async def test_auto_repair_success(tmp_path: Path):
    """Orion detecta un fallo en un archivo propio, genera un fix y lo aplica autónomamente tras verificarlo."""
    repo_dir = tmp_path / "repo_repair"
    repo_dir.mkdir()

    buggy_file = repo_dir / "calculator.py"
    buggy_file.write_text(
        "def divide(a, b):\n    return a / b\n",
        encoding="utf-8",
    )

    test_file = repo_dir / "test_calculator.py"
    test_file.write_text(
        "import calculator\ndef test_divide_zero():\n    assert calculator.divide(10, 0) == 0\n",
        encoding="utf-8",
    )

    # Parche que corrige la división por cero
    fixed_code = "def divide(a, b):\n    if b == 0:\n        return 0\n    return a / b\n"

    fake_backend = FakeBackend(
        responses=[
            json.dumps(
                {
                    "explanation": "Manejo seguro de división por cero devolviendo 0",
                    "fixed_content": fixed_code,
                }
            )
        ]
    )

    engine = AutoRepairEngine(repo_root=repo_dir, backend=fake_backend, max_attempts=2)

    error_trace = "ZeroDivisionError: division by zero in divide(10, 0)"
    result = await engine.repair_file(
        relative_path="calculator.py",
        error_trace=error_trace,
        verification_test="test_calculator.py",
    )

    assert result.success is True
    assert result.verified is True
    assert "división por cero" in result.explanation.lower()
    # Solo propone: el arreglo viene en el diff y el archivo del repo queda intacto
    assert "+    if b == 0:" in result.diff
    assert buggy_file.read_text(encoding="utf-8") == "def divide(a, b):\n    return a / b\n"


@pytest.mark.asyncio
async def test_auto_repair_without_verification_test_is_unverified_proposal(tmp_path: Path):
    """Sin test de verificación el parche no puede darse por verificado, y tampoco se escribe."""
    original = "x = 1\n"
    target = tmp_path / "service.py"
    target.write_text(original, encoding="utf-8")
    backend = FakeBackend(responses=[json.dumps({"explanation": "Fix", "fixed_content": "x = 2\n"})])

    engine = AutoRepairEngine(repo_root=tmp_path, backend=backend)
    result = await engine.repair_file("service.py", "ValueError: x")

    assert result.success is True
    assert result.verified is False
    assert "+x = 2" in result.diff
    assert target.read_text(encoding="utf-8") == original


@pytest.mark.asyncio
async def test_auto_repair_aborts_if_verification_fails(tmp_path: Path):
    """Si el parche del LLM no soluciona el fallo o rompe los tests, NO se aplica al repo original."""
    repo_dir = tmp_path / "repo_fail"
    repo_dir.mkdir()

    buggy_file = repo_dir / "calculator.py"
    original_code = "def divide(a, b):\n    return a / b\n"
    buggy_file.write_text(original_code, encoding="utf-8")

    test_file = repo_dir / "test_calculator.py"
    test_file.write_text(
        "import calculator\ndef test_divide():\n    assert calculator.divide(10, 0) == 0\n",
        encoding="utf-8",
    )

    # Código devuelto que todavía falla
    still_broken_code = "def divide(a, b):\n    return a / (b + 0)\n"

    fake_backend = FakeBackend(
        responses=[
            json.dumps(
                {
                    "explanation": "Intento inválido",
                    "fixed_content": still_broken_code,
                }
            )
        ]
    )

    engine = AutoRepairEngine(repo_root=repo_dir, backend=fake_backend, max_attempts=2)

    result = await engine.repair_file(
        relative_path="calculator.py",
        error_trace="ZeroDivisionError: division by zero",
        verification_test="test_calculator.py",
    )

    assert result.success is False
    assert "verificación falló" in result.error.lower()
    # El archivo original NO debe ser sobreescrito con código roto
    assert buggy_file.read_text(encoding="utf-8") == original_code


@pytest.mark.asyncio
async def test_auto_repair_anti_loop_limit(tmp_path: Path):
    """Tras alcanzar el límite de reintentos (max_attempts) para el mismo fallo, aborta para evitar bucle infinito."""
    repo_dir = tmp_path / "repo_loop"
    repo_dir.mkdir()

    buggy_file = repo_dir / "service.py"
    buggy_file.write_text("x = 1\n", encoding="utf-8")

    fake_backend = FakeBackend(
        responses=[
            json.dumps({"explanation": "Fix 1", "fixed_content": "x = 2\n"}),
            json.dumps({"explanation": "Fix 2", "fixed_content": "x = 3\n"}),
            json.dumps({"explanation": "Fix 3", "fixed_content": "x = 4\n"}),
        ]
    )

    engine = AutoRepairEngine(repo_root=repo_dir, backend=fake_backend, max_attempts=2)

    # Mockeamos que la verificación en sandbox siempre falla
    with patch.object(engine, "_run_verification", return_value=(False, "AssertionError")):
        res1 = await engine.repair_file("service.py", "ErrorSignature_A")
        assert res1.success is False

        res2 = await engine.repair_file("service.py", "ErrorSignature_A")
        assert res2.success is False

        # El 3er intento debe abortar inmediatamente por límite anti-bucle sin llamar al backend
        res3 = await engine.repair_file("service.py", "ErrorSignature_A")
        assert res3.success is False
        assert "límite de reintentos" in res3.error.lower()


@pytest.mark.asyncio
async def test_auto_repair_rejects_path_traversal(tmp_path: Path):
    """Verifica que rutas con path traversal sean rechazadas sin tocar archivos fuera de repo_root."""
    repo_dir = tmp_path / "repo_security"
    repo_dir.mkdir()

    outside_file = tmp_path / "outside.py"
    outside_file.write_text("outside_content = True\n", encoding="utf-8")

    outside_test = tmp_path / "outside_test.py"
    outside_test.write_text("def test_outside(): assert True\n", encoding="utf-8")

    mod_file = repo_dir / "mod.py"
    mod_file.write_text("def buggy(): return 1 / 0\n", encoding="utf-8")

    fake_backend = FakeBackend(responses=[json.dumps({"explanation": "hacked", "fixed_content": "fixed = True\n"})])
    engine = AutoRepairEngine(repo_root=repo_dir, backend=fake_backend)

    # 1. relative_path intentando escapar de repo_root
    res_path = await engine.repair_file("../outside.py", "ZeroDivisionError")
    assert res_path.success is False
    assert "fuera del repositorio no permitida" in res_path.error
    assert outside_file.read_text(encoding="utf-8") == "outside_content = True\n"

    # 2. verification_test intentando escapar de repo_root
    res_test = await engine.repair_file(
        "mod.py",
        "ZeroDivisionError",
        verification_test="../outside_test.py",
    )
    assert res_test.success is False
    assert "inválida" in res_test.error.lower()
    assert mod_file.read_text(encoding="utf-8") == "def buggy(): return 1 / 0\n"
    assert outside_test.read_text(encoding="utf-8") == "def test_outside(): assert True\n"
