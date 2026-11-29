from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from reviewer.testing.diff_mutation import (
    discover_bot_tests_by_file,
    extract_changed_lines,
    generate_mutants_for_file,
    parse_line_ranges,
    path_to_module_name,
    run_diff_mutation,
    select_stratified_mutants,
)


def test_extract_changed_lines_and_package_names():
    diff = (
        "diff --git a/demo.py b/demo.py\n"
        "--- a/demo.py\n"
        "+++ b/demo.py\n"
        "@@ -1,3 +1,4 @@\n"
        " def f(x):\n"
        "-    return x > 18\n"
        "+    if x >= 18:\n"
        "+        return True\n"
        "     return False\n"
        "diff --git a/deleted.py b/deleted.py\n"
        "deleted file mode 100644\n"
        "--- a/deleted.py\n"
        "+++ /dev/null\n"
        "@@ -1 +0,0 @@\n"
        "-x = 1\n"
        "diff --git a/tests/test_demo.py b/tests/test_demo.py\n"
        "--- a/tests/test_demo.py\n"
        "+++ b/tests/test_demo.py\n"
        "@@ -1 +1 @@\n"
        "-assert True\n"
        "+assert False\n"
        "diff --git a/test_root.py b/test_root.py\n"
        "--- a/test_root.py\n"
        "+++ b/test_root.py\n"
        "@@ -1 +1 @@\n"
        "-x = 1\n"
        "+x = 2\n"
        "diff --git a/pkg/conftest.py b/pkg/conftest.py\n"
        "--- a/pkg/conftest.py\n"
        "+++ b/pkg/conftest.py\n"
        "@@ -1 +1 @@\n"
        "-x = 1\n"
        "+x = 2\n"
        "diff --git a/pkg/mod_test.py b/pkg/mod_test.py\n"
        "--- a/pkg/mod_test.py\n"
        "+++ b/pkg/mod_test.py\n"
        "@@ -1 +1 @@\n"
        "-x = 1\n"
        "+x = 2\n"
        "diff --git a/notes.md b/notes.md\n"
        "--- a/notes.md\n"
        "+++ b/notes.md\n"
        "@@ -1 +1 @@\n"
        "-old\n"
        "+new\n"
    )
    assert extract_changed_lines(diff) == {"demo.py": {2, 3}}
    assert parse_line_ranges(["compactor/engine.py:10-12", "tools.py:42"]) == {
        "compactor/engine.py": {10, 11, 12},
        "tools.py": {42},
    }
    assert path_to_module_name("compactor/lifecycle_rules.py") == "compactor.lifecycle_rules"
    assert path_to_module_name("compactor/__init__.py") == "compactor"
    assert path_to_module_name("trading_risk_gateway.py") == "trading_risk_gateway"


def test_generate_mutants_covers_boundaries_and_skips_noise_and_main_guard():
    src = (
        '"""Docstring 1."""\n'
        "import logging\n"
        "logger = logging.getLogger(__name__)\n"
        "def check(age: int, flag: bool) -> bool:\n"
        "    logger.info('age %s', 18)\n"
        "    mapping = {1: 'a'}\n"
        "    if age >= 18 and not flag:\n"
        "        return age <= 65\n"
        "    return False\n"
        "if __name__ == '__main__':\n"
        "    raise SystemExit(1)\n"
    )
    muts = generate_mutants_for_file(src, "mod.py", target_lines={7, 8})
    ops = {m.operator for m in muts}
    assert {"GtE->Gt", "And->Or", "NotRemove", "LtE->Lt", "ReturnNone"} <= ops
    assert all(m.line_no in {7, 8} for m in muts)
    full_muts = generate_mutants_for_file(src, "mod.py", target_lines=None)
    assert not any(m.line_no in {1, 5, 6, 10, 11} for m in full_muts)


def test_select_stratified_mutants_round_robin_prevents_starvation():
    big_src = "\n".join(f"def f{i}(x):\n    return x >= {i}" for i in range(25)) + "\n"
    by_file = {
        "big.py": generate_mutants_for_file(big_src, "big.py"),
        "small_a.py": generate_mutants_for_file("def g(x):\n    return x <= 2\n", "small_a.py"),
        "small_b.py": generate_mutants_for_file("def h(x):\n    return x == 3\n", "small_b.py"),
    }
    chosen = select_stratified_mutants(by_file, max_mutants=6)
    assert len(chosen) == 6 and len({m.mutant_id for m in chosen}) == 6
    assert {m.file_path for m in chosen} == {"big.py", "small_a.py", "small_b.py"}


