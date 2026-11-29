"""Synchronous unified polyglot verification runner mirroring CI adversarial gates."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STEP_TIMEOUT_SECS = 600.0
VALID_SUITES = ("all", "python", "rust", "ts")

PYTHON_OFFLINE_TEST_TARGETS: tuple[str, ...] = (
    "tests/properties/",
    "tests/test_testing_contracts.py",
    "tests/test_diff_mutation.py",
    "tests/test_adversarial_judge.py",
    "tests/test_verify_bot_diff_cli.py",
    "tests/test_evals_metamorphic_and_redteam.py",
    "tests/test_oci_safe_push.py",
    "tests/test_coding_harness_mutation.py",
    "tests/test_coding_harness_verifier.py",
    "tests/test_coding_harness_asdd_test_author.py",
    "tests/test_coding_harness_asdd_pipeline.py",
    "tests/test_coding_harness_asdd_cli_tools.py",
    "tests/test_coding_harness_asdd_store.py",
    "tests/test_coding_harness_locked_tests.py",
    "tests/test_coding_harness_hardening.py",
    "tests/test_coding_harness_safety.py",
    "tests/test_verify_polyglot.py",
)

BOT_MUTATION_TARGET_FILES: tuple[str, ...] = (
    "trading_risk_gateway.py",
    "orion_tools/security_guardrails.py",
    "orion_tools/tool_router.py",
    "coding_harness/safety.py",
    "api/portfolio_api.py",
    "compactor/lifecycle_rules.py",
    "compactor/engine.py",
    "reminders/store.py",
    "reminders/timeparse.py",
)

TS_NODE_APPS: tuple[str, ...] = ("orion-activity", "orion-voice")


@dataclass(frozen=True)
class CommandStep:
    """Single deterministic verification command step."""

    name: str
    suite: str
    cmd: tuple[str, ...]
    cwd: Path
    env: dict[str, str] | None = None
    timeout_secs: float = DEFAULT_STEP_TIMEOUT_SECS


@dataclass(frozen=True)
class StepResult:
    """Captured execution outcome for a single command step."""

    name: str
    suite: str
    cmd: list[str]
    cwd: str
    returncode: int
    duration_ms: float
    passed: bool
    timed_out: bool = False
    output_tail: str = ""


@dataclass(frozen=True)
class PolyglotReport:
    """Aggregate report across all executed polyglot verification steps."""

    suite: str
    passed: bool
    total_steps: int
    passed_steps: int
    failed_steps: int
    duration_ms: float
    skip_mutation: bool
    rust_target_dir: str | None
    steps: list[StepResult]

    def to_dict(self) -> dict[str, Any]:
        """Serialize report into a JSON-compatible dictionary."""
        return {
            "suite": self.suite,
            "passed": self.passed,
            "total_steps": self.total_steps,
            "passed_steps": self.passed_steps,
            "failed_steps": self.failed_steps,
            "duration_ms": round(self.duration_ms, 2),
            "skip_mutation": self.skip_mutation,
            "rust_target_dir": self.rust_target_dir,
            "steps": [asdict(step) for step in self.steps],
        }


def _configure_utf8_streams() -> None:
    """Reconfigure stdout and stderr to UTF-8 on Windows to avoid cp1252 errors."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            reconf(encoding="utf-8", errors="replace")


def resolve_rust_target_dir(
    explicit: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    f_drive_exists: bool | None = None,
) -> str | None:
    """Resolve CARGO_TARGET_DIR from explicit flag, environment, or F:\\ fallback."""
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()

    env_map = environ if environ is not None else os.environ
    env_val = env_map.get("CARGO_TARGET_DIR", "").strip()
    if env_val:
        return env_val

    has_f_drive = os.path.exists("F:\\") if f_drive_exists is None else f_drive_exists
    if has_f_drive:
        return r"F:\rust-target"
    return None


def resolve_executable(tool: str) -> str:
    """Resolve executable path safely across POSIX and Windows .cmd shims."""
    direct = shutil.which(tool)
    if direct:
        return direct
    if sys.platform.startswith("win"):
        for ext in (".cmd", ".exe", ".bat"):
            candidate = shutil.which(f"{tool}{ext}")
            if candidate:
                return candidate
    return tool


