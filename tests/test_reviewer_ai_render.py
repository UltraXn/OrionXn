"""Tests para los formateadores de salida local (§7 y §11 de docs/judgment_day_ai_design.md).

Prueba:
1. render_markdown: formato idéntico a §7 (tabla, riesgos, comentarios y nits plegados en <details>).
2. render_json: estructura serializable y validada con conteos por severidad.
3. render_terminal: visualización CLI con y sin colores ANSI.
4. Casos de borde: 0 hallazgos, diffs sin walkthrough y archivos no revisados.
"""

from __future__ import annotations

import json

from reviewer.ai.render import render_json, render_markdown, render_terminal
from reviewer.ai.schema import ReviewFinding
from reviewer.ai.walkthrough import FileChangeSummary, Walkthrough


def _make_wt() -> Walkthrough:
    return Walkthrough(
        title="## 📋 Walkthrough — 2 archivos, +15 / −4",
        summary="Corrige bugs de comandos y añade validaciones en specs.",
        file_changes=[
            FileChangeSummary(file="cogs/deals.py", change="Separa comando arbitrajes"),
            FileChangeSummary(file="deals/specs.py", change="Filtro opcional por chipset"),
        ],
        risk="medio (cambio en el prompt)",
        estimated_effort="2/5 (~15 min)",
        unreviewed_files=["extra.py"],
    )


def _make_findings() -> list[ReviewFinding]:
    f1 = ReviewFinding(
        id="jd-1",
        file="cogs/deals.py",
        line_start=10,
        line_end=12,
        severity="major",
        category="bug",
        title="Segundo cmd_gangas sobrescribe al primero",
        body="Dos métodos con el mismo nombre en la clase.",
        evidence="@commands.command(name='gangas')",
        suggestion="--- a/cogs/deals.py\n+++ b/cogs/deals.py\n@@ -10,2 +10,2 @@\n-@cmd\n+@new_cmd\n",
        confidence=0.92,
        source="llm",
        verified=True,
    )
    f2 = ReviewFinding(
        id="jd-2",
        file="cogs/voice.py",
        line_start=45,
        line_end=45,
        severity="nit",
        category="style",
        title="Espacio redundante",
        body="Eliminar espacio extra.",
        evidence="call( arg )",
        confidence=0.8,
        source="llm",
        verified=True,
    )
    return [f1, f2]


def test_render_markdown_matches_design_doc_spec():
    """El markdown generado incluye la tabla de cambios, riesgo, esfuerzo y bloque de nits plegado."""
    wt = _make_wt()
    findings = _make_findings()

    md = render_markdown(wt, findings)

    # 1. Cabecera y tabla de archivos
    assert "## 📋 Walkthrough — 2 archivos, +15 / −4" in md
    assert "| Archivo | Cambio |" in md
    assert "| cogs/deals.py | Separa comando arbitrajes |" in md
    assert "| deals/specs.py | Filtro opcional por chipset |" in md

    # 2. Metadatos de riesgo y esfuerzo
    assert "**Riesgo:** medio (cambio en el prompt)" in md
    assert "**Esfuerzo de revisión estimado:** 2/5 (~15 min)" in md

    # 3. Resumen de comentarios
    assert "**Comentarios:**" in md
    assert "1 major" in md
    assert "1 nit (plegados)" in md

    # 4. Detalle de hallazgo major con sugerencia
    assert "### ⚠️ Comentarios de Revisión" in md
    assert "cogs/deals.py" in md
    assert "Segundo cmd_gangas sobrescribe al primero" in md
    assert "```diff" in md  # la sugerencia es un diff unificado: se muestra como diff

    # 5. Nits plegados en <details>
    assert "<details>" in md
    assert "<summary>" in md
    assert "Espacio redundante" in md

    # 6. Alerta de archivos no revisados
    assert "extra.py" in md


def test_render_json_structure_and_counts():
    """El json contiene el árbol walkthrough, counts por severidad y la lista de findings."""
    wt = _make_wt()
    findings = _make_findings()

    json_str = render_json(wt, findings)
    data = json.loads(json_str)

    assert "walkthrough" in data
    assert data["walkthrough"]["title"] == "## 📋 Walkthrough — 2 archivos, +15 / −4"
    assert len(data["walkthrough"]["file_changes"]) == 2

    assert "counts" in data
    assert data["counts"]["critical"] == 0
    assert data["counts"]["major"] == 1
    assert data["counts"]["minor"] == 0
    assert data["counts"]["nit"] == 1
    assert data["counts"]["total"] == 2

    assert "findings" in data
    assert len(data["findings"]) == 2
    assert data["findings"][0]["id"] == "jd-1"


def test_render_terminal_with_and_without_colors():
    """El formateador terminal muestra formato con ANSI cuando use_color=True y texto limpio cuando es False."""
    wt = _make_wt()
    findings = _make_findings()

    # Con color
    colored = render_terminal(wt, findings, use_color=True)
    assert "\033[" in colored
    assert "cogs/deals.py" in colored
    assert "MAJOR" in colored

    # Sin color (plano)
    plain = render_terminal(wt, findings, use_color=False)
    assert "\033[" not in plain
    assert "cogs/deals.py" in plain
    assert "MAJOR" in plain


def test_render_edge_case_zero_findings():
    """Sin hallazgos, renderiza mensaje de aprobación limpia."""
    wt = _make_wt()
    md = render_markdown(wt, findings=[])
    assert "0 comentarios" in md or "Sin hallazgos" in md or "Limpio" in md

    json_data = json.loads(render_json(wt, findings=[]))
    assert json_data["counts"]["total"] == 0
    assert json_data["findings"] == []

    plain = render_terminal(wt, findings=[], use_color=False)
    assert "Sin defectos" in plain or "Limpio" in plain or "0 comentarios" in plain


def test_render_without_walkthrough():
    """Permite renderizar únicamente la lista de hallazgos si el walkthrough es None."""
    findings = _make_findings()
    md = render_markdown(None, findings)
    assert "cogs/deals.py" in md
    assert "Segundo cmd_gangas sobrescribe al primero" in md

    json_data = json.loads(render_json(None, findings))
    assert json_data["walkthrough"] is None
    assert json_data["counts"]["total"] == 2
