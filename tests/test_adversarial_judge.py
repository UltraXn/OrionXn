from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from reviewer.ai.backends import FakeBackend, OmniRouteBackend
from reviewer.testing.adversarial_judge import (
    deduplicate_findings,
    run_adversarial_critics,
    run_adversarial_pipeline,
    run_skeptical_judge,
    validate_repro_test_ast,
    verify_with_red_test,
)
from reviewer.testing.contracts import AdversarialFinding, JudgeVerdict


def test_validate_repro_ast_enforces_strict_allowlist():
    ok, reasons = validate_repro_test_ast("import math\ndef test_ok():\n    assert math.isfinite(1.0)\n")
    assert ok is True and reasons == []

    ok_open_r, reasons_r = validate_repro_test_ast(
        "def test_read():\n    with open('data.txt', 'r') as fh:\n        return fh.read()\n"
    )
    assert ok_open_r is True and reasons_r == []

    for bad in [
        "import subprocess\ndef test_x(): subprocess.run(['ls'])\n",
        "from os import system\ndef test_x(): system('whoami')\n",
        "import importlib\ndef test_x(): importlib.import_module('os')\n",
        "import ctypes\ndef test_x(): pass\n",
        "import orion_bridge\ndef test_x(): assert True\n",
        "import socket\ndef test_x(): pass\n",
        "import urllib.request\ndef test_x(): pass\n",
        "import requests\ndef test_x(): pass\n",
        "import httpx\ndef test_x(): pass\n",
        "import aiohttp\ndef test_x(): pass\n",
        "from pathlib import Path\ndef test_x(): Path('evil.txt').write_text('x')\n",
        "def test_x(): eval('1+1')\n",
        "def test_x(): getattr(object, '__subclasses__')()\n",
        "def test_x(): return (1).__class__.__subclasses__()\n",
        "def test_x(): open('C:/evil.txt', mode='w').write('x')\n",
        "def test_x(:\n",
    ]:
        ok_bad, bad_reasons = validate_repro_test_ast(bad)
        assert ok_bad is False and len(bad_reasons) >= 1, f"Expected AST rejection for: {bad!r}"


@pytest.mark.asyncio
async def test_skeptical_judge_strips_think_and_marks_errors_unverified():
    finding = AdversarialFinding(
        id="adv-err",
        lens="logic_edge",
        file="demo.py",
        line_start=1,
        line_end=2,
        severity="critical",
        confidence=0.95,
        title="Claim",
        repro_hypothesis="Call f(0)",
        why_tests_missed_it="Not tested",
    )
    status_bad, _ = await run_skeptical_judge(finding, "def f(x): return x\n", FakeBackend(["not-json{{{"]))
    assert status_bad == "unverified"

    status_think, reason_think = await run_skeptical_judge(
        finding,
        "def f(x): return x\n",
        FakeBackend(['<think>reasoning</think>\n```json\n{"status": "refuted", "reason": "Safe"}\n```']),
    )
    assert status_think == "refuted" and reason_think == "Safe"


