"""
Unit tests for the Goldfish Adversarial Test Engine.

Validates contract stub extraction, AST single-site mutations,
and mutant evaluation.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from research.goldfish_tester import (
    evaluate_mutant,
    extract_public_contract_stub,
    generate_ast_mutants,
)


def test_extract_public_contract_stub_sync_function() -> None:
    source = '''
def calculate_pam(systolic: int, diastolic: int) -> float:
    """Calculate mean arterial pressure."""
    diff = systolic - diastolic
    pam = diastolic + (diff / 3.0)
    return pam
'''
    stub = extract_public_contract_stub(source)
    parsed = ast.parse(stub)
    assert isinstance(parsed, ast.Module)
    assert "Calculate mean arterial pressure." in stub
    assert "def calculate_pam(systolic: int, diastolic: int) -> float:" in stub
    assert "raise NotImplementedError('Clean-room contract stub')" in stub
    assert "diff = systolic - diastolic" not in stub

    # Verify stub AST structure contains NotImplementedError raise
    func_node = parsed.body[0]
    assert isinstance(func_node, ast.FunctionDef)
    assert func_node.name == "calculate_pam"
    raise_stmt = func_node.body[1]
    assert isinstance(raise_stmt, ast.Raise)
    assert isinstance(raise_stmt.exc, ast.Call)
    assert isinstance(raise_stmt.exc.func, ast.Name)
    assert raise_stmt.exc.func.id == "NotImplementedError"


def test_extract_public_contract_stub_async_function() -> None:
    source = '''
async def fetch_url(url: str, timeout: int = 10) -> bytes:
    """Fetch URL payload asynchronously."""
    async with aiohttp.ClientSession() as session:
        resp = await session.get(url)
        return await resp.read()
'''
    stub = extract_public_contract_stub(source)
    parsed = ast.parse(stub)
    assert isinstance(parsed, ast.Module)
    assert "Fetch URL payload asynchronously." in stub
    assert "async def fetch_url(url: str, timeout: int=10) -> bytes:" in stub
    assert "raise NotImplementedError('Clean-room contract stub')" in stub
    assert "aiohttp.ClientSession" not in stub


def test_extract_public_contract_stub_without_docstring() -> None:
    source = """
def simple_identity(x: int) -> int:
    return x
"""
    stub = extract_public_contract_stub(source)
    parsed = ast.parse(stub)
    assert isinstance(parsed, ast.Module)
    assert "def simple_identity(x: int) -> int:" in stub
    assert "raise NotImplementedError('Clean-room contract stub')" in stub
    assert "return x" not in stub


def test_extract_public_contract_stub_class_and_methods() -> None:
    source = '''
class ServiceClient:
    """External API client."""

    base_url: str = "https://api.example.com"
    timeout: int = 30

    def __init__(self, token: str) -> None:
        """Initialize client."""
        self._token = token

    @property
    def is_configured(self) -> bool:
        return bool(self._token)

    @classmethod
    def create_default(cls) -> "ServiceClient":
        """Factory method."""
        return cls("default_token")
'''
    stub = extract_public_contract_stub(source)
    parsed = ast.parse(stub)
    assert isinstance(parsed, ast.Module)
    assert "class ServiceClient:" in stub
    assert "External API client." in stub
    assert "base_url: str = 'https://api.example.com'" in stub
    assert "def __init__(self, token: str) -> None:" in stub
    assert "@property" in stub
    assert "@classmethod" in stub
    assert "self._token = token" not in stub


def test_extract_public_contract_stub_nested_classes() -> None:
    source = '''
class Container:
    """Top-level container."""

    class NestedHelper:
        """Inner helper."""

        def compute(self, val: int) -> int:
            """Inner doc."""
            return val * 2
'''
    stub = extract_public_contract_stub(source)
    parsed = ast.parse(stub)
    assert isinstance(parsed, ast.Module)
    assert "class Container:" in stub
    assert "class NestedHelper:" in stub
    assert "Inner helper." in stub
    assert "Inner doc." in stub
    assert "return val * 2" not in stub


def test_extract_public_contract_stub_empty_class() -> None:
    source = """
class CustomError(Exception):
    pass
"""
    stub = extract_public_contract_stub(source)
    parsed = ast.parse(stub)
    assert isinstance(parsed, ast.Module)
    assert "class CustomError(Exception):" in stub
    assert "pass" in stub


def test_extract_public_contract_stub_preserves_imports_and_types() -> None:
    source = '''
"""Module documentation."""
from __future__ import annotations

import os
from typing import TYPE_CHECKING, List, Optional

type DataID = int
ConfigMap = dict[str, str]

if TYPE_CHECKING:
    import pathlib

def execute(item_id: DataID) -> Optional[str]:
    """Execute item."""
    return str(item_id)
'''
    stub = extract_public_contract_stub(source)
    parsed = ast.parse(stub)
    assert isinstance(parsed, ast.Module)
    assert "Module documentation." in stub
    assert "from __future__ import annotations" in stub
    assert "import os" in stub
    assert "from typing import TYPE_CHECKING, List, Optional" in stub
    assert "type DataID = int" in stub
    assert "ConfigMap = dict[str, str]" in stub
    assert "if TYPE_CHECKING:" in stub
    assert "import pathlib" in stub
    assert "def execute(item_id: DataID) -> Optional[str]:" in stub


def test_extract_public_contract_stub_syntax_error() -> None:
    source = "def broken_code(:"
    with pytest.raises(SyntaxError):
        extract_public_contract_stub(source)


def test_extract_public_contract_stub_empty_source() -> None:
    stub = extract_public_contract_stub("")
    assert stub == ""
    parsed = ast.parse(stub)
    assert isinstance(parsed, ast.Module)
    assert not parsed.body


def test_generate_ast_mutants_compare_operators() -> None:
    source = """
