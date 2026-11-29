"""Unified Bot Verification CLI (Plane A fast gate, Plane B adversarial judge, Plane C diff mutation)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from reviewer.ai.backends import OmniRouteBackend
from reviewer.ai.diff import parse_diff
from reviewer.ai.runner import get_local_diff
from reviewer.testing import (
    BotVerificationReport,
    DiffMutationReport,
    JudgeVerdict,
    discover_bot_tests_by_file,
    extract_changed_lines,
    parse_line_ranges,
    run_adversarial_pipeline,
    run_diff_mutation,
)


def _configure_utf8_streams() -> None:
    """Reconfigure stdout/stderr to UTF-8 on Windows to avoid cp1252 encoding errors."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            reconf(encoding="utf-8", errors="replace")


def _normalize_target_path(raw: str, repo_root: Path) -> str:
    candidate = Path(raw.strip())
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(repo_root).as_posix()
        except ValueError:
            return candidate.as_posix()
    posix = raw.strip().replace("\\", "/")
    while posix.startswith("./"):
        posix = posix[2:]
    return posix


def _tail_output(stdout_bytes: bytes, stderr_bytes: bytes, max_chars: int = 800) -> str:
    combined = (
        stdout_bytes.decode("utf-8", errors="replace") + "\n" + stderr_bytes.decode("utf-8", errors="replace")
    ).strip()
    if len(combined) <= max_chars:
        return combined
    return combined[-max_chars:]


async def _run_async_cmd(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    timeout_secs: float = 120.0,
) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_secs)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, f"Command timed out after {timeout_secs:.0f}s: {' '.join(argv)}"
    return proc.returncode or 0, _tail_output(stdout_b, stderr_b)


def _is_test_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm.endswith(".py"):
        return False
    parts = Path(norm).parts
    if not parts:
        return False
    if parts[0] == "tests" or "tests" in parts[:-1]:
        return True
    name = parts[-1]
    return name == "conftest.py" or name.endswith("_test.py") or (len(parts) == 1 and name.startswith("test_"))


def _prepare_verification_inputs(
    repo_root: Path,
    base: str | None,
    files: Sequence[str] | None,
    lines: Sequence[str] | None,
) -> tuple[
    Path,
    str,
    dict[str, set[int]],
    list[str],
    bool,
    bool,
    list[str],
    list[str],
    list[str],
]:
    root = Path(repo_root).resolve()
    effective_base = None if base in (None, "", "HEAD") else base
    diff_text = get_local_diff(base=effective_base, repo_root=root)

    line_ranges = parse_line_ranges(lines or [])
    explicit_files = [_normalize_target_path(f, root) for f in (files or []) if f.strip()]

    if explicit_files:
        target_files = list(dict.fromkeys(explicit_files))
        full_file = True
        scope_files = list(target_files)
    elif line_ranges:
        target_files = list(line_ranges.keys())
        full_file = False
        scope_files = list(target_files)
    else:
        changed_map = extract_changed_lines(diff_text)
        target_files = list(changed_map.keys())
        full_file = False
        diff_py_files = [
            _normalize_target_path(fd.new_path, root)
            for fd in parse_diff(diff_text)
            if fd.status != "deleted" and not fd.is_binary and fd.new_path and fd.new_path.endswith(".py")
        ]
        scope_files = list(dict.fromkeys([*target_files, *diff_py_files]))

    existing_py_files = [rel for rel in scope_files if rel.endswith(".py") and (root / rel).is_file()]
    source_targets = [rel for rel in existing_py_files if not _is_test_path(rel)]
    tests_map = discover_bot_tests_by_file(root, source_targets) if source_targets else {}
    discovered_tests: list[str] = []
    seen_tests: set[str] = set()
    for rel in source_targets:
        for test_path in tests_map.get(rel, []):
            if test_path not in seen_tests and (root / test_path).is_file():
                seen_tests.add(test_path)
                discovered_tests.append(test_path)
    for rel in existing_py_files:
        if _is_test_path(rel) and Path(rel).name.startswith("test_") and rel not in seen_tests:
            seen_tests.add(rel)
            discovered_tests.append(rel)

    use_explicit_targets = bool(explicit_files or line_ranges)
    return (
        root,
        diff_text,
        line_ranges,
        target_files,
        full_file,
        use_explicit_targets,
        existing_py_files,
        source_targets,
        discovered_tests,
    )


