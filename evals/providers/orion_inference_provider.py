"""Promptfoo custom Python provider for OrionXn Live Inference.

Generates real completions using Orion's HybridInferenceEngine with
the canonical SYSTEM_PROMPT.
"""

import asyncio
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    import config
    import inference
except ImportError as err:
    inference = None
    _import_err = str(err)


def call_api(prompt, options, context):
    if inference is None:
        return {"error": f"Failed to import inference: {_import_err}"}

    vars_dict = context.get("vars", {}) if context else {}
    user_query = vars_dict.get("query", prompt)
    system_prompt = vars_dict.get("system_prompt", config.SYSTEM_PROMPT)

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_query},
    ]

    engine = inference.HybridInferenceEngine()
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    try:
        resp = loop.run_until_complete(
            engine.chat_completion(
                messages=messages,
                temperature=float(vars_dict.get("temperature", 0.3)),
                max_tokens=int(vars_dict.get("max_tokens", 512)),
            )
        )
        choices = resp.get("choices") or []
        first_choice = choices[0] if choices and isinstance(choices[0], dict) else {}
        content = (first_choice.get("message") or {}).get("content", "") or ""
        provider_info = resp.get("_provider_info") or {}
        return {
            "output": content,
            "metadata": {
                "provider": provider_info.get("provider") or resp.get("provider"),
                "model": provider_info.get("model") or resp.get("model"),
                "usage": resp.get("usage"),
            },
        }
    except Exception as exc:
        return {
            "error": f"Inference execution failed: {exc}",
            "output": "",
        }
    finally:
        loop.run_until_complete(engine.close())
