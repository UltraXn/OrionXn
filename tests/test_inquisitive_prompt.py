"""Tests para la directiva de pensamiento crítico y cierre inquisitivo en el system prompt."""

from orion_bot import build_dynamic_context_block


def test_inquisitive_directive_injected_for_creator():
    # permission_level = 0 (Nero / Creator)
    ctx = build_dynamic_context_block(
        permission_level=0,
        user_name="Nero",
        user_id=256492108041551873,
    )
    assert "[🧠 DIRECTIVA DE PENSAMIENTO CRÍTICO Y CIERRE INQUISITIVO (PILAR 4)]" in ctx
    assert "Cero condescendencia ni validación ciega" in ctx
    assert "Cierre inquisitivo" in ctx


def test_inquisitive_directive_omitted_for_non_creator():
    # permission_level = 2 (Usuario estándar)
    ctx = build_dynamic_context_block(
        permission_level=2,
        user_name="RandomUser",
        user_id=123456789,
    )
    assert "[🧠 DIRECTIVA DE PENSAMIENTO CRÍTICO Y CIERRE INQUISITIVO (PILAR 4)]" not in ctx
