"""
Orion Verbatim Compactor — Reglas de Ciclo de Vida Determinista (Stage 1)
Analiza el grafo de acciones y dependencias en el historial de herramientas.
Poda el 70-85% del contenido redundante en 0ms sin consumir GPU ni tokens.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass
class ToolInvocation:
    index: int
    tool_use_id: str
    tool_name: str
    tool_input: Dict[str, Any]
    tool_result: str
    result_chars: int = 0
    superseded: bool = False
    superseded_by: Optional[str] = None
    pruned_result: Optional[str] = None

    def __post_init__(self):
        if not self.result_chars and self.tool_result:
            self.result_chars = len(self.tool_result)


_PRUNING_MARKERS = ("[Deterministic Pruning:", "[Scorer Pruning:")


def _is_already_pruned(inv: ToolInvocation) -> bool:
    """Return True when tool_result already contains a compactor pruning stub marker."""
    return isinstance(inv.tool_result, str) and any(marker in inv.tool_result for marker in _PRUNING_MARKERS)


class FileLifecycleAnalyzer:
    READ_TOOLS = {"view_file", "read_file", "Read", "get_file_contents", "cat", "view_file_content"}
    WRITE_TOOLS = {
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "Edit",
        "Write",
        "create_or_update_file",
        "save_file",
        "write_file",
        "edit_hashlines",
    }

    @staticmethod
    def extract_file_path(tool_input: Dict[str, Any]) -> Optional[str]:
        for key in ("AbsolutePath", "file_path", "path", "TargetFile", "target_file", "filePath"):
            val = tool_input.get(key)
            if isinstance(val, str) and val.strip():
                return os.path.normpath(val.strip().lower())
        return None

    @classmethod
    def apply(cls, invocations: List[ToolInvocation]) -> int:
        pruned_count = 0
        file_last_write: Dict[str, ToolInvocation] = {}
        file_reads: Dict[str, List[ToolInvocation]] = {}

        for inv in invocations:
            fpath = cls.extract_file_path(inv.tool_input)
            if not fpath:
                continue

            if inv.tool_name in cls.WRITE_TOOLS:
                file_last_write[fpath] = inv
            elif inv.tool_name in cls.READ_TOOLS and not _is_already_pruned(inv):
                file_reads.setdefault(fpath, []).append(inv)

        for fpath, reads in file_reads.items():
            last_w = file_last_write.get(fpath)
            if last_w:
                for r in reads:
                    if r.index < last_w.index and not r.superseded:
                        r.superseded = True
                        r.superseded_by = f"Edit at step #{last_w.index} ({last_w.tool_name})"
                        r.pruned_result = (
                            f"[Deterministic Pruning: File '{fpath}' ({r.result_chars} chars, "
                            f"read at step #{r.index}) superseded by {last_w.tool_name} at step #{last_w.index}]"
                        )
                        pruned_count += 1

            unpruned_reads = [r for r in reads if not r.superseded]
            if len(unpruned_reads) > 1:
                for r in unpruned_reads[:-1]:
                    r.superseded = True
                    r.superseded_by = f"Subsequent read at step #{unpruned_reads[-1].index}"
                    r.pruned_result = (
                        f"[Deterministic Pruning: Redundant read of '{fpath}' ({r.result_chars} chars) "
                        f"superseded by fresh read at step #{unpruned_reads[-1].index}]"
                    )
                    pruned_count += 1

        return pruned_count


class CommandLifecycleAnalyzer:
    COMMAND_TOOLS = {"run_command", "bash", "execute_command", "terminal", "powershell", "execute_bash"}

    @classmethod
    def apply(cls, invocations: List[ToolInvocation], max_error_chars: int = 350) -> int:
        pruned_count = 0
        cmd_invocations = [inv for inv in invocations if inv.tool_name in cls.COMMAND_TOOLS]

        for i, inv in enumerate(cmd_invocations):
            if inv.superseded or _is_already_pruned(inv) or inv.result_chars <= max_error_chars:
                continue

            res_lower = inv.tool_result.lower()
            is_failure = any(
                term in res_lower
                for term in [
                    "traceback (most recent call last)",
                    "syntaxerror:",
                    "error: ",
                    "failed",
                    "exit code 1",
                    "command failed",
                    "not found",
                ]
            )

            if is_failure and i < len(cmd_invocations) - 1:
                next_cmds = cmd_invocations[i + 1 :]
                subsequent_success = any(
                    "error" not in c.tool_result.lower() and "failed" not in c.tool_result.lower() for c in next_cmds
                )
                if subsequent_success:
                    inv.superseded = True
                    inv.superseded_by = f"Subsequent command resolved issue at step #{next_cmds[0].index}"
                    lines = inv.tool_result.strip().splitlines()
                    head = "\n".join(lines[:3])
                    inv.pruned_result = (
                        f"{head}\n"
                        f"[Deterministic Pruning: Stale error output ({inv.result_chars} chars) "
                        f"truncated; resolved in subsequent steps]"
                    )
                    pruned_count += 1

        return pruned_count


class SearchLifecycleAnalyzer:
    SEARCH_TOOLS = {
        "grep_search",
        "search_web",
        "web_search",
        "deep_research",
        "sirius_hunt",
        "web_inspect_link",
        "web_screenshot",
        "list_dir",
        "find_files",
    }

    @classmethod
    def apply(cls, invocations: List[ToolInvocation], max_search_chars: int = 800) -> int:
        pruned_count = 0
        for inv in invocations:
            if inv.superseded or _is_already_pruned(inv) or inv.tool_name not in cls.SEARCH_TOOLS:
                continue

            if inv.result_chars > max_search_chars and inv.index < (len(invocations) - 2):
                inv.superseded = True
                inv.superseded_by = "Exploration step consumed"
                lines = inv.tool_result.strip().splitlines()
                head = "\n".join(lines[:5])
                inv.pruned_result = (
                    f"{head}\n"
                    f"[Deterministic Pruning: Search output ({len(lines)} lines, {inv.result_chars} chars) "
                    f"truncated to initial matches]"
                )
                pruned_count += 1

        return pruned_count


class WebDOMNavigationLifecycleAnalyzer:
    WEB_TOOLS = {
        "sirius_extract_page",
        "tool_web_render_dynamic",
        "tool_web_browse_markdown",
        "web_render_dynamic",
        "web_browse_markdown",
        "sirius_audit_cart",
        "extract_page",
    }

    @classmethod
    def apply(cls, invocations: List[ToolInvocation]) -> int:
        pruned_count = 0
        web_invs = [inv for inv in invocations if inv.tool_name in cls.WEB_TOOLS]
        if len(web_invs) <= 1:
            return 0

        for inv in web_invs[:-1]:
            if not inv.superseded and not _is_already_pruned(inv) and inv.result_chars > 500:
                inv.superseded = True
                inv.superseded_by = f"Navigated to new page at step #{web_invs[-1].index}"
                first_line = (inv.tool_result.strip().splitlines() or [""])[0][:100]
                inv.pruned_result = (
                    f"{first_line}\n"
                    f"[Deterministic Pruning: Historical page DOM ({inv.result_chars} chars) "
                    f"pruned; navigation advanced to step #{web_invs[-1].index}]"
                )
                pruned_count += 1

        return pruned_count