def _read_source_contents(root: Path, source_targets: Sequence[str]) -> dict[str, str]:
    return {
        rel: (root / rel).read_text(encoding="utf-8", errors="replace")
        for rel in source_targets
        if (root / rel).is_file()
    }


async def execute_verification(
    *,
    repo_root: Path = REPO_ROOT,
    mode: str = "fast",
    base: str | None = "HEAD",
    files: Sequence[str] | None = None,
    lines: Sequence[str] | None = None,
    objective: str = "",
    min_mutation_score: float = 0.80,
    max_mutants: int = 40,
    max_workers: int = 8,
    critic_provider: str = "omniroute",
    judge_provider: str = "claude",
    offline: bool = False,
    strict_static: bool = False,
) -> BotVerificationReport:
    """Execute Plane A (fast), Plane C (diff mutation), and Plane B (adversarial judge)."""
    started = time.perf_counter()
    (
        root,
        diff_text,
        line_ranges,
        target_files,
        full_file,
        use_explicit_targets,
        existing_py_files,
        source_targets,
        discovered_tests,
    ) = await asyncio.to_thread(_prepare_verification_inputs, repo_root, base, files, lines)
    blocking_reasons: list[str] = []

    fast_coros: list[tuple[str, Any]] = []
    if existing_py_files:
        fast_coros.append(
            (
                "ruff",
                _run_async_cmd(
                    [sys.executable, "-m", "ruff", "check", *existing_py_files],
                    cwd=root,
                ),
            )
        )
    if discovered_tests:
        test_env = os.environ.copy()
        test_env["HYPOTHESIS_PROFILE"] = "ci"
        test_env["PYTHONIOENCODING"] = "utf-8"
        test_env["PYTHONUTF8"] = "1"
        if len(discovered_tests) == 1:
            fast_coros.append(
                (
                    "pytest",
                    _run_async_cmd(
                        [
                            sys.executable,
                            "-m",
                            "pytest",
                            "--disable-socket",
                            "-p",
                            "no:cacheprovider",
                            "-p",
                            "no:cov",
                            "-q",
                            discovered_tests[0],
                        ],
                        cwd=root,
                        env=test_env,
                        timeout_secs=120.0,
                    ),
                )
            )
        else:
            pytest_sem = asyncio.Semaphore(min(6, max(1, max_workers)))
            ordered_tests = sorted(
                discovered_tests,
                key=lambda f: (0 if ("mutation" in f or "verifier" in f or "test_author" in f) else 1, f),
            )

            async def _run_one_test(test_file: str) -> tuple[int, str]:
                async with pytest_sem:
                    return await _run_async_cmd(
                        [
                            sys.executable,
                            "-m",
                            "pytest",
                            "--disable-socket",
                            "-p",
                            "no:cacheprovider",
                            "-p",
                            "no:cov",
                            "-q",
                            test_file,
                        ],
                        cwd=root,
                        env=test_env,
                        timeout_secs=120.0,
                    )

            for test_file in ordered_tests:
                fast_coros.append((f"pytest:{test_file}", _run_one_test(test_file)))

    if fast_coros:
        fast_results = await asyncio.gather(*(coro for _, coro in fast_coros))
        for (kind, _), (rc, out) in zip(fast_coros, fast_results):
            if rc != 0:
                label = "ruff check failed" if kind == "ruff" else "pytest fast gate failed"
                blocking_reasons.append(f"{label} (rc={rc}): {out}")
        if blocking_reasons:
            return BotVerificationReport(
                mode="full" if mode == "full" else "fast",
                passed=False,
                fast_gate_ok=False,
                mutation_report=None,
                judge_verdicts=[],
                blocking_reasons=blocking_reasons,
                duration_ms=(time.perf_counter() - started) * 1000.0,
            )

    if mode != "full":
        return BotVerificationReport(
            mode="fast",
            passed=True,
            fast_gate_ok=True,
            mutation_report=None,
            judge_verdicts=[],
            blocking_reasons=[],
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )

    mutation_report: DiffMutationReport = await run_diff_mutation(
        root,
        diff_text=diff_text,
        target_files=target_files if use_explicit_targets else None,
        line_ranges=line_ranges or None,
        full_file=full_file,
        max_mutants=max_mutants,
        threshold=min_mutation_score,
        timeout_per_mutant=20.0,
        max_workers=max_workers,
        python_executable=sys.executable,
        skip_baseline_check=bool(discovered_tests),
    )
    if not mutation_report.passed:
        blocking_reasons.append(
            f"Diff mutation gate failed: score={mutation_report.score:.2f} < {mutation_report.threshold:.2f} "
            f"(killed={mutation_report.killed}, survived={mutation_report.survived}, "
            f"timed_out={mutation_report.timed_out})"
        )

    judge_verdicts: list[JudgeVerdict] = []
    if not offline and source_targets:
        file_contents = await asyncio.to_thread(_read_source_contents, root, source_targets)
        if file_contents:
            critic_backend = OmniRouteBackend(
                forced_provider=critic_provider,
                strict_provider=True,
                max_tokens=8192,
            )
            judge_backend = OmniRouteBackend(
                forced_provider=judge_provider,
                strict_provider=True,
                max_tokens=8192,
            )
            judge_verdicts, judge_blockers = await run_adversarial_pipeline(
                root,
                diff_text=diff_text,
                objective=objective,
                file_contents=file_contents,
                critic_backend=critic_backend,
                judge_backend=judge_backend,
                strict_static=strict_static,
            )
            blocking_reasons.extend(judge_blockers)

    passed = len(blocking_reasons) == 0
    return BotVerificationReport(
        mode="full",
        passed=passed,
        fast_gate_ok=True,
        mutation_report=mutation_report,
        judge_verdicts=judge_verdicts,
        blocking_reasons=blocking_reasons,
        duration_ms=(time.perf_counter() - started) * 1000.0,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="OrionXn unified bot diff verification gate.")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--mode", choices=["fast", "full"], default="fast")
    parser.add_argument("--base", default="HEAD")
    parser.add_argument("--files", nargs="*", default=None)
    parser.add_argument("--lines", nargs="*", default=None)
    parser.add_argument("--objective", default="")
    parser.add_argument("--min-mutation-score", type=float, default=0.80)
    parser.add_argument("--max-mutants", type=int, default=40)
    parser.add_argument("--max-workers", type=int, default=8)
    parser.add_argument("--critic-provider", default="omniroute")
    parser.add_argument("--judge-provider", default="claude")
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--strict-static", action="store_true")
    return parser


