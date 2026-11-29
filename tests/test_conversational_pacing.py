from initiative.conversational_pacing import ConversationalPacingEngine, PacingContext


def test_pacing_preserves_technical_code_and_lists():
    engine = ConversationalPacingEngine()
    code = "mira el script:\n```python\nprint(1)\n```"
    dec = engine.analyze(code)
    assert dec.should_split is False
    assert len(dec.segments) == 1
    assert "inviolable" in dec.reason


def test_pacing_inhibits_on_causal_explanation():
    engine = ConversationalPacingEngine()
    text = "no arrancó el bot porque el puerto 5050 estaba ocupado y falló el socket"
    dec = engine.analyze(text)
    assert dec.should_split is False
    assert len(dec.segments) == 1
    assert "causal" in dec.reason


def test_pacing_detects_reaction_to_question_shift():
    engine = ConversationalPacingEngine()
    text = "de una hermano, anotado\n¿en qué andamos hoy?"
    dec = engine.analyze(text)
    assert dec.should_split is True
    assert len(dec.segments) == 2
    assert "anotado" in dec.segments[0]
    assert "¿en qué andamos" in dec.segments[1]
    assert "discourse_act_shift" in dec.reason


def test_pacing_detects_topic_pivot():
    engine = ConversationalPacingEngine()
    text = "ya quedó listo el docker en oci\noye, a todo esto, viste el stream de killu?"
    dec = engine.analyze(text)
    assert dec.should_split is True
    assert len(dec.segments) == 2
    assert "discourse_act_shift" in dec.reason


def test_pacing_inhibits_when_user_asks_for_calm():
    engine = ConversationalPacingEngine()
    ctx = PacingContext(user_message="tranqui, no sigas demostrándolo")
    text = "jajaja dale, anotado\n¿en qué andamos hoy?"
    dec = engine.analyze(text, ctx=ctx)
    assert dec.should_split is False
    assert "calm" in dec.reason


def test_pacing_inhibits_even_with_explicit_split_when_user_complains():
    engine = ConversationalPacingEngine()
    ctx1 = PacingContext(user_message="no es necesario que sigas demostrandolo, tranqui")
    text = "de una jajaja, anotado\n---SPLIT---\n¿en qué andamos hoy?"
    dec1 = engine.analyze(text, ctx=ctx1)
    assert dec1.should_split is False
    assert "calm" in dec1.reason
    assert "---SPLIT---" not in dec1.segments[0]

    ctx2 = PacingContext(user_message="¿porque lo sigues haciendo? xD")
    dec2 = engine.analyze(text, ctx=ctx2)
    assert dec2.should_split is False
    assert "calm" in dec2.reason
    assert "---SPLIT---" not in dec2.segments[0]


def test_pacing_respects_explicit_delimiter():
    engine = ConversationalPacingEngine()
    text = "primer mensaje de prueba\n---SPLIT---\nsegundo mensaje"
    dec = engine.analyze(text)
    assert dec.should_split is True
    assert len(dec.segments) == 2
    assert "explicit_delimiter" in dec.reason
