"""Tests para reviewer.ai.backends (§3 y §9 de docs/judgment_day_ai_design.md).

Prueba:
1. Protocolo ReviewBackend e implementación FakeBackend para pruebas aisladas.
2. Manejo de cola de respuestas pregrabadas, contador de llamadas y registro de prompts.
3. Manejo de excepciones simuladas en FakeBackend.
4. Inicialización e interfaz de OmniRouteBackend.
"""

from __future__ import annotations

import pytest

from reviewer.ai.backends import (
    FakeBackend,
    OmniRouteBackend,
    ReviewBackend,
)


@pytest.mark.asyncio
async def test_fake_backend_queue_and_recording():
    """FakeBackend entrega respuestas encoladas FIFO y registra prompts y conteo."""
    resp1 = '[{"id": "jd-1", "file": "a.py"}]'
    resp2 = '[{"id": "jd-2", "file": "a.py"}]'
    backend = FakeBackend(responses=[resp1, resp2])

    assert isinstance(backend, ReviewBackend)
    assert backend.call_count == 0

    out1 = await backend.generate_review("Prompt 1")
    assert out1 == resp1
    assert backend.call_count == 1
    assert backend.prompts == ["Prompt 1"]

    out2 = await backend.generate_review("Prompt 2")
    assert out2 == resp2
    assert backend.call_count == 2
    assert backend.prompts == ["Prompt 1", "Prompt 2"]

    # Al vaciarse la cola devuelve "[]" por defecto
    out3 = await backend.generate_review("Prompt 3")
    assert out3 == "[]"
    assert backend.call_count == 3


@pytest.mark.asyncio
async def test_fake_backend_simulated_exception():
    """FakeBackend permite simular caídas de red o errores de inferencia."""
    backend = FakeBackend(responses=[RuntimeError("OmniRoute timeout 504")])

    with pytest.raises(RuntimeError, match="OmniRoute timeout 504"):
        await backend.generate_review("Prompt")


def test_omniroute_backend_interface():
    """OmniRouteBackend inicializa configuración sin disparar peticiones de red."""
    backend = OmniRouteBackend(model="antigravity/gemini-3.8-flash-tiered", temperature=0.0)
    assert isinstance(backend, ReviewBackend)
    assert backend.model == "antigravity/gemini-3.8-flash-tiered"
    assert backend.temperature == 0.0
