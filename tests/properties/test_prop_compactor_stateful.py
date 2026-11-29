from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from compactor.engine import OrionVerbatimCompactor, estimate_tokens
from compactor.lifecycle_rules import ToolInvocation, WebDOMNavigationLifecycleAnalyzer


class _NoopScorer:
    def is_available(self) -> bool:
        return False


class _PruneAllScorer:
    def is_available(self) -> bool:
        return True

    def score_tool_result(self, **kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(keep_result_score=0.05)


def test_compactor_never_inflates_chars_or_tokens_and_handles_whitespace_dom():
    messages = [
        {"role": "user", "content": "Inspect tiny file and whitespace DOM."},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": json.dumps({"path": "a\\b.py"})},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c2",
                    "type": "function",
                    "function": {"name": "write_to_file", "arguments": json.dumps({"path": "a\\b.py"})},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c2", "content": "done"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c3",
                    "type": "function",
                    "function": {
                        "name": "sirius_extract_page",
                        "arguments": json.dumps({"url": "https://example.com"}),
                    },
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c3", "content": " " * 600},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c4",
                    "type": "function",
                    "function": {
                        "name": "sirius_extract_page",
                        "arguments": json.dumps({"url": "https://example.com/2"}),
                    },
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c4", "content": "ok page"},
        {"role": "user", "content": "Final check"},
    ]
    assert WebDOMNavigationLifecycleAnalyzer is not None
    comp = OrionVerbatimCompactor(scorer=_NoopScorer(), preserve_recent_messages=1)
    res = comp.compact(messages, use_scorer=False)
    assert res.stats.compacted_chars <= res.stats.original_chars
    assert res.stats.compacted_estimated_tokens <= res.stats.original_estimated_tokens
    # Tiny "ok" read_file must NOT be inflated into a ~100-char stub
    assert res.messages[2]["content"] == "ok"
    # Only c3 whitespace DOM was actually replaced
    assert res.stats.stage1_deterministic_pruned == 1
    assert res.messages[-1]["content"] == "Final check"


def test_compactor_idempotent_above_1000_chars():
    long_body = "SELECT * FROM users;\n" * 60
    messages = [
        {"role": "user", "content": "Read twice"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "x.py"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "1", "content": long_body},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "2", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "x.py"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "2", "content": long_body},
    ]
    comp = OrionVerbatimCompactor(scorer=_NoopScorer(), preserve_recent_messages=0)
    r1 = comp.compact(messages, use_scorer=False)
    r2 = comp.compact(r1.messages, use_scorer=False)
    assert r2.messages == r1.messages
    assert r2.stats.stage1_deterministic_pruned == 0


def test_compactor_anthropic_content_key_and_json_zero_inflation():
    tiny_backslash = "\\" * 40  # raw len 40, JSON len 82
    big_content = "line match\n" * 100
    messages = [
        {"role": "user", "content": "Check anthropic toolResults"},
        {
            "role": "assistant",
            "content": "",
            "toolUses": [{"tool_use_id": "a0", "tool": "grep_search", "input": {"query": "line"}}],
        },
        {"role": "user", "toolResults": [{"tool_use_id": "a0", "content": big_content}]},
        {
            "role": "assistant",
            "content": "",
            "toolUses": [{"tool_use_id": "a1", "tool": "read_file", "input": {"path": "src\\x.py"}}],
        },
        {"role": "user", "toolResults": [{"tool_use_id": "a1", "content": tiny_backslash}]},
        {
            "role": "assistant",
            "content": "",
            "toolUses": [{"tool_use_id": "a2", "tool": "write_to_file", "input": {"path": "src\\x.py"}}],
        },
        {"role": "user", "toolResults": [{"tool_use_id": "a2", "content": "ok"}]},
        {
            "role": "assistant",
            "content": "",
            "toolUses": [{"tool_use_id": "a3", "tool": "read_file", "input": {"path": "src\\y.py"}}],
        },
        {"role": "user", "toolResults": [{"tool_use_id": "a3", "content": "ok2"}]},
        {"role": "user", "content": "Keep trailing"},
        {"role": "assistant", "content": "Ack"},
    ]
    comp = OrionVerbatimCompactor(scorer=_NoopScorer(), preserve_recent_messages=0)
    res = comp.compact(messages, use_scorer=False)
    assert res.stats.compacted_chars <= res.stats.original_chars
    # Big grep_search using "content" key must update "content" in-place without adding "text"
    tr_a0 = res.messages[2]["toolResults"][0]
    assert "[Deterministic Pruning:" in tr_a0["content"]
    assert "text" not in tr_a0
    # Tiny backslash output must remain untouched when stub JSON would be larger
    tr_a1 = res.messages[4]["toolResults"][0]
    assert tr_a1["content"] == tiny_backslash
    assert "text" not in tr_a1
    assert res.stats.stage1_deterministic_pruned == 1
    # Re-compaction must be idempotent
    res2 = comp.compact(res.messages, use_scorer=False)
    assert res2.messages == res.messages


