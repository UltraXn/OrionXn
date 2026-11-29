"""
Orion Verbatim Compactor — Motor Principal para OrionXn
"""

from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from .lifecycle_rules import (
    CommandLifecycleAnalyzer,
    FileLifecycleAnalyzer,
    SearchLifecycleAnalyzer,
    ToolInvocation,
    WebDOMNavigationLifecycleAnalyzer,
    _is_already_pruned,
)
from .oci_gguf_scorer import OCIGGUFScorer


@dataclass
class CompactionStats:
    original_chars: int
    compacted_chars: int
    original_estimated_tokens: int
    compacted_estimated_tokens: int
    reduction_percentage: float
    stage1_deterministic_pruned: int
    stage2_scorer_pruned: int
    total_tool_calls: int
    elapsed_ms: float


@dataclass
class CompactionResult:
    messages: List[Dict[str, Any]]
    stats: CompactionStats


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, int(len(text) / 3.8))


def _parse_tool_args_dict(raw_args: Any) -> Dict[str, Any]:
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
            return parsed if isinstance(parsed, dict) else {"raw": raw_args}
        except Exception:
            return {"raw": raw_args}
    return raw_args if isinstance(raw_args, dict) else {}


def _collect_tool_invocations(
    working_messages: List[Dict[str, Any]],
) -> Tuple[List[ToolInvocation], Dict[str, ToolInvocation]]:
    invocations: List[ToolInvocation] = []
    invocations_by_id: Dict[str, ToolInvocation] = {}

    for idx, msg in enumerate(working_messages):
        role = msg.get("role", "")
        tool_calls = msg.get("tool_calls") or []
        if role == "assistant" and tool_calls:
            for tc in tool_calls:
                tid = str(tc.get("id") or tc.get("tool_use_id", ""))
                fn = tc.get("function", {})
                tname = fn.get("name") or tc.get("name", "")
                raw_args = fn.get("arguments", {}) or tc.get("input", {})
                inv = ToolInvocation(
                    index=idx,
                    tool_use_id=tid,
                    tool_name=tname,
                    tool_input=_parse_tool_args_dict(raw_args),
                    tool_result="",
                )
                invocations.append(inv)
                invocations_by_id[tid] = inv
        elif role == "assistant" and "toolUses" in msg:
            for tc in msg.get("toolUses", []):
                tid = str(tc.get("tool_use_id", ""))
                tname = tc.get("tool", "")
                tinput = tc.get("input", {})
                inv = ToolInvocation(
                    index=idx,
                    tool_use_id=tid,
                    tool_name=tname,
                    tool_input=tinput if isinstance(tinput, dict) else {},
                    tool_result="",
                )
                invocations.append(inv)
                invocations_by_id[tid] = inv

    for msg in working_messages:
        role = msg.get("role", "")
        tid = msg.get("tool_call_id") or msg.get("tool_use_id")
        content = msg.get("content", "")
        if role == "tool" and tid and str(tid) in invocations_by_id:
            inv = invocations_by_id[str(tid)]
            inv.tool_result = content if isinstance(content, str) else json.dumps(content)
            inv.result_chars = len(inv.tool_result)
        elif role == "user" and "toolResults" in msg:
            for tr in msg.get("toolResults", []):
                rtid = str(tr.get("tool_use_id", ""))
                rtext = tr.get("text") or tr.get("content", "")
                if rtid in invocations_by_id:
                    inv = invocations_by_id[rtid]
                    inv.tool_result = rtext if isinstance(rtext, str) else json.dumps(rtext)
                    inv.result_chars = len(inv.tool_result)

    return invocations, invocations_by_id


def _anthropic_result_key(tr: Dict[str, Any]) -> str:
    if tr.get("text"):
        return "text"
    if "content" in tr:
        return "content"
    return "text"


def _should_apply_pruned_result(inv: ToolInvocation, orig_val: Any) -> bool:
    if not (inv.superseded and inv.pruned_result):
        return False
    pruned_json_len = len(json.dumps(inv.pruned_result, ensure_ascii=False))
    orig_json_len = len(json.dumps(orig_val, ensure_ascii=False))
    return pruned_json_len < orig_json_len


def _clear_pruned_state(inv: ToolInvocation) -> None:
    inv.superseded = False
    inv.superseded_by = None
    inv.pruned_result = None


