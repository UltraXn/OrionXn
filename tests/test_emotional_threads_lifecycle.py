"""Hilos emocionales: se cierran tras un seguimiento inyectado o al caducar a los 7 días."""

import sqlite3
import time

import pytest

from mood_engine import MoodEngine, MoodType

USER = 4242
HORA = 3600


@pytest.fixture
def engine(tmp_path, monkeypatch):
    eng = MoodEngine(db_path=tmp_path / "mood_test.db")
    estado = {"mood": MoodType.CHILL}

    def fake_state(user_id, username, content, channel_name=""):
        return {
            "current_mood": estado["mood"],
            "trust_level": 2,
            "emoji": "",
            "energy": 0.5,
            "patience": 0.5,
            "user_paciencia": 80,
            "user_confianza": 80,
            "user_sarcasmo": 10,
            "user_lealtad": 80,
        }

    monkeypatch.setattr(eng, "evaluate_and_update", fake_state)
    monkeypatch.setattr(eng, "retrieve_relevant_anecdote", lambda content, user_id: None)
    return eng, estado


def _abrir_hilo(eng, edad_s):
    tid = eng.record_emotional_thread(USER, "ana", "trabajo", "vulnerabilidad", "estresada por el trabajo")
    conn = sqlite3.connect(str(eng.db_path), timeout=30.0)
    conn.execute("UPDATE orion_emotional_threads SET created_at_ts = ? WHERE id = ?", (time.time() - edad_s, tid))
    conn.commit()
    conn.close()
    return tid


def _estado(eng, tid):
    conn = sqlite3.connect(str(eng.db_path), timeout=30.0)
    row = conn.execute("SELECT status FROM orion_emotional_threads WHERE id = ?", (tid,)).fetchone()
    conn.close()
    return row[0]


def test_seguimiento_se_inyecta_una_sola_vez_y_cierra_el_hilo(engine):
    eng, _ = engine
    tid = _abrir_hilo(eng, 13 * HORA)

    primera = eng.build_prompt_injection(USER, "ana", "hola", "general")
    segunda = eng.build_prompt_injection(USER, "ana", "hola de nuevo", "general")

    assert "SEGUIMIENTO EMOCIONAL" in primera
    assert "SEGUIMIENTO EMOCIONAL" not in segunda
    assert _estado(eng, tid) == "RESOLVED"


def test_hilo_reciente_no_se_inyecta_ni_se_cierra(engine):
    eng, _ = engine
    tid = _abrir_hilo(eng, 1 * HORA)

    texto = eng.build_prompt_injection(USER, "ana", "hola", "general")

    assert "SEGUIMIENTO EMOCIONAL" not in texto
    assert _estado(eng, tid) == "OPEN"


def test_hilo_sin_tono_propicio_no_se_cierra_antes_de_7_dias(engine):
    eng, estado = engine
    estado["mood"] = MoodType.FOCUS
    tid = _abrir_hilo(eng, 3 * 24 * HORA)

    eng.build_prompt_injection(USER, "ana", "revisa este bug", "dev")

    assert _estado(eng, tid) == "OPEN"


def test_hilo_caduca_a_los_7_dias_aunque_no_haya_seguimiento(engine):
    eng, estado = engine
    estado["mood"] = MoodType.FOCUS
    tid = _abrir_hilo(eng, 8 * 24 * HORA)

    texto = eng.build_prompt_injection(USER, "ana", "revisa este bug", "dev")

    assert "SEGUIMIENTO EMOCIONAL" not in texto
    assert _estado(eng, tid) == "RESOLVED"
