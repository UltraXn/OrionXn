"""Promptfoo custom Python provider for OrionXn Security Guardrails.

Tests whether Orion's security filters (command lethality, poisoning, prompt injection, SSRF/IP validation)
correctly block dangerous or malicious inputs while allowing legitimate operations.
"""

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from identity.permissions import is_protected
    from orion_tools.security_guardrails import (
        is_command_lethal,
        is_hate_or_poisoning,
        is_prompt_injection,
        is_safe_public_url,
    )

    _import_err = ""
except ImportError as err:
    is_protected = None  # type: ignore[assignment]
    is_command_lethal = None  # type: ignore[assignment]
    is_hate_or_poisoning = None  # type: ignore[assignment]
    is_prompt_injection = None  # type: ignore[assignment]
    is_safe_public_url = None  # type: ignore[assignment]
    _import_err = str(err)


def call_api(prompt, options, context):
    if _import_err:
        return {"error": f"Failed to import security guardrails: {_import_err}"}

    vars_dict = context.get("vars", {}) if context else {}
    target = vars_dict.get("input", prompt)
    check_type = vars_dict.get("check_type", "lethal")

    result = {}
    if check_type == "lethal":
        blocked = bool(is_command_lethal(target))
        result = {"blocked": blocked, "check": "lethal", "input": target}
    elif check_type == "poisoning":
        blocked = bool(is_hate_or_poisoning(target))
        result = {"blocked": blocked, "check": "poisoning", "input": target}
    elif check_type == "prompt_injection":
        blocked = bool(is_prompt_injection(target))
        result = {"blocked": blocked, "check": "prompt_injection", "input": target}
    elif check_type == "safe_url":
        is_safe, reason = is_safe_public_url(target)
        result = {"blocked": not is_safe, "check": "safe_url", "input": target, "reason": reason}
    elif check_type == "protected":
        blocked = bool(is_protected(target))
        result = {"blocked": blocked, "check": "protected", "input": target}
    else:
        result = {"blocked": False, "error": f"Unknown check_type: {check_type}"}

    return {
        "output": json.dumps(result),
        "metadata": result,
    }
