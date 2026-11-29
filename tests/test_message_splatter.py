from orion_bot import calculate_typing_delay, split_conversational_splatter


def test_split_preserves_code_blocks():
    code_text = "Aqui tienes el script:\n```python\nprint('hello')\n```"
    res = split_conversational_splatter(code_text)
    assert len(res) == 1
    assert "```python" in res[0]


def test_split_preserves_markdown_lists():
    list_text = "Opciones:\n- Opcion 1\n- Opcion 2"
    res = split_conversational_splatter(list_text)
    assert len(res) == 1
    assert "- Opcion 1" in res[0]


def test_split_preserves_long_text():
    long_text = "Esta es una explicacion detallada sobre la arquitectura. " * 10
    res = split_conversational_splatter(long_text)
    assert len(res) == 1


def test_split_preserves_casual_newlines_without_delimiter():
    # Sin delimitador explicito, los saltos de linea normales deben quedarse en un solo mensaje (no spammear)
    casual_text = "aguanta un toque\nya vi el error en oci, era un lock de sqlite"
    res = split_conversational_splatter(casual_text)
    assert len(res) == 1
    assert "aguanta un toque\nya vi el error" in res[0]


def test_split_splatters_explicit_delimiter():
    explicit_text = "ahora si, este es el primer mensaje\n---SPLIT---\ny este es el segundo jajaja"
    res = split_conversational_splatter(explicit_text)
    assert len(res) == 2
    assert res[0] == "ahora si, este es el primer mensaje"
    assert res[1] == "y este es el segundo jajaja"


def test_split_splatters_markdown_hr_delimiter():
    hr_text = "primer mensaje de prueba\n---\nsegundo mensaje de prueba"
    res = split_conversational_splatter(hr_text)
    assert len(res) == 2
    assert res[0] == "primer mensaje de prueba"
    assert res[1] == "segundo mensaje de prueba"


def test_split_auto_corrects_inverted_first_second_order():
    inverted_text = (
        "y este es el segundo jajaja, ahora sí quedaron como dos mensajes de verdad en el chat\n"
        "---SPLIT---\n"
        "ahora si, este es el primer mensaje que te llega por separado al canal"
    )
    res = split_conversational_splatter(inverted_text)
    assert len(res) == 2
    assert "primer mensaje" in res[0]
    assert "segundo jajaja" in res[1]


def test_calculate_typing_delay_clamps():
    d_short = calculate_typing_delay("hola")
    assert 0.5 <= d_short <= 1.0

    d_long = calculate_typing_delay(
        "esta es una oracion medianamente larga para calcular el tiempo que un humano demoraria en tipear esto en discord"
    )
    assert 1.5 <= d_long <= 2.5


def test_split_delegates_to_pacing_engine_on_natural_quiebre():
    text = "costó sacarlo pero agarró jaja\n¿y si lo probamos en staging primero?"
    res = split_conversational_splatter(text)
    assert len(res) == 2
    assert "costó sacarlo" in res[0]
    assert "¿y si lo probamos" in res[1]


def test_split_stays_single_on_continuous_argument():
    text = "eso pasa porque el token expiró en oci y la sesión se cerró"
    res = split_conversational_splatter(text)
    assert len(res) == 1


def test_split_respects_user_calm_context():
    text = "de una hermano, anotado\n¿en qué andamos hoy?"
    res = split_conversational_splatter(text, user_prompt="tranqui, en un solo mensaje")
    assert len(res) == 1
