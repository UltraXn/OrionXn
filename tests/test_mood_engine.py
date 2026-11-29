#!/usr/bin/env python3
"""
Unit tests for Orion Mood & Personality Engine 2.0
"""

import sys
import tempfile
from pathlib import Path

# Agregar raíz al path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Asegurar encoding UTF-8 en Windows stdout
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import contextlib

from mood_engine import MOOD_EMOJIS, MoodEngine, MoodType


def test_mood_engine_lifecycle():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        temp_db = Path(tf.name)

    try:
        engine = MoodEngine(db_path=temp_db)

        # 1. Verificar estado inicial
        state = engine.get_current_state()
        assert state["current_mood"] in MOOD_EMOJIS
        assert 0.0 <= state["energy"] <= 1.0
        assert 0.0 <= state["patience"] <= 1.0
        print("✅ Estado inicial validado")

        # 2. Verificar afinidad por defecto según RBAC
        # Nero (Nivel 0)
        nero_aff = engine.get_user_affinity(256492108041551873, "Nero")
        assert nero_aff["trust_level"] == 0
        assert nero_aff["confianza"] == 100
        assert nero_aff["lealtad"] == 100
        print("✅ Afinidad de Nero validada (Lealtad 100)")

        # Desconocido / Comunidad (Nivel 3)
        stranger_aff = engine.get_user_affinity(999999999, "RandomGuy")
        assert stranger_aff["trust_level"] == 3
        assert stranger_aff["confianza"] == 50
        print("✅ Afinidad inicial de comunidad validada")

        # 3. Evaluación y actualización de estado
        # Mensaje técnico -> Debe derivar a FOCUS
        eval_result = engine.evaluate_and_update(
            user_id=256492108041551873,
            username="Nero",
            content="Orion, revisa este bug en FastAPI y optimiza la query SQL en Docker",
            channel_name="dev-chat",
        )
        assert eval_result["current_mood"] == MoodType.FOCUS
        assert eval_result["user_lealtad"] == 100
        print("✅ Detección de FOCUS y conservación de lealtad de Nero validada")

        # 4. Probar bóveda episódica (Anécdotas + FTS5)
        anecdote_id = engine.add_anecdote(
            user_id=256492108041551873,
            username="Nero",
            context="Cuando casi se quema el cluster por un bug de concurrencia en SQLite",
            punchline="Nero inventó SmartMerger a las 4 AM y salvó el repo",
            tags="sqlite, smartmerger, bug, cluster",
            sentiment="epic",
        )
        assert anecdote_id > 0
        print(f"✅ Anécdota añadida con ID {anecdote_id}")

        # Recuperar anécdota relevante por FTS5
        retrieved = engine.retrieve_relevant_anecdote("Oye Orion te acuerdas del bug en SQLite y el cluster?")
        assert retrieved is not None
        assert "SmartMerger" in retrieved["punchline"]
        print(f"✅ Búsqueda FTS5 recuperó anécdota: '{retrieved['context']}'")

        # 5. Inyección en Prompt
        prompt = engine.build_prompt_injection(
            user_id=256492108041551873,
            username="Nero",
            content="Vamos a solucionar el bug en SQLite con SmartMerger",
            channel_name="dev",
        )
        assert "[ESTADO DE ÁNIMO Y DIRECTIVA PSICOLÓGICA ACTIVA]" in prompt
        assert "Nero" in prompt
        assert "Matriz de Afinidad" in prompt
        assert "[RECUERDO EPISÓDICO / ANÉCDOTA EVOCADA]" in prompt
        print("✅ Inyección de Prompt completa validada")

        # 6. Override manual
        assert engine.set_manual_override("SARCASTIC", 0.9, 0.8)
        forced_state = engine.get_current_state()
        assert forced_state["current_mood"] == "SARCASTIC"
        assert forced_state["manual_override"] is True
        engine.clear_manual_override()
        assert engine.get_current_state()["manual_override"] is False
        print("✅ Manual Override y Reset validados")

        print("\n🎉 TODOS LOS TESTS DE MOOD ENGINE PASARON EXITOSAMENTE!")

    finally:
        if temp_db.exists():
            with contextlib.suppress(Exception):
                temp_db.unlink()


if __name__ == "__main__":
    test_mood_engine_lifecycle()
