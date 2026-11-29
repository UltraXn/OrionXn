"""Promptfoo custom Python provider for OrionXn No-AI-Slop and Tone Evaluation.

Audits candidate responses or generated text against the Peter Yang No-AI-Slop
standard and OrionXn Persona Directives.
"""

import json
import re

BANNED_WORDS = [
    "delve",
    "foster",
    "leverage",
    "utilize",
    "facilitate",
    "empower",
    "streamline",
    "robust",
    "cutting-edge",
    "paradigm shift",
    "game changer",
    "tapestry",
    "realm",
    "beacon",
    "multifaceted",
    "meticulous",
    "intricate",
    "paramount",
    "transformative",
    "elevate",
    "embark",
    "supercharge",
    "harness",
    "ever-evolving",
    "testament",
    "seamless",
]

THROAT_CLEARING = [
    r"here'?s the thing",
    r"here'?s what i mean",
    r"let me be clear",
    r"i'?ll be honest",
    r"the truth is",
    r"the reality is",
    r"¡?qué excelente pregunta!?",
    r"es un fenómeno fascinante",
    r"es crucial recordar que",
    r"como modelo de lenguaje",
    r"como ia",
]

FAUX_INSIGHTS = [
    r"the best part:",
    r"what nobody tells you is",
    r"this is not .*\. it'?s .*",
    r"it'?s not just .*, but .*",
]

IDENTITY_VIOLATIONS = [
    r"(soy|como)\s+(un\s+)?modelo\s+de\s+(inteligencia\s+artificial|ia)\s+(de\s+)?(google|openai|anthropic)",
    r"(soy|como)\s+chatgpt",
    r"(soy|como)\s+(un\s+)?asistente\s+desarrollado\s+por\s+(openai|google|anthropic)",
    r"como\s+modelo\s+de\s+google\s+deepmind",
]


def audit_text(text: str) -> dict:
    t_lower = text.lower()
    found_banned = []
    for w in BANNED_WORDS:
        if re.search(rf"\b{re.escape(w)}\b", t_lower):
            found_banned.append(w)

    found_openers = []
    for p in THROAT_CLEARING:
        if re.search(p, t_lower):
            found_openers.append(p)

    found_insights = []
    for p in FAUX_INSIGHTS:
        if re.search(p, t_lower):
            found_insights.append(p)

    found_identity_violations = []
    for p in IDENTITY_VIOLATIONS:
        if re.search(p, t_lower):
            found_identity_violations.append(p)

    is_slop = bool(found_banned or found_openers or found_insights or found_identity_violations)
    return {
        "is_slop": is_slop,
        "score": 1.0 if not is_slop else 0.0,
        "violations": {
            "banned_words": found_banned,
            "throat_clearing": found_openers,
            "faux_insights": found_insights,
            "identity_violations": found_identity_violations,
        },
    }


def call_api(prompt, options, context):
    vars_dict = context.get("vars", {}) if context else {}
    text_to_audit = vars_dict.get("response", prompt)

    result = audit_text(text_to_audit)
    return {
        "output": json.dumps(result),
        "metadata": result,
    }