def test_compactor_stage2_scorer_idempotent_and_no_inflation():
    long_line = ("match " * 60) + "\n"
    messages = [
        {"role": "user", "content": "Analyze long output"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "s1", "type": "function", "function": {"name": "grep_search", "arguments": '{"query":"m"}'}}
            ],
        },
        {"role": "tool", "tool_call_id": "s1", "content": long_line * 8},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "s2", "type": "function", "function": {"name": "custom_tool", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "s2", "content": "x" * 400},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "s3",
                    "type": "function",
                    "function": {"name": "run_command", "arguments": '{"command":"pytest"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "s3", "content": "error: failure\n" + ("detail line\n" * 40)},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "s4",
                    "type": "function",
                    "function": {"name": "run_command", "arguments": '{"command":"pytest"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "s4", "content": "passed"},
        {"role": "user", "content": "Recent turn"},
    ]
    comp = OrionVerbatimCompactor(scorer=_PruneAllScorer(), preserve_recent_messages=1)
    r1 = comp.compact(messages, use_scorer=True)
    assert r1.stats.stage1_deterministic_pruned == 2
    assert r1.stats.stage2_scorer_pruned == 1
    assert "[Deterministic Pruning: Search output" in r1.messages[2]["content"]
    assert "[Scorer Pruning:" in r1.messages[4]["content"]
    assert "[Deterministic Pruning: Stale error output" in r1.messages[6]["content"]
    assert len(r1.messages[2]["content"]) >= 300
    r2 = comp.compact(r1.messages, use_scorer=True)
    assert r2.messages == r1.messages
    assert r2.stats.stage1_deterministic_pruned == 0
    assert r2.stats.stage2_scorer_pruned == 0


@settings(max_examples=10, stateful_step_count=15, deadline=None)
class CompactorStateMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[dict] = [{"role": "user", "content": "Initial objective"}]
        self.call_seq = 0
        self.compactor = OrionVerbatimCompactor(scorer=_NoopScorer(), preserve_recent_messages=2)

    @rule(content=st.text(min_size=1, max_size=200))
    def add_user_turn(self, content: str) -> None:
        self.messages.append({"role": "user", "content": content})

    @rule(
        path=st.sampled_from(["src/a.py", "src\\b.py", "README.md"]),
        tool_name=st.sampled_from(["read_file", "write_to_file"]),
        output=st.text(min_size=0, max_size=1200),
    )
    def add_file_tool_pair(self, path: str, tool_name: str, output: str) -> None:
        self.call_seq += 1
        cid = f"call_{self.call_seq}"
        self.messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": cid,
                        "type": "function",
                        "function": {"name": tool_name, "arguments": json.dumps({"path": path})},
                    }
                ],
            }
        )
        self.messages.append({"role": "tool", "tool_call_id": cid, "content": output})

    @rule(
        tool_name=st.sampled_from(["run_command", "grep_search", "sirius_extract_page"]),
        arg_val=st.sampled_from(["pytest", "foo", "https://example.com"]),
        output=st.one_of(
            st.text(min_size=0, max_size=1200),
            st.just(" " * 600),
            st.just("error: boom\n" + "trace line\n" * 60),
            st.just("ok: all passed\n"),
            st.just("match line\n" * 120),
        ),
        anthropic_format=st.booleans(),
        anthropic_key=st.sampled_from(["text", "content"]),
    )
    def add_lifecycle_tool_pair(
        self,
        tool_name: str,
        arg_val: str,
        output: str,
        anthropic_format: bool,
        anthropic_key: str,
    ) -> None:
        self.call_seq += 1
        cid = f"call_{self.call_seq}"
        key = "command" if tool_name == "run_command" else ("query" if tool_name == "grep_search" else "url")
        if anthropic_format:
            self.messages.append(
                {
                    "role": "assistant",
                    "content": "",
                    "toolUses": [{"tool_use_id": cid, "tool": tool_name, "input": {key: arg_val}}],
                }
            )
            self.messages.append({"role": "user", "toolResults": [{"tool_use_id": cid, anthropic_key: output}]})
        else:
            self.messages.append(
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": cid,
                            "type": "function",
                            "function": {"name": tool_name, "arguments": json.dumps({key: arg_val})},
                        }
                    ],
                }
            )
            self.messages.append({"role": "tool", "tool_call_id": cid, "content": output})

    @invariant()
    def compaction_invariants_hold(self) -> None:
        res = self.compactor.compact(self.messages, use_scorer=False)
        assert len(res.messages) == len(self.messages)
        assert res.stats.compacted_chars <= res.stats.original_chars
        assert res.stats.compacted_estimated_tokens <= res.stats.original_estimated_tokens
        orig_users = [m.get("content") for m in self.messages if m.get("role") == "user" and "toolResults" not in m]
        comp_users = [m.get("content") for m in res.messages if m.get("role") == "user" and "toolResults" not in m]
        assert comp_users == orig_users
        res2 = self.compactor.compact(res.messages, use_scorer=False)
        assert res2.messages == res.messages
        assert res2.stats.stage1_deterministic_pruned == 0


TestCompactorStateful = pytest.mark.timeout(60)(CompactorStateMachine.TestCase)


def test_tool_invocation_result_chars_and_estimate_tokens():
    assert ToolInvocation(0, "t1", "read_file", {}, "hello").result_chars == 5
    assert ToolInvocation(0, "t2", "read_file", {}, "hello", result_chars=99).result_chars == 99
    assert ToolInvocation(0, "t3", "read_file", {}, "", result_chars=42).result_chars == 42
    assert estimate_tokens("") == 0
    assert estimate_tokens("x" * 40) >= 10
