"""Offline unit and CI-parity contract tests for scripts/verify_polyglot.py and .github/*.yml."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

from scripts import verify_polyglot

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "adversarial-testing.yml"
DEPENDABOT_PATH = REPO_ROOT / ".github" / "dependabot.yml"


def test_resolve_rust_target_dir_precedence() -> None:
    assert (
        verify_polyglot.resolve_rust_target_dir(
            " D:\\custom-target ",
            environ={"CARGO_TARGET_DIR": "E:\\env-target"},
            f_drive_exists=True,
        )
        == "D:\\custom-target"
    )
    assert (
        verify_polyglot.resolve_rust_target_dir(
            None,
            environ={"CARGO_TARGET_DIR": "E:\\env-target"},
            f_drive_exists=True,
        )
        == "E:\\env-target"
    )
    assert (
        verify_polyglot.resolve_rust_target_dir(
            None,
            environ={},
            f_drive_exists=True,
        )
        == r"F:\rust-target"
    )
    assert (
        verify_polyglot.resolve_rust_target_dir(
            None,
            environ={},
            f_drive_exists=False,
        )
        is None
    )


def test_build_steps_suites_and_skip_mutation(tmp_path: Path) -> None:
    py_steps = verify_polyglot.build_steps("python", repo_root=tmp_path, python_executable="py.exe")
    assert [s.name for s in py_steps] == ["python:pytest-offline", "python:verify-bot-diff"]
    assert "--disable-socket" in py_steps[0].cmd
    assert "tests/test_verify_polyglot.py" in py_steps[0].cmd
    assert "--mode" in py_steps[1].cmd and "full" in py_steps[1].cmd and "--offline" in py_steps[1].cmd

    py_no_mut = verify_polyglot.build_steps(
        "python",
        skip_mutation=True,
        repo_root=tmp_path,
        python_executable="py.exe",
    )
    assert [s.name for s in py_no_mut] == ["python:pytest-offline"]

    rust_steps = verify_polyglot.build_steps(
        "rust",
        repo_root=tmp_path,
        rust_target_dir=r"F:\rust-target",
    )
    assert [s.name for s in rust_steps] == ["rust:check-all"]
    assert rust_steps[0].cwd == tmp_path.resolve() / "clients" / "orion-gpui"
    assert rust_steps[0].env == {"CARGO_TARGET_DIR": r"F:\rust-target"}
    assert r".\scripts\check-all.ps1" in rust_steps[0].cmd

    ts_steps = verify_polyglot.build_steps("ts", repo_root=tmp_path)
    expected_ts_names = [
        "ts:orion-gateway:lint",
        "ts:orion-gateway:test",
        "ts:orion-activity:typecheck",
        "ts:orion-activity:lint",
        "ts:orion-activity:lint:eslint",
        "ts:orion-activity:audit:knip",
        "ts:orion-activity:test",
        "ts:orion-voice:typecheck",
        "ts:orion-voice:lint",
        "ts:orion-voice:lint:eslint",
        "ts:orion-voice:audit:knip",
        "ts:orion-voice:test",
    ]
    assert [s.name for s in ts_steps] == expected_ts_names

    all_steps = verify_polyglot.build_steps("all", repo_root=tmp_path, rust_target_dir=r"F:\rust-target")
    assert [s.name for s in all_steps] == [s.name for s in py_steps + rust_steps + ts_steps]

    with pytest.raises(ValueError, match="Unsupported suite"):
        verify_polyglot.build_steps("invalid", repo_root=tmp_path)


def test_resolve_executable_windows_cmd_shim(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verify_polyglot.sys, "platform", "win32")

    def fake_which(name: str) -> str | None:
        if name == "pnpm.cmd":
            return r"C:\npm\pnpm.cmd"
        return None

    monkeypatch.setattr(verify_polyglot.shutil, "which", fake_which)
    assert verify_polyglot.resolve_executable("pnpm") == r"C:\npm\pnpm.cmd"
    assert verify_polyglot.resolve_executable("missing_tool") == "missing_tool"


def test_run_step_handles_success_failure_timeout_and_oserror(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    step = verify_polyglot.CommandStep(
        name="sample",
        suite="python",
        cmd=("echo", "ok"),
        cwd=tmp_path,
        timeout_secs=2.5,
    )

    ok_proc = MagicMock(returncode=0, stdout="all good", stderr="")
    monkeypatch.setattr(verify_polyglot.subprocess, "run", lambda *a, **kw: ok_proc)
    ok_res = verify_polyglot.run_step(step)
    assert ok_res.passed is True and ok_res.returncode == 0 and ok_res.timed_out is False

    fail_proc = MagicMock(returncode=2, stdout="", stderr="assertion failed")
    monkeypatch.setattr(verify_polyglot.subprocess, "run", lambda *a, **kw: fail_proc)
    fail_res = verify_polyglot.run_step(step)
    assert fail_res.passed is False and fail_res.returncode == 2 and "assertion failed" in fail_res.output_tail

    def raise_timeout(*_args: object, **_kwargs: object) -> object:
        raise subprocess.TimeoutExpired(cmd=["echo"], timeout=2.5, output=b"partial", stderr=b"hang")

    monkeypatch.setattr(verify_polyglot.subprocess, "run", raise_timeout)
    timeout_res = verify_polyglot.run_step(step)
    assert timeout_res.passed is False and timeout_res.returncode == 124 and timeout_res.timed_out is True

    def raise_oserror(*_args: object, **_kwargs: object) -> object:
        raise FileNotFoundError("binary missing")

    monkeypatch.setattr(verify_polyglot.subprocess, "run", raise_oserror)
    os_res = verify_polyglot.run_step(step)
    assert os_res.passed is False and os_res.returncode == 127 and "binary missing" in os_res.output_tail


def test_cli_main_json_out_and_exit_code_propagation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    json_ok = tmp_path / "out" / "polyglot-ok.json"
    monkeypatch.setattr(
        verify_polyglot.subprocess,
        "run",
        lambda *a, **kw: MagicMock(returncode=0, stdout="ok", stderr=""),
    )
    rc_ok = verify_polyglot.main(
        [
            "--suite",
            "python",
            "--skip-mutation",
            "--repo-root",
            str(tmp_path),
            "--rust-target-dir",
            r"D:\rt",
            "--json-out",
            str(json_ok),
        ]
    )
    assert rc_ok == 0
    payload = json.loads(json_ok.read_text(encoding="utf-8"))
    assert payload["suite"] == "python"
    assert payload["passed"] is True
    assert payload["skip_mutation"] is True
    assert payload["rust_target_dir"] == r"D:\rt"
    assert payload["total_steps"] == 1
    assert payload["passed_steps"] == 1
    assert payload["failed_steps"] == 0

    call_idx = {"n": 0}

    def second_fails(*_args: object, **_kwargs: object) -> MagicMock:
        call_idx["n"] += 1
        rc = 0 if call_idx["n"] == 1 else 1
        return MagicMock(returncode=rc, stdout="", stderr="boom" if rc else "")

    json_fail = tmp_path / "polyglot-fail.json"
    monkeypatch.setattr(verify_polyglot.subprocess, "run", second_fails)
    rc_fail = verify_polyglot.main(
        [
            "--suite",
            "python",
            "--repo-root",
            str(tmp_path),
            "--json-out",
            str(json_fail),
        ]
    )
    assert rc_fail == 1
    fail_payload = json.loads(json_fail.read_text(encoding="utf-8"))
    assert fail_payload["passed"] is False
    assert fail_payload["passed_steps"] == 1
    assert fail_payload["failed_steps"] == 1


def test_verify_polyglot_is_synchronous_and_configures_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    src = (REPO_ROOT / "scripts" / "verify_polyglot.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    async_funcs = [node.name for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)]
    assert async_funcs == []

    fake_out = MagicMock()
    fake_err = MagicMock()
    monkeypatch.setattr(verify_polyglot.sys, "stdout", fake_out)
    monkeypatch.setattr(verify_polyglot.sys, "stderr", fake_err)
    verify_polyglot._configure_utf8_streams()
    fake_out.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")
    fake_err.reconfigure.assert_called_once_with(encoding="utf-8", errors="replace")


def test_dependabot_yaml_invariants() -> None:
    doc = yaml.safe_load(DEPENDABOT_PATH.read_text(encoding="utf-8"))
    assert doc["version"] == 2
    entries = {(item["package-ecosystem"], item["directory"]): item["schedule"]["interval"] for item in doc["updates"]}
    assert entries == {
        ("github-actions", "/"): "weekly",
        ("cargo", "/clients/orion-gpui"): "weekly",
        ("npm", "/apps/orion-gateway"): "weekly",
        ("npm", "/apps/orion-activity"): "weekly",
        ("npm", "/apps/orion-voice"): "weekly",
    }