def _build_python_steps(
    *,
    repo_root: Path,
    python_executable: str,
    skip_mutation: bool,
    step_timeout_secs: float,
) -> list[CommandStep]:
    """Build deterministic Python offline test and diff-mutation steps."""
    steps = [
        CommandStep(
            name="python:pytest-offline",
            suite="python",
            cmd=(python_executable, "-m", "pytest", "--disable-socket", "-q", *PYTHON_OFFLINE_TEST_TARGETS),
            cwd=repo_root,
            timeout_secs=step_timeout_secs,
        )
    ]
    if not skip_mutation:
        steps.append(
            CommandStep(
                name="python:verify-bot-diff",
                suite="python",
                cmd=(
                    python_executable,
                    "scripts/verify_bot_diff.py",
                    "--mode",
                    "full",
                    "--offline",
                    "--files",
                    *BOT_MUTATION_TARGET_FILES,
                ),
                cwd=repo_root,
                timeout_secs=step_timeout_secs,
            )
        )
    return steps


def _build_rust_steps(
    *,
    repo_root: Path,
    rust_target_dir: str | None,
    step_timeout_secs: float,
) -> list[CommandStep]:
    """Build Rust GPUI workspace verification step."""
    powershell_exe = resolve_executable("powershell")
    env = {"CARGO_TARGET_DIR": rust_target_dir} if rust_target_dir else None
    return [
        CommandStep(
            name="rust:check-all",
            suite="rust",
            cmd=(
                powershell_exe,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                r".\scripts\check-all.ps1",
            ),
            cwd=repo_root / "clients" / "orion-gpui",
            env=env,
            timeout_secs=step_timeout_secs,
        )
    ]


def _build_ts_steps(
    *,
    repo_root: Path,
    step_timeout_secs: float,
) -> list[CommandStep]:
    """Build TypeScript gateway and web app verification steps."""
    pnpm_exe = resolve_executable("pnpm")
    npm_exe = resolve_executable("npm")
    gateway_dir = repo_root / "apps" / "orion-gateway"

    steps: list[CommandStep] = [
        CommandStep(
            name="ts:orion-gateway:lint",
            suite="ts",
            cmd=(pnpm_exe, "run", "lint"),
            cwd=gateway_dir,
            timeout_secs=step_timeout_secs,
        ),
        CommandStep(
            name="ts:orion-gateway:test",
            suite="ts",
            cmd=(pnpm_exe, "test"),
            cwd=gateway_dir,
            timeout_secs=step_timeout_secs,
        ),
    ]

    for app in TS_NODE_APPS:
        app_dir = repo_root / "apps" / app
        for script_name, args in (
            ("typecheck", ("run", "typecheck")),
            ("lint", ("run", "lint")),
            ("lint:eslint", ("run", "lint:eslint")),
            ("audit:knip", ("run", "audit:knip")),
            ("test", ("test",)),
        ):
            steps.append(
                CommandStep(
                    name=f"ts:{app}:{script_name}",
                    suite="ts",
                    cmd=(npm_exe, *args),
                    cwd=app_dir,
                    timeout_secs=step_timeout_secs,
                )
            )
    return steps


def build_steps(
    suite: str = "all",
    *,
    skip_mutation: bool = False,
    repo_root: Path = REPO_ROOT,
    python_executable: str = sys.executable,
    rust_target_dir: str | None = None,
    step_timeout_secs: float = DEFAULT_STEP_TIMEOUT_SECS,
) -> list[CommandStep]:
    """Build ordered verification steps for the requested suite."""
    if suite not in VALID_SUITES:
        raise ValueError(f"Unsupported suite {suite!r}; expected one of {VALID_SUITES}")

    resolved_root = Path(repo_root).resolve()
    resolved_target = resolve_rust_target_dir(rust_target_dir)
    steps: list[CommandStep] = []

    if suite in {"all", "python"}:
        steps.extend(
            _build_python_steps(
                repo_root=resolved_root,
                python_executable=python_executable,
                skip_mutation=skip_mutation,
                step_timeout_secs=step_timeout_secs,
            )
        )
    if suite in {"all", "rust"}:
        steps.extend(
            _build_rust_steps(
                repo_root=resolved_root,
                rust_target_dir=resolved_target,
                step_timeout_secs=step_timeout_secs,
            )
        )
    if suite in {"all", "ts"}:
        steps.extend(
            _build_ts_steps(
                repo_root=resolved_root,
                step_timeout_secs=step_timeout_secs,
            )
        )
    return steps


def _tail_text(stdout: str | bytes | None, stderr: str | bytes | None, max_chars: int = 1200) -> str:
    """Combine and truncate command output to a readable UTF-8 tail."""
    parts: list[str] = []
    for chunk in (stdout, stderr):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode("utf-8", errors="replace"))
        elif isinstance(chunk, str):
            parts.append(chunk)
    combined = "\n".join(part for part in parts if part).strip()
    if len(combined) <= max_chars:
        return combined
    return combined[-max_chars:]


