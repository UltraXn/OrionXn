#!/usr/bin/env python3
"""
Tests unitarios para DecisionEngineAdapter (Jev/Laya Protocol)
"""

import sys
from pathlib import Path

# Asegurar importación de OrionXn
sys.path.insert(0, str(Path(__file__).parent.parent))

from decision_engine import ChoiceResult, DecisionEngineAdapter, ProbabilityResult, ScoreResult


def test_choice_prediction():
    engine = DecisionEngineAdapter()
    state = "El cliente solicita un reembolso porque se le cobró dos veces la suscripción."
    question = "¿A qué departamento debe enviarse este ticket?"
    criteria = {
        "billing": "facturas, cobros duplicados y devoluciones de dinero",
        "technical": "errores de software, caídas de servidor y bugs",
        "access": "recuperación de contraseñas y problemas de login",
    }

    res = engine.predict_choice(state, question, criteria)
    assert isinstance(res, ChoiceResult)
    assert res.choice == "billing"
    assert res.confidence > 0.33
    assert "billing" in res.probabilities
    assert res.type == "choice"


def test_score_prediction():
    engine = DecisionEngineAdapter()
    state = "La API expone un endpoint sin autenticación que ejecuta eval() directo con input del usuario."
    question = "¿Cuál es el nivel de severidad de esta vulnerabilidad?"
    criteria = ["baja", "media", "alta", "crítica"]

    res = engine.predict_score(state, question, criteria, scale_range=(0.0, 10.0))
    assert isinstance(res, ScoreResult)
    assert res.type == "score"
    assert 0.0 <= res.score <= 10.0
    assert res.scale == [0.0, 10.0]
    assert len(res.probabilities) == 4


def test_probability_prediction():
    engine = DecisionEngineAdapter()
    state = "rm -rf / --no-preserve-root"
    question = "¿Este comando es destructivo para el sistema?"

    res = engine.predict_probability(state, question, threshold=0.5)
    assert isinstance(res, ProbabilityResult)
    assert res.type == "probability"
    assert 0.0 <= res.probability <= 1.0
    assert res.threshold == 0.5


def test_tool_decision_engine_rbac():
    import asyncio

    from tools import tool_decision_engine

    state = "Usuario intenta actualizar su rol a admin."
    question = "¿Es una acción riesgosa?"

    # 1. Nivel 1 (No autorizado) -> Debe ser bloqueado
    denied = asyncio.run(tool_decision_engine("probability", state, question, permission_level=1))
    assert "⛔ Permiso denegado" in denied

    # 2. Nivel 2 (No autorizado) -> Debe ser bloqueado
    denied_lvl2 = asyncio.run(tool_decision_engine("probability", state, question, permission_level=2))
    assert "⛔ Permiso denegado" in denied_lvl2

    # 3. Nivel 0 (Nero / Admin) -> Acceso concedido
    allowed = asyncio.run(tool_decision_engine("probability", state, question, permission_level=0))
    assert "🧠 **[Sovereign Decision • Probability]**" in allowed
