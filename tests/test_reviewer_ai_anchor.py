"""F0 de Judgment Day AI: anclaje determinista (§6.1 de docs/judgment_day_ai_design.md).

Un comentario solo se acepta si su `evidence` (normalizando espacios) aparece dentro de
`line_start..line_end ± 3` del archivo post-cambio y ese rango toca un hunk.
"""

import pytest

from reviewer.ai.anchor import ANCHORED, DROPPED_OUTSIDE_HUNK, DROPPED_UNANCHORED, anchor_finding
from reviewer.ai.diff import parse_diff
from reviewer.ai.schema import ReviewFinding

# Archivo post-cambio de 30 líneas: 1-9 y 13-30 son "line N"; 10-12 es la función modificada.
NEW_LINES = (
    [f"line {n}" for n in range(1, 10)]
    + [
        "def foo(x):",
        "    total = x  +  1",
        "    return total",
    ]
    + [f"line {n}" for n in range(13, 31)]
)
CONTENT = "\n".join(NEW_LINES) + "\n"

# Hunk con 3 líneas de contexto, como lo emite git: lado nuevo = líneas 7..15.
DIFF = (
    "diff --git a/m.py b/m.py\n"
    "--- a/m.py\n"
    "+++ b/m.py\n"
    "@@ -7,8 +7,9 @@\n"
    " line 7\n"
    " line 8\n"
    " line 9\n"
    " def foo(x):\n"
    "+    total = x  +  1\n"
    "-    return x\n"
    "+    return total\n"
    " line 13\n"
    " line 14\n"
    " line 15\n"
)
HUNKS = parse_diff(DIFF)[0].hunks


def _finding(line_start, line_end, evidence, file="m.py"):
    return ReviewFinding(
        id="jd-00000001",
        file=file,
        line_start=line_start,
        line_end=line_end,
        severity="major",
        category="bug",
        title="t",
        body="b",
        evidence=evidence,
        confidence=0.9,
        source="llm",
    )


def test_fixture_hunk_covers_lines_7_to_15():
    assert NEW_LINES[10] == "    total = x  +  1"  # línea 11
    (hunk,) = HUNKS
    assert hunk.new_span() == (7, 15)


def test_exact_evidence_on_changed_line_is_anchored():
    assert anchor_finding(_finding(11, 11, "total = x  +  1"), CONTENT, HUNKS) == ANCHORED


@pytest.mark.parametrize("evidence", ["total = x + 1", "  total   =\tx +  1  ", "total =\nx + 1"])
def test_whitespace_is_normalized(evidence):
    assert anchor_finding(_finding(11, 11, evidence), CONTENT, HUNKS) == ANCHORED


def test_multiline_evidence_is_anchored():
    evidence = "def foo(x):\n    total = x + 1"
    assert anchor_finding(_finding(10, 11, evidence), CONTENT, HUNKS) == ANCHORED


def test_tolerance_is_exactly_three_lines():
    # La evidencia está en la línea 11; el modelo dice 14 (a 3 líneas): se acepta.
    assert anchor_finding(_finding(14, 14, "total = x + 1"), CONTENT, HUNKS) == ANCHORED
    assert anchor_finding(_finding(8, 8, "total = x + 1"), CONTENT, HUNKS) == ANCHORED
    # A 4 líneas (dice 15 o 7) ya no.
    assert anchor_finding(_finding(15, 15, "total = x + 1"), CONTENT, HUNKS) == DROPPED_UNANCHORED
    assert anchor_finding(_finding(7, 7, "total = x + 1"), CONTENT, HUNKS) == DROPPED_UNANCHORED


def test_invented_evidence_is_dropped():
    assert anchor_finding(_finding(11, 11, "total = x + 2"), CONTENT, HUNKS) == DROPPED_UNANCHORED


def test_decoy_evidence_that_exists_far_away_is_dropped():
    """`line 25` existe en el archivo, pero no cerca de la línea 11 que cita el comentario."""
    assert anchor_finding(_finding(11, 11, "line 25"), CONTENT, HUNKS) == DROPPED_UNANCHORED


def test_real_evidence_outside_any_hunk_is_dropped():
    assert anchor_finding(_finding(25, 25, "line 25"), CONTENT, HUNKS) == DROPPED_OUTSIDE_HUNK


def test_range_partially_overlapping_hunk_is_anchored():
    assert anchor_finding(_finding(15, 18, "line 17"), CONTENT, HUNKS) == ANCHORED


def test_edge_line_beyond_end_of_file_does_not_crash():
    assert anchor_finding(_finding(100, 105, "line 30"), CONTENT, HUNKS) == DROPPED_UNANCHORED


@pytest.mark.parametrize("evidence", ["", "   \n\t"])
def test_edge_blank_evidence_is_never_anchored(evidence):
    assert anchor_finding(_finding(11, 11, evidence), CONTENT, HUNKS) == DROPPED_UNANCHORED


def test_edge_crlf_file_content_is_anchored():
    crlf = CONTENT.replace("\n", "\r\n")
    assert anchor_finding(_finding(11, 11, "total = x + 1"), crlf, HUNKS) == ANCHORED


def test_edge_line_does_not_shift_on_form_feed():
    """Un \\x0c dentro de una línea no debe correr la numeración (trampa de `str.splitlines`)."""
    content = "a\x0cb\nsecond\nthird\n"
    hunks = parse_diff("--- a/f\n+++ b/f\n@@ -0,0 +1,3 @@\n+a\x0cb\n+second\n+third\n")[0].hunks
    assert anchor_finding(_finding(3, 3, "third"), content, hunks) == ANCHORED
    # "third" es la línea 3; a 4 líneas (dice 7) no se ancla. Con splitlines() sería la línea 4 y sí anclaría.
    assert anchor_finding(_finding(7, 7, "third"), content, hunks) == DROPPED_UNANCHORED


def test_edge_pure_deletion_hunk_touches_adjacent_lines():
    # Antes: a, b, X, c. Después: a, b, c. Se borró la antigua línea 3 (queda entre las nuevas 2 y 3).
    content = "a\nb\nc\n"
    hunks = parse_diff("--- a/f\n+++ b/f\n@@ -3 +2,0 @@\n-X\n")[0].hunks
    assert hunks[0].new_span() == (2, 3)
    assert anchor_finding(_finding(3, 3, "c"), content, hunks) == ANCHORED
    assert anchor_finding(_finding(1, 1, "a"), content, hunks) == DROPPED_OUTSIDE_HUNK


def test_edge_file_without_hunks_is_outside_hunk():
    assert anchor_finding(_finding(11, 11, "total = x + 1"), CONTENT, []) == DROPPED_OUTSIDE_HUNK