def run_step(step: CommandStep) -> StepResult:
    """Execute one verification step synchronously with timeout protection."""
    env = os.environ.copy()
    if step.env:
        env.update(step.env)

    started = time.perf_counter()
    try:
        proc = subprocess.run(
            list(step.cmd),
            cwd=str(step.cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=step.timeout_secs,
            check=False,
            shell=False,
        )
        duration_ms = (time.perf_counter() - started) * 1000.0
        return StepResult(
            name=step.name,
            suite=step.suite,
            cmd=list(step.cmd),
            cwd=str(step.cwd),
            returncode=proc.returncode,
            duration_ms=round(duration_ms, 2),
            passed=proc.returncode == 0,
            timed_out=False,
            output_tail=_tail_text(proc.stdout, proc.stderr),
        )
    except subprocess.TimeoutExpired as exc:
        duration_ms = (time.perf_counter() - started) * 1000.0
        tail = _tail_text(exc.stdout, exc.stderr)
        timeout_msg = f"Timed out after {step.timeout_secs:.1f}s"
        combined_tail = f"{timeout_msg}\n{tail}".strip() if tail else timeout_msg
        return StepResult(
            name=step.name,
            suite=step.suite,
            cmd=list(step.cmd),
            cwd=str(step.cwd),
            returncode=124,
            duration_ms=round(duration_ms, 2),
            passed=False,
            timed_out=True,
            output_tail=combined_tail,
        )
    except OSError as exc:
        duration_ms = (time.perf_counter() - started) * 1000.0
        return StepResult(
            name=step.name,
            suite=step.suite,
            cmd=list(step.cmd),
            cwd=str(step.cwd),
            returncode=127,
            duration_ms=round(duration_ms, 2),
            passed=False,
            timed_out=False,
            output_tail=str(exc),
        )


def run_polyglot(
    steps: Sequence[CommandStep],
    *,
    suite: str = "all",
    skip_mutation: bool = False,
    rust_target_dir: str | None = None,
) -> PolyglotReport:
    """Run all planned verification steps sequentially and aggregate results."""
    started = time.perf_counter()
    results = [run_step(step) for step in steps]
    total_ms = (time.perf_counter() - started) * 1000.0
    passed_count = sum(1 for item in results if item.passed)
    failed_count = len(results) - passed_count
    all_passed = len(results) == len(steps) and failed_count == 0
    return PolyglotReport(
        suite=suite,
        passed=all_passed,
        total_steps=len(results),
        passed_steps=passed_count,
        failed_steps=failed_count,
        duration_ms=round(total_ms, 2),
        skip_mutation=skip_mutation,
        rust_target_dir=rust_target_dir,
        steps=results,
    )


def print_summary(report: PolyglotReport) -> None:
    """Print a concise UTF-8 summary table of executed verification steps."""
    status_label = "PASS" if report.passed else "FAIL"
    print(
        f"[{status_label}] suite={report.suite} "
        f"steps={report.passed_steps}/{report.total_steps} "
        f"duration={report.duration_ms / 1000.0:.2f}s"
    )
    if not report.steps:
        return

    name_width = max(len("Step"), *(len(step.name) for step in report.steps))
    print(f"{'Step'.ljust(name_width)} | {'Status':6} | {'RC':>3} | {'Time(s)':>8}")
    print(f"{'-' * name_width}-+-{'-' * 6}-+-{'-' * 3}-+-{'-' * 8}")
    for step in report.steps:
        mark = "TIMEOUT" if step.timed_out else ("PASS" if step.passed else "FAIL")
        print(f"{step.name.ljust(name_width)} | {mark:<6} | {step.returncode:>3} | {step.duration_ms / 1000.0:>8.2f}")
        if not step.passed and step.output_tail:
            print(f"  [output] {step.output_tail}")


def _build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(description="OrionXn unified polyglot verification runner.")
    parser.add_argument("--suite", choices=VALID_SUITES, default="all")
    parser.add_argument("--skip-mutation", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--rust-target-dir", default=None)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--step-timeout", type=float, default=DEFAULT_STEP_TIMEOUT_SECS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning 0 if and only if all executed steps succeeded."""
    _configure_utf8_streams()
    args = _build_parser().parse_args(argv)
    resolved_target = resolve_rust_target_dir(args.rust_target_dir)
    steps = build_steps(
        suite=args.suite,
        skip_mutation=args.skip_mutation,
        repo_root=args.repo_root,
        rust_target_dir=resolved_target,
        step_timeout_secs=args.step_timeout,
    )
    report = run_polyglot(
        steps,
        suite=args.suite,
        skip_mutation=args.skip_mutation,
        rust_target_dir=resolved_target,
    )
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    print_summary(report)
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
