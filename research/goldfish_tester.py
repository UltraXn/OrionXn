"""
Goldfish Adversarial Test Engine.

Extracts clean-room contract stubs with stripped implementation bodies
and generates deterministic single-site AST mutants for adversarial verification.
"""

from __future__ import annotations

import ast
import copy
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

__all__ = [
    "BOOL_MUTATIONS",
    "COMPARE_MUTATIONS",
    "MutationSite",
    "evaluate_mutant",
    "extract_public_contract_stub",
    "generate_ast_mutants",
]

COMPARE_MUTATIONS: dict[type[ast.cmpop], tuple[Callable[[], ast.cmpop], str]] = {
    ast.Eq: (ast.NotEq, "Eq -> NotEq"),
    ast.NotEq: (ast.Eq, "NotEq -> Eq"),
    ast.Lt: (ast.LtE, "Lt -> LtE"),
    ast.LtE: (ast.Lt, "LtE -> Lt"),
    ast.Gt: (ast.GtE, "Gt -> GtE"),
    ast.GtE: (ast.Gt, "GtE -> Gt"),
}

BOOL_MUTATIONS: dict[type[ast.boolop], tuple[Callable[[], ast.boolop], str]] = {
    ast.And: (ast.Or, "And -> Or"),
    ast.Or: (ast.And, "Or -> And"),
}


@dataclass(frozen=True)
class MutationSite:
    """Represents a single-site AST mutation location."""

    site_index: int
    lineno: int
    description: str


def _is_docstring(stmt: ast.stmt) -> bool:
    """Check if statement is a string literal docstring."""
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)


def _make_contract_raise() -> ast.Raise:
    """Construct raise NotImplementedError statement for contract stubs."""
    return ast.Raise(
        exc=ast.Call(
            func=ast.Name(id="NotImplementedError", ctx=ast.Load()),
            args=[ast.Constant(value="Clean-room contract stub")],
            keywords=[],
        ),
        cause=None,
    )


def _build_stub_body(original_body: list[ast.stmt]) -> list[ast.stmt]:
    """Build stub body preserving docstring and appending raise statement."""
    raise_stmt = _make_contract_raise()
    if original_body and _is_docstring(original_body[0]):
        return [original_body[0], raise_stmt]
    return [raise_stmt]


