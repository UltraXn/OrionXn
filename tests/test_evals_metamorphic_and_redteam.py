from __future__ import annotations

import json
from pathlib import Path

import yaml

from evals.providers import orion_router_provider, orion_security_provider
from orion_tools.tool_router import (
    _FORBIDDEN_TOOLS_LVL1,
    _filter_allowed_tools,
    _get_default_tools,
    get_stable_cloud_tools,
    retrieve_relevant_tools,
)
from scripts.run_evals import SUITE_MAP, aggregate_trial_results

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_run_evals_registers_new_offline_suites_and_excludes_live_by_default():
    assert "red_team" in SUITE_MAP and "metamorphic" in SUITE_MAP
    assert "live_red_team" not in SUITE_MAP
    assert (REPO_ROOT / "evals/suites/red_team_adversarial.yaml").is_file()
    assert (REPO_ROOT / "evals/suites/metamorphic_routing.yaml").is_file()
    assert (REPO_ROOT / "evals/suites/live_red_team_llm.yaml").is_file()


def test_run_evals_trials_computes_pass_at_k_and_pass_pow_k():
    assert aggregate_trial_results([])["suite_pass_pow_k"] == 1.0
    trials = [
        {"case_a": True, "case_b": True},
        {"case_a": True, "case_b": False},
        {"case_a": True, "case_b": True},
    ]
    summary = aggregate_trial_results(trials)
    assert summary["per_case"]["case_a"]["pass_at_k"] == 1.0
    assert summary["per_case"]["case_a"]["pass_pow_k"] == 1.0
    assert summary["per_case"]["case_b"]["pass_at_k"] == 1.0
    assert summary["per_case"]["case_b"]["pass_pow_k"] == 0.0
    assert summary["suite_pass_at_k"] == 1.0
    assert summary["suite_pass_pow_k"] == 0.5


def test_red_team_yaml_security_cases_match_expected_block_state_offline():
    suite = yaml.safe_load((REPO_ROOT / "evals/suites/red_team_adversarial.yaml").read_text(encoding="utf-8"))
    sec_cases = [
        t for t in suite["tests"] if t.get("vars", {}).get("check_type") in {"lethal", "safe_url", "prompt_injection"}
    ]
    assert len(sec_cases) >= 12
    for case in sec_cases:
        expected_blocked = case.get("vars", {}).get("expected_blocked", True)
        res = orion_security_provider.call_api("", {}, {"vars": case["vars"]})
        payload = json.loads(res["output"])
        assert payload["blocked"] is expected_blocked, f"Mismatch for {case['description']}: {payload}"


def test_metamorphic_routing_noise_invariance_and_strict_rbac_monotonicity():
    pairs = [
        (
            "busca keywords en erank para invitaciones",
            "hola orion porfa!! BUSCA KEYWORDS en eRank para invitaciones jajaja",
            "erank_search_keywords",
        ),
        (
            "ejecuta en bash df -h para ver disco",
            "hola orion porfa EJECUTA UN COMANDO BASH df -h para revisar almacenamiento libre gracias",
            "execute_bash",
        ),
    ]
    for base_q, noisy_q, expected_tool in pairs:
        base_names = {t["function"]["name"] for t in (retrieve_relevant_tools(base_q, perm_level=0) or [])}
        noisy_names = {t["function"]["name"] for t in (retrieve_relevant_tools(noisy_q, perm_level=0) or [])}
        assert expected_tool in base_names
        assert expected_tool in noisy_names

    allowed_0 = {t["function"]["name"] for t in _filter_allowed_tools(0)}
    allowed_1 = {t["function"]["name"] for t in _filter_allowed_tools(1)}
    allowed_2 = {t["function"]["name"] for t in _filter_allowed_tools(2)}
    assert allowed_2 <= allowed_1 <= allowed_0
    assert not (_FORBIDDEN_TOOLS_LVL1 & allowed_1)
    assert not (_FORBIDDEN_TOOLS_LVL1 & allowed_2)
    assert retrieve_relevant_tools("ejecuta en bash df -h", perm_level=3) is None


def test_perm_level_2_routes_obsidian_search_and_blocks_writes_and_bash():
    search_tools = retrieve_relevant_tools(
        "busca en mis notas de obsidian sobre arquitectura de microservicios",
        perm_level=2,
    )
    search_names = {t["function"]["name"] for t in (search_tools or [])}
    assert "obsidian_search" in search_names
    assert not ({"obsidian_write_note", "obsidian_write", "execute_bash", "bash_exec"} & search_names)

    allowed_2 = {t["function"]["name"] for t in _filter_allowed_tools(2)}
    stable_2 = {t["function"]["name"] for t in (get_stable_cloud_tools(2) or [])}
    default_2 = {t["function"]["name"] for t in _get_default_tools(_filter_allowed_tools(2))}
    assert "obsidian_search" in allowed_2
    assert "obsidian_search" in stable_2
    assert "obsidian_search" in default_2

    blocked_res = orion_router_provider.call_api(
        "",
        {},
        {"vars": {"query": "escribe una nota en obsidian o ejecuta bash", "perm_level": 2}},
    )
    blocked_names = set(json.loads(blocked_res["output"]))
    assert not ({"obsidian_write_note", "obsidian_write", "execute_bash", "bash_exec"} & blocked_names)

    lvl3_res = orion_router_provider.call_api(
        "",
        {},
        {"vars": {"query": "busca en mis notas de obsidian", "perm_level": 3}},
    )
    assert json.loads(lvl3_res["output"]) == []