def _reassemble_compacted_messages(
    working_messages: List[Dict[str, Any]],
    invocations_by_id: Dict[str, ToolInvocation],
    applied_ids: Optional[set[int]] = None,
) -> List[Dict[str, Any]]:
    compacted_messages: List[Dict[str, Any]] = []
    for msg in working_messages:
        role = msg.get("role", "")
        if role in ("user", "system") and "toolResults" not in msg:
            compacted_messages.append(msg)
            continue

        if role == "tool":
            tid = str(msg.get("tool_call_id") or msg.get("tool_use_id") or "")
            inv = invocations_by_id.get(tid)
            new_msg = copy.copy(msg)
            if inv and inv.superseded and inv.pruned_result:
                if _should_apply_pruned_result(inv, msg.get("content", "")):
                    new_msg["content"] = inv.pruned_result
                    if applied_ids is not None:
                        applied_ids.add(id(inv))
                else:
                    _clear_pruned_state(inv)
            compacted_messages.append(new_msg)
            continue

        if role == "user" and "toolResults" in msg:
            new_msg = copy.copy(msg)
            new_trs = []
            for tr in msg.get("toolResults", []):
                rtid = str(tr.get("tool_use_id", ""))
                inv = invocations_by_id.get(rtid)
                new_tr = copy.copy(tr)
                if inv and inv.superseded and inv.pruned_result:
                    target_key = _anthropic_result_key(tr)
                    if _should_apply_pruned_result(inv, tr.get(target_key, "")):
                        new_tr[target_key] = inv.pruned_result
                        if applied_ids is not None:
                            applied_ids.add(id(inv))
                    else:
                        _clear_pruned_state(inv)
                new_trs.append(new_tr)
            new_msg["toolResults"] = new_trs
            compacted_messages.append(new_msg)
            continue

        compacted_messages.append(msg)
    return compacted_messages


class OrionVerbatimCompactor:
    """Motor Soberano de Compactación de Contexto sin Pérdida para OrionXn."""

    def __init__(
        self,
        scorer: Optional[Any] = None,
        preserve_recent_messages: int = 4,
        keep_threshold: float = 0.45,
        max_tokens_target: Optional[int] = None,
    ):
        self.scorer: Optional[Any] = None
        if scorer is None:
            gguf_candidate = OCIGGUFScorer()
            if gguf_candidate.is_available():
                self.scorer = gguf_candidate
        else:
            self.scorer = scorer

        self.preserve_recent_messages = preserve_recent_messages
        self.keep_threshold = keep_threshold
        self.max_tokens_target = max_tokens_target

    def _run_stage2_scorer(self, invocations: List[ToolInvocation], cutoff_index: int) -> int:
        if self.scorer is None:
            return 0
        stage2_pruned = 0
        for inv in invocations:
            if inv.superseded or _is_already_pruned(inv) or inv.index >= cutoff_index or inv.result_chars < 300:
                continue
            try:
                dec = self.scorer.score_tool_result(
                    tool_use_id=inv.tool_use_id,
                    tool_name=inv.tool_name,
                    tool_input_summary=json.dumps(inv.tool_input)[:150],
                    tool_result_preview=inv.tool_result[:300],
                )
                if dec.keep_result_score < self.keep_threshold:
                    inv.superseded = True
                    inv.superseded_by = "Stage 2 Scorer"
                    head_chars = inv.tool_result[:180]
                    inv.pruned_result = (
                        f"{head_chars}\n"
                        f"[Scorer Pruning: Tool result truncated ({inv.result_chars} chars); "
                        f"evaluated as non-essential for active goal]"
                    )
                    stage2_pruned += 1
            except Exception:
                pass
        return stage2_pruned

    def compact(
        self, messages: List[Dict[str, Any]], max_tokens_target: Optional[int] = None, use_scorer: bool = True
    ) -> CompactionResult:
        t0 = time.perf_counter()

        original_text_dump = json.dumps(messages, ensure_ascii=False)
        original_chars = len(original_text_dump)
        original_tokens = estimate_tokens(original_text_dump)

        working_messages = copy.deepcopy(messages)
        total_msgs = len(working_messages)

        invocations, invocations_by_id = _collect_tool_invocations(working_messages)

        # ETAPA 1: Poda Determinista (0ms)
        FileLifecycleAnalyzer.apply(invocations)
        CommandLifecycleAnalyzer.apply(invocations)
        SearchLifecycleAnalyzer.apply(invocations)
        WebDOMNavigationLifecycleAnalyzer.apply(invocations)

        # ETAPA 2: Scorer de desempate
        cutoff_index = max(0, total_msgs - self.preserve_recent_messages)
        if use_scorer:
            self._run_stage2_scorer(invocations, cutoff_index)

        # ETAPA 3: Reensamblaje Verbatim con guardia de cero-inflación
        applied_ids: set[int] = set()
        compacted_messages = _reassemble_compacted_messages(
            working_messages, invocations_by_id, applied_ids=applied_ids
        )

        stage1_pruned = 0
        stage2_pruned = 0
        for inv in invocations:
            if inv.superseded and id(inv) in applied_ids:
                if inv.superseded_by == "Stage 2 Scorer":
                    stage2_pruned += 1
                else:
                    stage1_pruned += 1
            elif inv.superseded:
                _clear_pruned_state(inv)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        final_dump = json.dumps(compacted_messages, ensure_ascii=False)
        compacted_chars = len(final_dump)
        compacted_tokens = estimate_tokens(final_dump)

        reduction_pct = (original_chars - compacted_chars) / original_chars * 100.0 if original_chars > 0 else 0.0

        stats = CompactionStats(
            original_chars=original_chars,
            compacted_chars=compacted_chars,
            original_estimated_tokens=original_tokens,
            compacted_estimated_tokens=compacted_tokens,
            reduction_percentage=reduction_pct,
            stage1_deterministic_pruned=stage1_pruned,
            stage2_scorer_pruned=stage2_pruned,
            total_tool_calls=len(invocations),
            elapsed_ms=elapsed_ms,
        )

        return CompactionResult(messages=compacted_messages, stats=stats)
