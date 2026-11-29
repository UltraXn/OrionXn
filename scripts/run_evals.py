#!/usr/bin/env python3
"""OrionXn Evaluation Runner for Promptfoo.

Executes modular promptfoo test suites (tool_routing, security, slop, red_team, metamorphic,
and opt-in live_red_team) using the local virtual environment Python interpreter,
with multi-trial pass@k / pass^k aggregation.

Usage:
    python scripts/run_evals.py [--suite {tool_routing,security,slop,red_team,metamorphic,live_red_team,all}]
                                [--include-live] [--trials K] [--min-pass-pow-k 1.0] [--judge-provider NAME] [--view]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parent.parent
EVALS_DIR = REPO_ROOT / "evals"
SUITES_DIR = EVALS_DIR / "suites"

# Resolve venv python
if os.name == "nt":
    VENV_PYTHON = REPO_ROOT / ".venv" / "Scripts" / "python.exe"
else:
    VENV_PYTHON = REPO_ROOT / ".venv" / "bin" / "python"

if not VENV_PYTHON.exists():
    VENV_PYTHON = Path(sys.executable)

SUITE_MAP = {
    "tool_routing": SUITES_DIR / "tool_routing.yaml",
    "security": SUITES_DIR / "security_guardrails.yaml",
    "slop": SUITES_DIR / "no_ai_slop.yaml",
    "red_team": SUITES_DIR / "red_team_adversarial.yaml",
    "metamorphic": SUITES_DIR / "metamorphic_routing.yaml",
}

LIVE_SUITE_MAP = {
    "live_red_team": SUITES_DIR / "live_red_team_llm.yaml",
}


def aggregate_trial_results(trial_case_outcomes: Sequence[dict[str, bool]]) -> dict[str, Any]:
    """Compute per-case and suite-level pass@k and pass^k metrics across K trials."""
    if not trial_case_outcomes:
        return {
            "trials": 0,
            "per_case": {},
            "suite_pass_at_k": 1.0,
            "suite_pass_pow_k": 1.0,
        }

    all_cases: list[str] = []
    seen: set[str] = set()
    for trial in trial_case_outcomes:
        for case_id in trial:
            if case_id not in seen:
                seen.add(case_id)
                all_cases.append(case_id)

    if not all_cases:
        return {
            "trials": len(trial_case_outcomes),
            "per_case": {},
            "suite_pass_at_k": 1.0,
            "suite_pass_pow_k": 1.0,
        }

    per_case: dict[str, dict[str, Any]] = {}
    for case_id in all_cases:
        outcomes = [bool(trial.get(case_id, False)) for trial in trial_case_outcomes]
        pass_at_k = 1.0 if any(outcomes) else 0.0
        pass_pow_k = 1.0 if all(outcomes) else 0.0
        pass_rate = sum(1 for ok in outcomes if ok) / len(outcomes)
        per_case[case_id] = {
            "outcomes": outcomes,
            "pass_at_k": pass_at_k,
            "pass_pow_k": pass_pow_k,
            "pass_rate": pass_rate,
        }

    n_cases = len(per_case)
    suite_pass_at_k = sum(v["pass_at_k"] for v in per_case.values()) / n_cases
    suite_pass_pow_k = sum(v["pass_pow_k"] for v in per_case.values()) / n_cases
    return {
        "trials": len(trial_case_outcomes),
        "per_case": per_case,
        "suite_pass_at_k": suite_pass_at_k,
        "suite_pass_pow_k": suite_pass_pow_k,
    }


def _parse_promptfoo_output(output_path: Path) -> dict[str, bool]:
    raw = json.loads(output_path.read_text(encoding="utf-8"))
    results_container = raw.get("results", {})
    if isinstance(results_container, dict):
        items = results_container.get("results", []) or []
    elif isinstance(results_container, list):
        items = results_container
    else:
        items = []

    outcomes: dict[str, bool] = {}
    for idx, r in enumerate(items):
        if not isinstance(r, dict):
            continue
        test_idx = r.get("testIdx", idx)
        desc = (r.get("testCase") or {}).get("description") or f"case_{idx}"
        key = f"{test_idx}:{desc}"
        outcomes[key] = bool(r.get("success", False))
    return outcomes


def run_suite(
    suite_path: Path,
    trials: int = 1,
    judge_provider: str | None = None,
) -> tuple[bool, dict[str, Any]]:
    env = os.environ.copy()
    env["PROMPTFOO_PYTHON"] = str(VENV_PYTHON)
    env["PROMPTFOO_DISABLE_TELEMETRY"] = "true"
    if judge_provider:
        env["ORION_JUDGE_PROVIDER"] = judge_provider

    trial_outcomes: list[dict[str, bool]] = []
    for trial_num in range(1, trials + 1):
        with tempfile.TemporaryDirectory(prefix="orion_eval_") as tmp_dir:
            output_file = Path(tmp_dir) / f"trial_{trial_num}.json"
            cmd = ["promptfoo", "eval", "-c", str(suite_path), "--no-cache", "--output", str(output_file)]
            print("\n================================================================================")
            print(f"🚀 Running Eval Suite: {suite_path.name} (trial {trial_num}/{trials})")
            print(f"   Interpreter: {VENV_PYTHON}")
            print("================================================================================")

            res = subprocess.run(cmd, env=env, cwd=str(REPO_ROOT), shell=(os.name == "nt"))
            # Promptfoo v3 exits 0 on full pass and 100 when assertions fail (still writing output JSON)
            if res.returncode not in (0, 100) or not output_file.is_file():
                return False, {
                    "trials": trial_num,
                    "error": f"promptfoo exited with code {res.returncode}",
                    "suite_pass_at_k": 0.0,
                    "suite_pass_pow_k": 0.0,
                }
            try:
                parsed = _parse_promptfoo_output(output_file)
            except Exception as exc:
                return False, {
                    "trials": trial_num,
                    "error": f"Failed parsing promptfoo JSON: {exc}",
                    "suite_pass_at_k": 0.0,
                    "suite_pass_pow_k": 0.0,
                }
            trial_outcomes.append(parsed)

    summary = aggregate_trial_results(trial_outcomes)
    return True, summary


def main() -> int:
    parser = argparse.ArgumentParser(description="OrionXn Promptfoo Evals Runner")
    parser.add_argument(
        "--suite",
        choices=[*SUITE_MAP.keys(), *LIVE_SUITE_MAP.keys(), "all"],
        default="all",
        help="Specific suite to evaluate (default: all offline suites)",
    )
    parser.add_argument(
        "--include-live",
        action="store_true",
        help="Include opt-in live LLM evaluation suites (live_red_team)",
    )
    parser.add_argument(
        "--trials",
        type=int,
        default=1,
        help="Number of repeated trials per suite to compute pass@k and pass^k (default: 1)",
    )
    parser.add_argument(
        "--min-pass-pow-k",
        type=float,
        default=1.0,
        help="Minimum required suite pass^k threshold (default: 1.0)",
    )
    parser.add_argument(
        "--judge-provider",
        type=str,
        default=None,
        help="Override judge provider name for live LLM grading",
    )
    parser.add_argument("--view", action="store_true", help="Launch promptfoo web viewer after evaluation")
    args = parser.parse_args()

    if args.trials < 1:
        print("❌ --trials must be >= 1", file=sys.stderr)
        return 2

    if args.suite == "live_red_team" and not args.include_live:
        print("❌ live_red_team is opt-in; pass --include-live to execute live LLM evals.", file=sys.stderr)
        return 2

    if args.suite == "all":
        active_map: dict[str, Path] = dict(SUITE_MAP)
        if args.include_live:
            active_map.update(LIVE_SUITE_MAP)
    elif args.suite in LIVE_SUITE_MAP:
        active_map = {args.suite: LIVE_SUITE_MAP[args.suite]}
    else:
        active_map = {args.suite: SUITE_MAP[args.suite]}

    overall_failures = 0
    summaries: dict[str, dict[str, Any]] = {}
    suite_passed: dict[str, bool] = {}

    for name, suite_path in active_map.items():
        ok, summary = run_suite(suite_path, trials=args.trials, judge_provider=args.judge_provider)
        summaries[name] = summary
        passed = ok and summary["suite_pass_pow_k"] >= args.min_pass_pow_k
        suite_passed[name] = passed
        if not passed:
            overall_failures += 1

    print("\n" + "=" * 80)
    print("📊 OrionXn Promptfoo Evaluation Summary")
    print("=" * 80)
    for name, success in suite_passed.items():
        s = summaries[name]
        p_at_k = s.get("suite_pass_at_k", 0.0)
        p_pow_k = s.get("suite_pass_pow_k", 0.0)
        status = (
            f"✅ PASS (pass@k={p_at_k:.2f}, pass^k={p_pow_k:.2f})"
            if success
            else f"❌ FAIL (pass@k={p_at_k:.2f}, pass^k={p_pow_k:.2f})"
        )
        print(f"  • {name:<20}: {status}")
    print("=" * 80)

    if args.view:
        print("\n🌐 Launching Promptfoo Web Viewer...")
        subprocess.run(["promptfoo", "view"], cwd=str(REPO_ROOT), shell=(os.name == "nt"))

    return 0 if overall_failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
