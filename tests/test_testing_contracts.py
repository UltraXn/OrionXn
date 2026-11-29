from __future__ import annotations

import asyncio
import socket

import pytest
import pytest_socket
from hypothesis import settings

from coding_harness.contracts import HarnessConfig, VerificationReport
from reviewer.testing.contracts import (
    AdversarialFinding,
    BotVerificationReport,
    MutantResult,
    MutantSpec,
    compute_mutation_report,
    validate_adversarial_finding,
)


def test_hypothesis_profiles_registered():
    ci = settings.get_profile("ci")
    deep = settings.get_profile("deep")
    mutation = settings.get_profile("mutation")
    assert ci.max_examples == 30 and ci.deadline is None
    assert deep.max_examples == 300 and deep.deadline is None
    assert mutation.max_examples == 5 and mutation.deadline is None
    assert settings.default.max_examples in {5, 30, 300}


def test_win32_socketpair_allows_asyncio_while_socket_stays_blocked():
    asyncio.run(asyncio.sleep(0))
    with pytest.raises(pytest_socket.SocketBlockedError):
        socket.socket()


def test_compute_mutation_report_gate_and_harness_adapter():
    four_survived = [MutantResult(f"m{i}", "a.py", i + 1, "GtE->Gt", "d", "survived", 10.0) for i in range(4)]
    small = compute_mutation_report(four_survived, threshold=0.80, min_mutants_for_gate=5, duration_ms=40.0)
    assert small.gate_enforced is False and small.passed is True and small.score == 0.0

    mixed = [MutantResult(f"k{i}", "a.py", i + 1, "GtE->Gt", "d", "killed", 10.0) for i in range(4)] + [
        MutantResult("s0", "a.py", 10, "Eq->NotEq", "d", "survived", 10.0),
        MutantResult("e0", "a.py", 11, "NumInc", "d", "equivalent_skipped", 0.0),
    ]
    rep = compute_mutation_report(mixed, threshold=0.80, min_mutants_for_gate=5, duration_ms=50.0)
    assert rep.gate_enforced is True and rep.score == 0.8 and rep.passed is True and rep.equivalent_skipped == 1

    harness_rep = rep.to_harness_report()
    assert harness_rep.killed_mutants == 4
    assert harness_rep.survived_mutants == 1
    assert harness_rep.timeout_mutants == 0
    assert harness_rep.score == 0.8
    assert harness_rep.gate_enforced is True
    assert harness_rep.passed is True
    assert harness_rep.threshold == 0.80

    small_harness = small.to_harness_report()
    assert small_harness.gate_enforced is False
    assert small_harness.passed is True
    assert small_harness.threshold == 0.80

    failing = compute_mutation_report(
        [MutantResult(f"s{i}", "a.py", i + 1, "GtE->Gt", "d", "survived", 10.0) for i in range(5)],
        threshold=0.90,
        min_mutants_for_gate=5,
        duration_ms=25.0,
    )
    failing_harness = failing.to_harness_report()
    assert failing_harness.gate_enforced is True
    assert failing_harness.passed is False
    assert failing_harness.threshold == 0.90


def test_harness_config_mutation_and_judge_validation_bounds():
    cfg = HarnessConfig()
    assert cfg.run_mutation_gate is False
    assert cfg.min_mutation_score == 0.80
    assert cfg.min_mutants_for_gate == 5
    assert cfg.run_adversarial_judge is False
    assert cfg.strict_static_judge is False

    ver = VerificationReport(passed=True)
    assert ver.mutation_score is None
    assert ver.adversarial_blocking is False

    assert HarnessConfig(min_mutation_score=0.0, min_mutants_for_gate=1).min_mutation_score == 0.0
    assert HarnessConfig(min_mutation_score=1.0).min_mutation_score == 1.0

    for bad_score in (True, False, -0.01, 1.01, float("nan"), float("inf"), float("-inf"), "0.8"):
        with pytest.raises(ValueError):
            HarnessConfig(min_mutation_score=bad_score)  # type: ignore[arg-type]

    for bad_min_mutants in (0, -1, True, False, 1.5):
        with pytest.raises(ValueError):
            HarnessConfig(min_mutants_for_gate=bad_min_mutants)  # type: ignore[arg-type]


def test_validate_adversarial_finding_rejects_bad_types_bools_nan_or_lines():
    valid = validate_adversarial_finding(
        {
            "id": "adv-1",
            "lens": "logic_edge",
            "file": "trading_risk_gateway.py",
            "line_start": 77,
            "line_end": 80,
            "severity": "critical",
            "confidence": 0.9,
            "title": "NaN bypasses price check",
            "repro_hypothesis": "Pass current_price=float('nan')",
            "why_tests_missed_it": "Only finite floats tested",
        }
    )
    assert isinstance(valid, AdversarialFinding)
    for bad in [
        {"lens": "unknown"},
        {
            "id": "adv-2",
            "lens": "logic_edge",
            "file": "a.py",
            "line_start": True,
            "line_end": 5,
            "severity": "major",
            "confidence": 0.8,
            "title": "t",
            "repro_hypothesis": "h",
            "why_tests_missed_it": "w",
        },
        {
            "id": "adv-3",
            "lens": "logic_edge",
            "file": "a.py",
            "line_start": 10,
            "line_end": 5,
            "severity": "major",
            "confidence": float("nan"),
            "title": "t",
            "repro_hypothesis": "h",
            "why_tests_missed_it": "w",
        },
    ]:
        with pytest.raises(ValueError):
            validate_adversarial_finding(bad)


def test_bot_verification_report_to_dict_serializable():
    spec = MutantSpec("m1", "mod", "mod.py", 1, "GtE->Gt", "desc", "x = 1")
    assert spec.module_name == "mod"
    report = BotVerificationReport(
        mode="fast",
        passed=True,
        fast_gate_ok=True,
        mutation_report=None,
        judge_verdicts=[],
        blocking_reasons=[],
        duration_ms=12.5,
    )
    assert report.to_dict()["passed"] is True