def test_discover_bot_tests_by_file_matches_package_tests_and_properties(tmp_path: Path):
    (tmp_path / "compactor").mkdir()
    (tmp_path / "compactor" / "lifecycle_rules.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "other.py").write_text("y = 2\n", encoding="utf-8")
    (tmp_path / "tests" / "properties").mkdir(parents=True)
    (tmp_path / "tests" / "test_compactor.py").write_text("from compactor import engine\n", encoding="utf-8")
    (tmp_path / "tests" / "test_other.py").write_text("import other\n", encoding="utf-8")
    (tmp_path / "tests" / "properties" / "test_prop_compactor_stateful.py").write_text(
        "from compactor.engine import OrionVerbatimCompactor\n", encoding="utf-8"
    )
    mapping = discover_bot_tests_by_file(tmp_path, ["compactor/lifecycle_rules.py", "other.py"])
    assert set(mapping["compactor/lifecycle_rules.py"]) == {
        "tests/test_compactor.py",
        "tests/properties/test_prop_compactor_stateful.py",
    }
    assert mapping["other.py"] == ["tests/test_other.py"]


@pytest.mark.timeout(60)
@pytest.mark.asyncio
async def test_shadow_overlay_mutates_root_nested_and_package_init_without_touching_disk(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    init_mod = pkg / "__init__.py"
    init_mod.write_text("DEFAULT_MIN = 1\ndef pkg_ok(x: int) -> bool:\n    return x >= DEFAULT_MIN\n", encoding="utf-8")
    root_mod = tmp_path / "age_root.py"
    root_mod.write_text("def is_adult(age: int) -> bool:\n    return age >= 18\n", encoding="utf-8")
    nested_mod = pkg / "calc.py"
    nested_mod.write_text("def clamp_pos(x: int) -> int:\n    return x if x > 1 else 0\n", encoding="utf-8")

    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_age_root.py").write_text(
        "from age_root import is_adult\n"
        "def test_weak():\n"
        "    assert is_adult(30) is True\n"
        "    assert is_adult(10) is False\n",
        encoding="utf-8",
    )
    (tests_dir / "test_pkg.py").write_text(
        "from pkg import pkg_ok\n"
        "from pkg.calc import clamp_pos\n"
        "def test_exact():\n"
        "    assert pkg_ok(1) is True and pkg_ok(0) is False\n"
        "    assert clamp_pos(2) == 2 and clamp_pos(1) == 0 and clamp_pos(0) == 0\n",
        encoding="utf-8",
    )

    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (root_mod, nested_mod, init_mod)}
    report = await run_diff_mutation(
        tmp_path,
        target_files=["age_root.py", "pkg/calc.py", "pkg/__init__.py"],
        full_file=True,
        max_mutants=3,
        max_workers=6,
        min_mutants_for_gate=1,
        threshold=0.80,
    )
    for p, digest in before.items():
        assert hashlib.sha256(p.read_bytes()).hexdigest() == digest
    assert any(
        r.file_path == "age_root.py" and r.operator == "GtE->Gt" and r.status == "survived" for r in report.results
    )
    assert any(r.file_path == "pkg/calc.py" and r.status == "killed" for r in report.results)
    assert any(r.file_path == "pkg/__init__.py" and r.status == "killed" for r in report.results)


@pytest.mark.timeout(60)
@pytest.mark.asyncio
async def test_run_diff_mutation_fails_if_baseline_already_red(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = tmp_path / "m.py"
    mod.write_text("def f(x: int) -> bool:\n    return x >= 1\n", encoding="utf-8")
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_m.py").write_text("def test_fail():\n    assert False\n", encoding="utf-8")
    monkeypatch.setattr(
        "reviewer.testing.diff_mutation._run_pytest_subprocess",
        AsyncMock(return_value=(1, "FAILED tests/test_m.py::test_fail")),
    )
    report = await run_diff_mutation(tmp_path, target_files=["m.py"], full_file=True, min_mutants_for_gate=1)
    assert report.passed is False
    assert all(r.status == "survived" for r in report.results) or report.total_mutants == 0


@pytest.mark.timeout(60)
@pytest.mark.asyncio
async def test_run_diff_mutation_records_unmatched_file_as_survived_without_bare_pytest(tmp_path: Path):
    (tmp_path / "orphan.py").write_text("def g(x: int) -> bool:\n    return x >= 5\n", encoding="utf-8")
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_unrelated.py").write_text("def test_boom():\n    assert False\n", encoding="utf-8")

    report = await run_diff_mutation(tmp_path, target_files=["orphan.py"], full_file=True, min_mutants_for_gate=1)
    assert report.total_mutants > 0
    assert report.passed is False
    assert all(r.status == "survived" and r.error_excerpt == "No matching tests discovered" for r in report.results)


def test_package_test_author_not_excluded_and_discovers_exact_test_and_stops_prop_bleed(tmp_path: Path):
    diff = (
        "diff --git a/coding_harness/asdd/test_author.py b/coding_harness/asdd/test_author.py\n"
        "--- a/coding_harness/asdd/test_author.py\n"
        "+++ b/coding_harness/asdd/test_author.py\n"
        "@@ -1 +1,2 @@\n"
        " def generate():\n"
        "+    return 1\n"
    )
    assert extract_changed_lines(diff) == {"coding_harness/asdd/test_author.py": {2}}

    (tmp_path / "coding_harness" / "asdd").mkdir(parents=True)
    (tmp_path / "coding_harness" / "asdd" / "test_author.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "sample_tools").mkdir()
    (tmp_path / "sample_tools" / "router_mod.py").write_text("y = 1\n", encoding="utf-8")
    (tmp_path / "tests" / "properties").mkdir(parents=True)
    (tmp_path / "tests" / "test_coding_harness_asdd_test_author.py").write_text(
        "from coding_harness.asdd.test_author import x\n", encoding="utf-8"
    )
    (tmp_path / "tests" / "test_evals_metamorphic_and_redteam.py").write_text(
        "from sample_tools.router_mod import y\n", encoding="utf-8"
    )
    (tmp_path / "tests" / "properties" / "test_prop_bot_security.py").write_text(
        "from sample_tools.security_guardrails import z\n", encoding="utf-8"
    )

    mapping = discover_bot_tests_by_file(
        tmp_path,
        ["coding_harness/asdd/test_author.py", "sample_tools/router_mod.py"],
    )
    assert mapping["coding_harness/asdd/test_author.py"] == ["tests/test_coding_harness_asdd_test_author.py"]
    assert mapping["sample_tools/router_mod.py"] == ["tests/test_evals_metamorphic_and_redteam.py"]