def compare_all(a: int, b: int) -> tuple[bool, ...]:
    r1 = a == b
    r2 = a != b
    r3 = a < b
    r4 = a <= b
    r5 = a > b
    r6 = a >= b
    return (r1, r2, r3, r4, r5, r6)
"""
    mutants = generate_ast_mutants(source)
    assert len(mutants) == 6

    descriptions = [desc for _, _, desc in mutants]
    assert descriptions == [
        "Eq -> NotEq",
        "NotEq -> Eq",
        "Lt -> LtE",
        "LtE -> Lt",
        "Gt -> GtE",
        "GtE -> Gt",
    ]

    expected_ops = ["!=", "==", "<=", "<", ">=", ">"]
    for idx, (m_src, lineno, _) in enumerate(mutants):
        assert lineno == idx + 3
        parsed = ast.parse(m_src)
        assert isinstance(parsed, ast.Module)
        assert expected_ops[idx] in m_src


def test_generate_ast_mutants_boolop() -> None:
    source = """
def logic(a: bool, b: bool) -> bool:
    and_res = a and b
    or_res = a or b
    return and_res or or_res
"""
    mutants = generate_ast_mutants(source)
    # line 3: and -> or
    # line 4: or -> and
    # line 5: or -> and
    assert len(mutants) == 3
    descriptions = [desc for _, _, desc in mutants]
    assert descriptions == ["And -> Or", "Or -> And", "Or -> And"]
    assert mutants[0][1] == 3
    assert mutants[1][1] == 4
    assert mutants[2][1] == 5


def test_generate_ast_mutants_boolean_constants() -> None:
    source = """
def flags():
    enabled = True
    disabled = False
    number = 42
    name = "True"
    return enabled, disabled
"""
    mutants = generate_ast_mutants(source)
    assert len(mutants) == 2
    assert mutants[0][2] == "True -> False"
    assert mutants[0][1] == 3
    assert "enabled = False" in mutants[0][0]

    assert mutants[1][2] == "False -> True"
    assert mutants[1][1] == 4
    assert "disabled = True" in mutants[1][0]


def test_generate_ast_mutants_chained_compare() -> None:
    source = "valid = 1 < x < 10"
    mutants = generate_ast_mutants(source)
    assert len(mutants) == 2
    assert mutants[0][2] == "Lt -> LtE"
    assert "1 <= x < 10" in mutants[0][0]

    assert mutants[1][2] == "Lt -> LtE"
    assert "1 < x <= 10" in mutants[1][0]


def test_generate_ast_mutants_single_site_isolation() -> None:
    source = """
def check(a: int, b: int) -> bool:
    ready = True
    return a == b and ready
"""
    mutants = generate_ast_mutants(source)
    assert len(mutants) == 3
    # Site 0: Constant True -> False (line 3)
    # Site 1: BoolOp And -> Or (line 4)
    # Site 2: Compare Eq -> NotEq (line 4)
    assert mutants[0][2] == "True -> False"
    assert "ready = False" in mutants[0][0]
    assert "a == b and ready" in mutants[0][0]

    assert mutants[1][2] == "And -> Or"
    assert "ready = True" in mutants[1][0]
    assert "a == b or ready" in mutants[1][0]

    assert mutants[2][2] == "Eq -> NotEq"
    assert "ready = True" in mutants[2][0]
    assert "a != b and ready" in mutants[2][0]


def test_generate_ast_mutants_no_targets() -> None:
    source = """
def add(a: int, b: int) -> int:
    return a + b
"""
    mutants = generate_ast_mutants(source)
    assert mutants == []


def test_generate_ast_mutants_all_mutants_parse_back() -> None:
    source = """
def complex_validator(val: int, flag: bool) -> bool:
    if val > 0 and flag:
        return val <= 100 or val == 50
    return False
"""
    mutants = generate_ast_mutants(source)
    assert len(mutants) > 0
    for mutated_code, lineno, desc in mutants:
        assert lineno > 0
        assert desc
        parsed = ast.parse(mutated_code)
        assert isinstance(parsed, ast.Module)


def test_evaluate_mutant_survived_and_killed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    target_file = tmp_path / "calculator.py"
    target_file.write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
        newline="\n",
    )

    test_file = tmp_path / "test_calc.py"
    test_file.write_text(
        "from calculator import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
        newline="\n",
    )

    # Mutant 1: Still satisfies test (survives)
    surviving_mutant = "def add(a: int, b: int) -> int:\n    return b + a\n"
    survived = evaluate_mutant(
        surviving_mutant,
        target_path=target_file,
        test_path=test_file,
        timeout_seconds=30.0,
    )
    assert survived is True
    # Verify original target content was restored
    assert target_file.read_text(encoding="utf-8") == ("def add(a: int, b: int) -> int:\n    return a + b\n")

    # Mutant 2: Breaks test (killed)
    killed_mutant = "def add(a: int, b: int) -> int:\n    return a - b\n"
    survived = evaluate_mutant(
        killed_mutant,
        target_path=target_file,
        test_path=test_file,
        timeout_seconds=30.0,
    )
    assert survived is False
    assert target_file.read_text(encoding="utf-8") == ("def add(a: int, b: int) -> int:\n    return a + b\n")
