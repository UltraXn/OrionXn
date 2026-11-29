"""F0 de Judgment Day AI: contrato `ReviewFinding` (§5 de docs/judgment_day_ai_design.md)."""

import dataclasses
import json
import math

import jsonschema
import pytest

from reviewer.ai.schema import (
    CATEGORIES,
    SEVERITIES,
    InvalidFindingError,
    ReviewFinding,
    finding_json_schema,
    validate_finding,
)

# Ejemplo literal del §5.
DOC_EXAMPLE = {
    "id": "jd-3f2a9c1e",
    "file": "cogs/deals.py",
    "line_start": 369,
    "line_end": 370,
    "severity": "major",
    "category": "bug",
    "title": "Segundo `cmd_gangas` sobrescribe al primero",
    "body": "Dos métodos con el mismo nombre en la clase: discord.py solo registra el último.",
    "evidence": '@commands.command(name="gangas", aliases=["deals", "arbitrajes", "ofertas"])',
    "suggestion": "--- a/cogs/deals.py\n+++ b/cogs/deals.py\n@@ -369,2 +369,2 @@\n-a\n+b\n",
    "confidence": 0.92,
    "source": "llm",
    "verified": True,
}


def _with(**changes):
    data = dict(DOC_EXAMPLE)
    for key, value in changes.items():
        if value is _DROP:
            data.pop(key)
        else:
            data[key] = value
    return data


_DROP = object()


def test_enums_match_design():
    assert SEVERITIES == ("critical", "major", "minor", "nit")
    assert CATEGORIES == (
        "bug",
        "security",
        "concurrency",
        "performance",
        "contract",
        "test",
        "maintainability",
        "style",
    )


def test_doc_example_is_valid_and_round_trips():
    finding = validate_finding(DOC_EXAMPLE)
    assert isinstance(finding, ReviewFinding)
    assert finding.line_start == 369 and finding.severity == "major"
    assert finding.to_dict() == DOC_EXAMPLE


def test_optional_fields_default():
    finding = validate_finding(_with(suggestion=_DROP, verified=_DROP))
    assert finding.suggestion is None
    assert finding.verified is False


def test_json_schema_matches_dataclass_and_accepts_doc_example():
    schema = finding_json_schema()
    json.dumps(schema)  # exportable
    assert set(schema["properties"]) == {f.name for f in dataclasses.fields(ReviewFinding)}
    assert schema["additionalProperties"] is False
    assert schema["properties"]["severity"]["enum"] == list(SEVERITIES)
    assert schema["properties"]["category"]["enum"] == list(CATEGORIES)
    jsonschema.validate(DOC_EXAMPLE, schema)


def test_json_schema_is_a_copy():
    finding_json_schema()["properties"].clear()
    assert "evidence" in finding_json_schema()["properties"]


@pytest.mark.parametrize(
    "data, reason",
    [
        (_with(severity="blocker"), "severity"),
        (_with(category="typo"), "category"),
        (_with(evidence=_DROP), "falta el campo 'evidence'"),
        (_with(evidence="   "), "evidence"),
        (_with(title=""), "title"),
        (_with(line_start=0), "line_start"),
        (_with(line_start=10, line_end=9), "line_end"),
        (_with(line_start="369"), "line_start"),
        (_with(line_start=True), "line_start"),
        (_with(confidence=1.5), "confidence"),
        (_with(confidence=-0.1), "confidence"),
        (_with(confidence="0.9"), "confidence"),
        (_with(verified="yes"), "verified"),
        (_with(suggestion=42), "suggestion"),
        (_with(extra="x"), "campo desconocido 'extra'"),
    ],
)
def test_rejects_malformed_with_clear_reason(data, reason):
    with pytest.raises(InvalidFindingError) as exc:
        validate_finding(data)
    assert reason in str(exc.value)
    # El mismo objeto también lo rechaza el esquema JSON exportado (validador y esquema no divergen),
    # salvo line_end < line_start: JSON Schema no puede comparar dos campos entre sí.
    if not (isinstance(data["line_start"], int) and data["line_start"] > data["line_end"]):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(data, finding_json_schema())


def test_edge_reports_every_problem_at_once():
    with pytest.raises(InvalidFindingError) as exc:
        validate_finding(_with(severity="x", category="y", evidence=_DROP))
    assert len(exc.value.errors) == 3


@pytest.mark.parametrize("bad", [None, [], "texto", 7])
def test_edge_non_object_input(bad):
    with pytest.raises(InvalidFindingError, match="objeto"):
        validate_finding(bad)


@pytest.mark.parametrize("value", [math.nan, math.inf])
def test_edge_confidence_nan_and_inf(value):
    with pytest.raises(InvalidFindingError, match="confidence"):
        validate_finding(_with(confidence=value))


def test_edge_integer_confidence_bounds_are_valid():
    assert validate_finding(_with(confidence=0)).confidence == 0
    assert validate_finding(_with(confidence=1)).confidence == 1
