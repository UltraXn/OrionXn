from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_is_test_path_classifies_package_and_root_tests():
    from scripts.verify_bot_diff import _is_test_path

    assert _is_test_path("tests/test_foo.py") is True
    assert _is_test_path("pkg/tests/helper.py") is True
    assert _is_test_path("test_root.py") is True
    assert _is_test_path("pkg/conftest.py") is True
    assert _is_test_path("pkg/foo_test.py") is True
    assert _is_test_path("coding_harness/asdd/test_author.py") is False
    assert _is_test_path("README.md") is False
    assert _is_test_path("") is False


@pytest.mark.timeout(60)
@pytest.mark.asyncio
async def test_verify_bot_diff_cli_fast_and_full_offline_json_out(tmp_path: Path):
    mod = tmp_path / "sample_bot.py"
    mod.write_text("def ok_limit(x: int) -> bool:\n    return x >= 10\n", encoding="utf-8")
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_sample_bot.py").write_text(
        "from sample_bot import ok_limit\n"
        "def test_ok_limit():\n"
        "    assert ok_limit(10) is True\n"
        "    assert ok_limit(9) is False\n"
        "    assert ok_limit(11) is True\n",
        encoding="utf-8",
    )
    out_json = tmp_path / "report.json"

    from scripts.verify_bot_diff import execute_verification

    fast_report, proc = await asyncio.gather(
        execute_verification(repo_root=tmp_path, mode="fast", files=["sample_bot.py"]),
        asyncio.to_thread(
            subprocess.run,
            [
                sys.executable,
                str(REPO_ROOT / "scripts/verify_bot_diff.py"),
                "--repo-root",
                str(tmp_path),
                "--mode",
                "full",
                "--offline",
                "--files",
                "sample_bot.py",
                "--lines",
                "sample_bot.py:1-2",
                "--max-mutants",
                "3",
                "--max-workers",
                "6",
                "--min-mutation-score",
                "0.80",
                "--json-out",
                str(out_json),
            ],
            capture_output=True,
            text=True,
            check=False,
        ),
    )
    assert fast_report.passed is True and fast_report.fast_gate_ok is True
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["mode"] == "full" and data["passed"] is True and data["mutation_report"]["score"] >= 0.80


@pytest.mark.timeout(60)
def test_verify_bot_diff_cli_fails_when_mutation_below_threshold_and_detects_dirty_head_diff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=tmp_path, check=True, capture_output=True)
    mod = tmp_path / "weak_mod.py"
    mod.write_text("def f(a: int) -> bool:\n    return False\n", encoding="utf-8")
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_weak_mod.py").write_text(
        "from weak_mod import f\ndef test_w():\n    assert isinstance(f(15), bool)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    # Uncommitted edit under default --base HEAD must be detected!
    mod.write_text(
        "def f(a: int) -> bool:\n    if a >= 10:\n        return a + 1 > 0\n    return False\n",
        encoding="utf-8",
    )

    from scripts.verify_bot_diff import main as verify_main

    monkeypatch.setattr(
        "scripts.verify_bot_diff._run_async_cmd",
        AsyncMock(return_value=(0, "")),
    )
    monkeypatch.setattr(
        "reviewer.testing.diff_mutation._run_pytest_subprocess",
        AsyncMock(return_value=(0, "")),
    )
    rc = verify_main(
        [
            "--repo-root",
            str(tmp_path),
            "--mode",
            "full",
            "--offline",
            "--max-mutants",
            "5",
            "--max-workers",
            "6",
            "--min-mutation-score",
            "0.80",
        ]
    )
    assert rc == 1


def test_reviewer_testing_package_exports():
    import reviewer.testing as rt

    for sym in (
        "AdversarialFinding",
        "BotVerificationReport",
        "DiffMutationReport",
        "JudgeVerdict",
        "MutantResult",
        "MutantSpec",
        "compute_mutation_report",
        "validate_adversarial_finding",
        "discover_bot_tests_by_file",
        "extract_changed_lines",
        "generate_mutants_for_file",
        "parse_line_ranges",
        "path_to_module_name",
        "run_diff_mutation",
        "select_stratified_mutants",
        "deduplicate_findings",
        "run_adversarial_critics",
        "run_adversarial_pipeline",
        "run_skeptical_judge",
        "validate_repro_test_ast",
        "verify_with_red_test",
    ):
        assert hasattr(rt, sym), f"Missing export: {sym}"
