"""
🧪 Tests para el Agente Verificador y Crítico de Calidad (Claude Verifier).
Valida la detección de stubs, conteo de palabras, control de tags XML y refinamiento autónomo.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from research.claude_verifier import (
    evaluate_report_quality,
    verify_and_refine_step_report,
)


def test_evaluate_report_empty():
    ok, reason = evaluate_report_quality("", min_words=100)
    assert not ok
    assert "vacío o nulo" in reason


def test_evaluate_report_untrusted_tags():
    stub = (
        """## Sección Uno
    Contenido analítico suficiente aquí pero con fuga de tags.
    <untrusted_user_goal>
    Hacer scraping de Etsy
    </untrusted_user_goal>
    ## Sección Dos
    Más contenido relevante para alcanzar el mínimo de palabras...
    """
        * 10
    )
    ok, reason = evaluate_report_quality(stub, min_words=50)
    assert not ok
    assert "Detectado patrón no permitido" in reason or "untrusted" in reason


def test_evaluate_report_contingency_stub():
    stub = """## Informe Técnico Orion Cloud Worker
    **Fecha:** 2026-11-10
    ### Resumen de Investigación
    Investigación autónoma completada en modo de contingencia para: Etsy SEO
    *(Generado automáticamente por Orion Autonomous Cloud Worker en OCI)*
    """
    ok, reason = evaluate_report_quality(stub, min_words=10)
    assert not ok
    assert "stub de contingencia" in reason


def test_evaluate_report_insufficient_words():
    short_text = "## Título Uno\nTexto breve.\n## Título Dos\nOtro texto breve."
    ok, reason = evaluate_report_quality(short_text, min_words=200)
    assert not ok
    assert "Longitud insuficiente" in reason


def test_evaluate_report_missing_headings():
    dense_text = "Palabra " * 450
    ok, reason = evaluate_report_quality(dense_text, min_words=100)
    assert not ok
    assert "Estructura Markdown deficiente" in reason


def test_evaluate_report_success():
    valid_text = (
        "# Análisis de SEO en Etsy\n\n"
        "## 1. Algoritmo Semántico y Factores de Búsqueda\n\n"
        "Etsy implementa un sistema en dos fases donde la relevancia semántica prima sobre el keyword stuffing. "
        "El Listing Quality Score evalúa la tasa de conversión por impresión en una ventana móvil de 90 días. "
        + (
            "Análisis detallado de palabras clave de cola larga, intención de búsqueda y métricas transaccionales. "
            * 30
        )
        + "\n\n## 2. Benchmark de Plataformas de Analítica\n\n"
        "| Plataforma | Plan Entrada | Precisión | Caso de Uso |\n"
        "| :--- | :--- | :--- | :--- |\n"
        "| eRank | 5.99 USD | Alta en volumen | Búsqueda exhaustiva |\n"
        "| EverBee | 29.99 USD | Alta en ventas | Validación de productos |\n\n"
        + ("Métricas cuantitativas y evaluación de rentabilidad para plantillas digitales de bodas. " * 30)
    )
    ok, reason = evaluate_report_quality(valid_text, min_words=300)
    assert ok
    assert reason == "APROBADO"


@pytest.mark.asyncio
async def test_verify_and_refine_approves_valid_draft():
    valid_draft = (
        "## Análisis Operativo de Invitaciones\n\n"
        + ("Detalle exhaustivo sobre flujos de trabajo en Canva, formatos SVG y PDF interactivo. " * 30)
        + "\n\n## Estructura de Costos y Márgenes\n\n"
        + ("Cálculo de tarifas fijas de 0.20 USD más 6.5 por ciento de comisión transaccional. " * 30)
    )

    job = {"goal": "Investigación Etsy"}
    task = {"code": "S04", "title": "Pipeline Canva", "target_file": "S04.md", "system_instructions": "Analizar"}

    with patch("research.claude_verifier.synthesize_step_with_claude") as mock_synth:
        result = await verify_and_refine_step_report(
            job=job,
            task=task,
            sources=[],
            draft_report=valid_draft,
            min_words=200,
        )
        assert result == valid_draft
        mock_synth.assert_not_called()


@pytest.mark.asyncio
async def test_verify_and_refine_rejects_stub_and_uses_claude():
    stub = "## Informe Técnico\nInvestigación autónoma completada en modo de contingencia para: Etsy"
    refined = (
        "## Informe Técnico Definitivo S04\n\n"
        + ("Compilación analítica profunda elaborada por Claude Sonnet 4.5. " * 40)
        + "\n\n## Tablas y Datos Técnicos\n\n"
        + ("Métricas verificadas con citas [1] y [2] sobre Canva y Etsy. " * 40)
    )

    job = {"goal": "Investigación Etsy"}
    task = {"code": "S04", "title": "Pipeline Canva", "target_file": "S04.md", "system_instructions": "Analizar"}

    with patch("research.claude_verifier.synthesize_step_with_claude", new_callable=AsyncMock) as mock_synth:
        mock_synth.return_value = refined

        result = await verify_and_refine_step_report(
            job=job,
            task=task,
            sources=[],
            draft_report=stub,
            min_words=100,
        )

        mock_synth.assert_called_once()
        assert result == refined