@pytest.mark.asyncio
async def test_verify_with_red_test_downgrades_test_authoring_errors_to_confirmed_static(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    (tmp_path / "seeded_mod.py").write_text("def is_adult(age: int) -> bool:\n    return age >= 18\n", encoding="utf-8")
    finding = AdversarialFinding(
        id="adv-hallucinated",
        lens="logic_edge",
        file="seeded_mod.py",
        line_start=1,
        line_end=2,
        severity="major",
        confidence=0.8,
        title="Broken reproducer test",
        repro_hypothesis="Calls nonexistent helper",
        why_tests_missed_it="Hallucination",
    )

    cases = [
        (
            "from seeded_mod import nonexistent_symbol\ndef test_repro():\n    assert nonexistent_symbol(18) is True\n",
            "ImportError: cannot import name 'nonexistent_symbol' from 'seeded_mod'",
        ),
        (
            "from seeded_mod import is_adult\ndef test_repro():\n    assert unknown_var == 1\n",
            "test_repro_adv_hallucinated.py:3: NameError: name 'unknown_var' is not defined",
        ),
        (
            "from seeded_mod import is_adult\ndef test_repro(missing_fixture):\n    assert is_adult(18) is True\n",
            "fixture 'missing_fixture' not found",
        ),
    ]
    for code, simulated_err in cases:
        fake_proc = MagicMock()
        fake_proc.returncode = 1
        fake_proc.communicate = AsyncMock(return_value=(simulated_err.encode("utf-8"), b""))
        monkeypatch.setattr(
            "reviewer.testing.adversarial_judge.asyncio.create_subprocess_exec",
            AsyncMock(return_value=fake_proc),
        )
        judge = FakeBackend([json.dumps({"test_code": code})])
        verdict = await verify_with_red_test(finding, tmp_path, judge)
        assert verdict.status == "confirmed_static", f"Expected confirmed_static for {code!r}, got {verdict}"


@pytest.mark.asyncio
async def test_verify_with_red_test_async_repro_runs_on_win32_with_disable_socket(tmp_path: Path):
    (tmp_path / "async_mod.py").write_text(
        "async def check_limit(val: int) -> bool:\n    return val > 10\n",
        encoding="utf-8",
    )
    finding = AdversarialFinding(
        id="adv-async",
        lens="logic_edge",
        file="async_mod.py",
        line_start=1,
        line_end=2,
        severity="critical",
        confidence=0.9,
        title="Off-by-one in async check_limit",
        repro_hypothesis="await check_limit(10) returns False",
        why_tests_missed_it="Missing boundary 10",
    )
    judge = FakeBackend(
        [
            json.dumps(
                {
                    "test_code": (
                        "from async_mod import check_limit\n"
                        "async def test_repro_async_limit():\n"
                        "    assert await check_limit(10) is True\n"
                    )
                }
            )
        ]
    )
    verdict = await verify_with_red_test(finding, tmp_path, judge)
    assert verdict.status == "proven", verdict.pytest_output


@pytest.mark.asyncio
async def test_calibration_proves_seeded_bug_and_rejects_false_positives(tmp_path: Path):
    buggy = tmp_path / "seeded_mod.py"
    buggy.write_text("def is_adult(age: int) -> bool:\n    return age > 18\n", encoding="utf-8")

    real_bug = {
        "id": "adv-real",
        "lens": "logic_edge",
        "file": "seeded_mod.py",
        "line_start": 2,
        "line_end": 2,
        "severity": "critical",
        "confidence": 0.95,
        "title": "Off-by-one rejects age 18",
        "repro_hypothesis": "is_adult(18) returns False instead of True",
        "why_tests_missed_it": "No boundary test at 18",
    }
    fp_refuted = {
        "id": "adv-fp-1",
        "lens": "security_invariant",
        "file": "seeded_mod.py",
        "line_start": 1,
        "line_end": 2,
        "severity": "major",
        "confidence": 0.6,
        "title": "Imaginary SQL injection",
        "repro_hypothesis": "None",
        "why_tests_missed_it": "None",
    }
    fp_unproven = {
        "id": "adv-fp-2",
        "lens": "logic_edge",
        "file": "seeded_mod.py",
        "line_start": 2,
        "line_end": 2,
        "severity": "major",
        "confidence": 0.7,
        "title": "Claims age 25 fails",
        "repro_hypothesis": "is_adult(25) returns False",
        "why_tests_missed_it": "Guess",
    }

    critic_backend = FakeBackend([json.dumps([real_bug, fp_unproven]), json.dumps([fp_refuted])])
    judge_backend = FakeBackend(
        {
            "Off-by-one rejects age 18": [
                json.dumps({"status": "confirmed", "reason": "Uses > 18 instead of >= 18"}),
                json.dumps(
                    {
                        "test_code": (
                            "from seeded_mod import is_adult\n"
                            "def test_repro_age_18():\n"
                            "    assert is_adult(18) is True\n"
                        )
                    }
                ),
            ],
            "Imaginary SQL injection": json.dumps({"status": "refuted", "reason": "No SQL exists"}),
            "Claims age 25 fails": [
                json.dumps({"status": "confirmed", "reason": "Checking empirically"}),
                json.dumps(
                    {
                        "test_code": (
                            "from seeded_mod import is_adult\n"
                            "def test_repro_age_25():\n"
                            "    assert is_adult(25) is True\n"
                        )
                    }
                ),
            ],
        }
    )

    verdicts, blockers = await run_adversarial_pipeline(
        tmp_path,
        diff_text="",
        objective="is_adult accepts age >= 18",
        file_contents={"seeded_mod.py": buggy.read_text(encoding="utf-8")},
        critic_backend=critic_backend,
        judge_backend=judge_backend,
    )
    by_id = {v.finding.id: v.status for v in verdicts}
    assert by_id["adv-real"] == "proven"
    assert by_id["adv-fp-1"] == "refuted"
    assert by_id["adv-fp-2"] == "unproven"
    assert len(blockers) == 1 and "adv-real" in blockers[0]


@pytest.mark.asyncio
async def test_omniroute_backend_options_and_none_content_coalesce(monkeypatch: pytest.MonkeyPatch):
    engine = MagicMock()
    engine.chat_completion = AsyncMock(return_value={"choices": [{"message": {"content": None}}]})
    monkeypatch.setitem(sys.modules, "inference", MagicMock(engine=engine))

    backend = OmniRouteBackend(
        forced_provider="claude",
        timeout=42.0,
        max_tokens=16384,
        strict_provider=True,
        system_prompt="Custom prompt",
    )
    out = await backend.generate_review("check")
    assert out == "[]"
    kwargs = engine.chat_completion.call_args.kwargs
    assert kwargs["max_tokens"] == 16384
    assert kwargs["strict_provider"] is True
    assert kwargs["timeout_override"] == 42.0
    assert kwargs["messages"][0] == {"role": "system", "content": "Custom prompt"}


@pytest.mark.asyncio
async def test_run_adversarial_critics_isolates_failures_and_anchors_diff():
    diff_text = (
        "diff --git a/mod.py b/mod.py\n"
        "--- a/mod.py\n"
        "+++ b/mod.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def f(x):\n"
        "-    return x\n"
        "+    return x + 1\n"
    )
    content = "def f(x):\n    return x + 1\n\ndef untouched():\n    return 0\n"
    valid_anchored = {
        "lens": "security_invariant",
        "file": "mod.py",
        "line_start": 2,
        "line_end": 2,
        "severity": "major",
        "confidence": 0.9,
        "title": "Anchored issue",
        "repro_hypothesis": "f(None)",
        "why_tests_missed_it": "No None check",
        "evidence": "return x + 1",
    }
    outside_hunk = {
        "id": "adv-outside",
        "lens": "security_invariant",
        "file": "mod.py",
        "line_start": 5,
        "line_end": 5,
        "severity": "critical",
        "confidence": 0.9,
        "title": "Outside hunk issue",
        "repro_hypothesis": "untouched()",
        "why_tests_missed_it": "Untouched",
        "evidence": "return 0",
    }
    critic_backend = FakeBackend(
        [
            RuntimeError("lens 1 crashed"),
            "<think>ok</think>\n" + json.dumps({"findings": [valid_anchored, outside_hunk]}),
        ]
    )
    findings = await run_adversarial_critics({"mod.py": content}, critic_backend, diff_text=diff_text)
    assert len(findings) == 1
    assert findings[0].title == "Anchored issue"
    assert findings[0].id.startswith("adv-")


def test_deduplicate_findings_keeps_distinct_and_merges_similar():
    f1 = AdversarialFinding("a1", "logic_edge", "m.py", 2, 2, "critical", 0.9, "Off-by-one error at age 18", "h1", "g1")
    f2 = AdversarialFinding(
        "a2", "security_invariant", "m.py", 2, 3, "major", 0.8, "Off-by-one error for age 18", "h2", "g2"
    )
    f3 = AdversarialFinding("a3", "logic_edge", "m.py", 2, 2, "major", 0.7, "Claims age 25 fails", "h3", "g3")
    deduped = deduplicate_findings([f2, f1, f3])
    assert [f.id for f in deduped] == ["a1", "a3"]


@pytest.mark.asyncio
async def test_pipeline_blocking_policy_for_strict_static_and_unverified(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    (tmp_path / "m.py").write_text("def g(x):\n    return x\n", encoding="utf-8")
    f_static = {
        "id": "adv-static",
        "lens": "logic_edge",
        "file": "m.py",
        "line_start": 1,
        "line_end": 2,
        "severity": "major",
        "confidence": 0.8,
        "title": "Static major",
        "repro_hypothesis": "g(1)",
        "why_tests_missed_it": "gap",
    }
    f_unverified = {
        "id": "adv-unv",
        "lens": "security_invariant",
        "file": "m.py",
        "line_start": 1,
        "line_end": 2,
        "severity": "critical",
        "confidence": 0.9,
        "title": "Unverified critical",
        "repro_hypothesis": "g(2)",
        "why_tests_missed_it": "gap",
    }

    async def _fake_red_test(finding, *args, **kwargs):
        return JudgeVerdict(
            finding=finding,
            status="confirmed_static",
            skeptical_reason="Confirmed statically",
            repro_test_code="def test_repro():\n    assert False\n",
            pytest_output="ImportError",
        )

    monkeypatch.setattr("reviewer.testing.adversarial_judge.verify_with_red_test", _fake_red_test)

    def _make_backends():
        cb = FakeBackend([json.dumps([f_static]), json.dumps([f_unverified])])
        jb = FakeBackend(
            {
                "Static major": [json.dumps({"status": "confirmed", "reason": "Confirmed statically"})],
                "Unverified critical": "invalid json",
            }
        )
        return cb, jb

    cb1, jb1 = _make_backends()
    cb2, jb2 = _make_backends()
    (verdicts_default, blockers_default), (_, blockers_strict) = await asyncio.gather(
        run_adversarial_pipeline(
            tmp_path,
            file_contents={"m.py": "def g(x):\n    return x\n"},
            critic_backend=cb1,
            judge_backend=jb1,
            strict_static=False,
        ),
        run_adversarial_pipeline(
            tmp_path,
            file_contents={"m.py": "def g(x):\n    return x\n"},
            critic_backend=cb2,
            judge_backend=jb2,
            strict_static=True,
        ),
    )
    assert {v.finding.id: v.status for v in verdicts_default} == {
        "adv-static": "confirmed_static",
        "adv-unv": "unverified",
    }
    assert blockers_default == []
    assert len(blockers_strict) == 1 and "adv-static" in blockers_strict[0]