def _transform_function(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> ast.FunctionDef | ast.AsyncFunctionDef:
    """Strip implementation body of function or coroutine."""
    node.body = _build_stub_body(node.body)
    return node


def _transform_class_stmt(stmt: ast.stmt, is_first: bool) -> ast.stmt | None:
    """Transform single statement inside a class body."""
    if is_first and _is_docstring(stmt):
        return stmt
    if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
        return _transform_function(stmt)
    if isinstance(stmt, ast.ClassDef):
        return _transform_class(stmt)
    if isinstance(stmt, ast.AnnAssign | ast.Assign | ast.TypeAlias | ast.Pass):
        return stmt
    return None


def _transform_class(node: ast.ClassDef) -> ast.ClassDef:
    """Transform class definition recursively, stubbing method bodies."""
    new_body: list[ast.stmt] = []
    for idx, stmt in enumerate(node.body):
        transformed = _transform_class_stmt(stmt, is_first=(idx == 0))
        if transformed is not None:
            new_body.append(transformed)
    node.body = new_body or [ast.Pass()]
    return node


def _is_type_checking_guard(test_node: ast.expr) -> bool:
    """Detect if expression guards TYPE_CHECKING block."""
    if isinstance(test_node, ast.Name) and test_node.id == "TYPE_CHECKING":
        return True
    return isinstance(test_node, ast.Attribute) and test_node.attr == "TYPE_CHECKING"


def _transform_module_stmt(stmt: ast.stmt, is_first: bool) -> ast.stmt | None:
    """Transform top-level statement in module body."""
    if is_first and _is_docstring(stmt):
        return stmt
    if isinstance(
        stmt,
        ast.Import | ast.ImportFrom | ast.TypeAlias | ast.Assign | ast.AnnAssign,
    ):
        return stmt
    if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
        return _transform_function(stmt)
    if isinstance(stmt, ast.ClassDef):
        return _transform_class(stmt)
    if isinstance(stmt, ast.If) and _is_type_checking_guard(stmt.test):
        return stmt
    return None


def extract_public_contract_stub(source: str) -> str:
    """
    Extract public contract stub with implementation bodies stripped.

    Preserves imports, type aliases, function signatures, return annotations,
    decorators, and docstrings. Replaces function bodies with NotImplementedError.
    """
    tree = ast.parse(source)
    new_body: list[ast.stmt] = []
    for idx, stmt in enumerate(tree.body):
        transformed = _transform_module_stmt(stmt, is_first=(idx == 0))
        if transformed is not None:
            new_body.append(transformed)
    tree.body = new_body
    ast.fix_missing_locations(tree)
    return ast.unparse(tree)


def _iter_preorder(node: ast.AST) -> Iterator[ast.AST]:
    """Iterate AST nodes in pre-order depth-first traversal."""
    yield node
    for child in ast.iter_child_nodes(node):
        yield from _iter_preorder(child)


def _collect_compare_sites(node: ast.Compare, start_idx: int) -> tuple[list[MutationSite], int]:
    """Collect mutation sites for relational comparison operators."""
    sites: list[MutationSite] = []
    idx = start_idx
    lineno = getattr(node, "lineno", 1)
    for op in node.ops:
        entry = COMPARE_MUTATIONS.get(type(op))
        if entry is not None:
            sites.append(MutationSite(idx, lineno, entry[1]))
            idx += 1
    return sites, idx


def _collect_boolop_site(node: ast.BoolOp, current_idx: int) -> tuple[MutationSite | None, int]:
    """Collect mutation site for boolean operator."""
    entry = BOOL_MUTATIONS.get(type(node.op))
    if entry is not None:
        lineno = getattr(node, "lineno", 1)
        return MutationSite(current_idx, lineno, entry[1]), current_idx + 1
    return None, current_idx


def _collect_constant_site(node: ast.Constant, current_idx: int) -> tuple[MutationSite | None, int]:
    """Collect mutation site for boolean literal constant."""
    if type(node.value) is bool:
        lineno = getattr(node, "lineno", 1)
        desc = "True -> False" if node.value is True else "False -> True"
        return MutationSite(current_idx, lineno, desc), current_idx + 1
    return None, current_idx


def _collect_node_sites(node: ast.AST, current_idx: int) -> tuple[list[MutationSite], int]:
    """Collect all mutation sites from an AST node."""
    if isinstance(node, ast.Compare):
        return _collect_compare_sites(node, current_idx)
    if isinstance(node, ast.BoolOp):
        site, next_idx = _collect_boolop_site(node, current_idx)
        return ([site] if site is not None else []), next_idx
    if isinstance(node, ast.Constant):
        site, next_idx = _collect_constant_site(node, current_idx)
        return ([site] if site is not None else []), next_idx
    return [], current_idx


def _collect_mutation_sites(tree: ast.AST) -> list[MutationSite]:
    """Collect all single-site mutation opportunities in source AST."""
    sites: list[MutationSite] = []
    current_idx = 0
    for node in _iter_preorder(tree):
        node_sites, current_idx = _collect_node_sites(node, current_idx)
        sites.extend(node_sites)
    return sites


def _mutate_compare(node: ast.Compare, current_idx: int, target_idx: int) -> tuple[int, bool]:
    """Mutate relational comparison operator if matching target index."""
    for i, op in enumerate(node.ops):
        entry = COMPARE_MUTATIONS.get(type(op))
        if entry is None:
            continue
        if current_idx == target_idx:
            node.ops[i] = entry[0]()
            return current_idx, True
        current_idx += 1
    return current_idx, False


def _mutate_boolop(node: ast.BoolOp, current_idx: int, target_idx: int) -> tuple[int, bool]:
    """Mutate boolean operator if matching target index."""
    entry = BOOL_MUTATIONS.get(type(node.op))
    if entry is not None:
        if current_idx == target_idx:
            node.op = entry[0]()
            return current_idx, True
        return current_idx + 1, False
    return current_idx, False


def _mutate_constant(node: ast.Constant, current_idx: int, target_idx: int) -> tuple[int, bool]:
    """Mutate boolean literal if matching target index."""
    if type(node.value) is bool:
        if current_idx == target_idx:
            node.value = not node.value
            return current_idx, True
        return current_idx + 1, False
    return current_idx, False


def _mutate_node_if_match(node: ast.AST, current_idx: int, target_idx: int) -> tuple[int, bool]:
    """Dispatch node mutation by AST type."""
    if isinstance(node, ast.Compare):
        return _mutate_compare(node, current_idx, target_idx)
    if isinstance(node, ast.BoolOp):
        return _mutate_boolop(node, current_idx, target_idx)
    if isinstance(node, ast.Constant):
        return _mutate_constant(node, current_idx, target_idx)
    return current_idx, False


def _apply_mutation_at_index(tree: ast.AST, target_idx: int) -> None:
    """Apply single mutation at specified index in AST traversal order."""
    current_idx = 0
    for node in _iter_preorder(tree):
        current_idx, done = _mutate_node_if_match(node, current_idx, target_idx)
        if done:
            break


def generate_ast_mutants(source: str) -> list[tuple[str, int, str]]:
    """
    Generate deterministic single-site AST mutants.

    Returns a list of (mutated_source_code, lineno, mutation_description).
    Mutates:
    - ast.Compare: Eq <-> NotEq, Lt <-> LtE, Gt <-> GtE.
    - ast.BoolOp: And <-> Or.
    - ast.Constant booleans: True <-> False.
    """
    tree = ast.parse(source)
    sites = _collect_mutation_sites(tree)
    mutants: list[tuple[str, int, str]] = []
    for site in sites:
        mutated_tree = copy.deepcopy(tree)
        _apply_mutation_at_index(mutated_tree, site.site_index)
        ast.fix_missing_locations(mutated_tree)
        mutants.append((ast.unparse(mutated_tree), site.lineno, site.description))
    return mutants


def evaluate_mutant(
    mutated_code: str,
    target_path: str | Path,
    test_path: str | Path,
    timeout_seconds: float = 10.0,
) -> bool:
    """
    Evaluate whether a mutant survives a pytest execution against test_path.

    Returns True if mutant survives (tests pass with exit 0),
    False if mutant is killed (test failure, syntax error, or timeout).
    """
    target = Path(target_path)
    original_code = target.read_text(encoding="utf-8")
    try:
        with open(target, "w", encoding="utf-8", newline="\n") as target_file:
            target_file.write(mutated_code)
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            str(test_path),
            "-q",
            "--tb=no",
        ]
        result = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False
    finally:
        with open(target, "w", encoding="utf-8", newline="\n") as target_file:
            target_file.write(original_code)