def _print_summary(report: BotVerificationReport) -> None:
    status = "PASS" if report.passed else "FAIL"
    parts = [
        f"[{status}] mode={report.mode}",
        f"fast_gate_ok={report.fast_gate_ok}",
        f"duration_ms={report.duration_ms:.1f}",
    ]
    if report.mutation_report is not None:
        m = report.mutation_report
        parts.append(
            f"mutation={m.score:.2f} ({m.killed}k/{m.survived}s/{m.timed_out}t/{m.equivalent_skipped}e, "
            f"gate_enforced={m.gate_enforced})"
        )
    if report.judge_verdicts:
        parts.append(f"judge_verdicts={len(report.judge_verdicts)}")
    print(" | ".join(parts))
    for reason in report.blocking_reasons:
        print(f"BLOCKER: {reason}")


def main(argv: Sequence[str] | None = None) -> int:
    _configure_utf8_streams()
    args = _build_parser().parse_args(argv)
    report = asyncio.run(
        execute_verification(
            repo_root=args.repo_root,
            mode=args.mode,
            base=args.base,
            files=args.files,
            lines=args.lines,
            objective=args.objective,
            min_mutation_score=args.min_mutation_score,
            max_mutants=args.max_mutants,
            max_workers=args.max_workers,
            critic_provider=args.critic_provider,
            judge_provider=args.judge_provider,
            offline=args.offline,
            strict_static=args.strict_static,
        )
    )
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    _print_summary(report)
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
