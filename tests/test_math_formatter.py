from orion_bot import _sanitize_outgoing_message_text, format_latex_to_discord


class DummyDestination:
    guild = None


def test_screenshot_trajectory_formulas():
    # 1. Velocidades iniciales
    raw_v = r"$v_{0x} = 40 \cdot \cos(30^\circ) \approx 34.64 \text{ m/s}$"
    clean_v = format_latex_to_discord(raw_v)
    assert "$" not in clean_v
    assert r"\cdot" not in clean_v
    assert r"\cos" not in clean_v
    assert r"\approx" not in clean_v
    assert r"\text" not in clean_v
    assert "v₀ₓ" in clean_v
    assert "30°" in clean_v
    assert "·" in clean_v
    assert "≈ 34.64 m/s" in clean_v

    # 2. Fracciones
    raw_t = r"$t = \frac{x}{v_{0x}} = \frac{50}{34.64} \approx 1.443 \text{ s}$"
    clean_t = format_latex_to_discord(raw_t)
    assert "$" not in clean_t
    assert r"\frac" not in clean_t
    assert "t = x / v₀ₓ = 50 / 34.64 ≈ 1.443 s" in clean_t or "t = (x / v₀ₓ)" in clean_t

    # 3. Altura y exponentes
    raw_y = r"$y = v_{0y} \cdot t - \frac{1}{2} g t^2$"
    clean_y = format_latex_to_discord(raw_y)
    assert "$" not in clean_y
    assert "v₀ᵧ" in clean_y
    assert "t²" in clean_y
    assert "1/2" in clean_y or "(1/2)" in clean_y

    # 4. Bold en math
    raw_bold = r"$\mathbf{18.66 \text{ m}}$"
    clean_bold = format_latex_to_discord(raw_bold)
    assert "**18.66 m**" in clean_bold
    assert "$" not in clean_bold


def test_greek_and_roots():
    raw = r"$\Delta x = \sqrt{a^2 + b^2} \cdot \theta \pm \pi$"
    clean = format_latex_to_discord(raw)
    assert "$" not in clean
    assert "Δ" in clean
    assert "√(a² + b²)" in clean
    assert "·" in clean
    assert "θ" in clean
    assert "±" in clean
    assert "π" in clean


def test_code_block_preservation():
    raw_code = "Aquí un script:\n```bash\necho $USER\nVAR=$1\n```\nY aquí física: $E = mc^2$"
    clean = format_latex_to_discord(raw_code)
    assert "echo $USER" in clean
    assert "VAR=$1" in clean
    assert "E = mc²" in clean


def test_currency_not_corrupted():
    text = "El costo es de $50 o tal vez $100 dólares por unidad."
    clean = format_latex_to_discord(text)
    assert clean == text


def test_integration_in_sanitize_outgoing_message_text():
    raw_msg = r"La velocidad es $v_{0x} = 40 \cdot \cos(30^\circ) \text{ m/s}$."
    sanitized, chunks = _sanitize_outgoing_message_text(raw_msg, DummyDestination(), is_creator_private_dm=False)
    assert "$" not in sanitized
    assert "v₀ₓ" in sanitized
    assert "30°" in sanitized
    assert "40 · cos" in sanitized


def test_full_screenshot_message():
    raw_message = (
        "Asumiendo condiciones ideales (sin resistencia del aire y considerando el punto de disparo a nivel del suelo, $y0 = 0$):\n\n"
        "Golpea la pared a aproximadamente 18.66 metros de altura (usando $g = 9.8 \\text{ m/s}^2$) o 18.65 m (con $g = 9.81 \\text{ m/s}^2$).\n\n"
        "El desglose rápido:\n\n"
        "1. Velocidades iniciales:\n"
        "• $v_{0x} = 40 \\cdot \\cos(30^\\circ) \\approx 34.64 \\text{ m/s}$\n"
        "• $v_{0y} = 40 \\cdot \\sin(30^\\circ) = 20.00 \\text{ m/s}$\n\n"
        "2. Tiempo de impacto en la pared ($x = 50\\text{ m}$):\n"
        "• $t = \\frac{x}{v_{0x}} = \\frac{50}{34.64} \\approx 1.443 \\text{ s}$\n\n"
        "3. Altura ($y$):\n"
        "• $y = v_{0y} \\cdot t - \\frac{1}{2} g t^2$\n"
        "• $y = (20 \\cdot 1.443) - \\frac{1}{2} (9.8)(1.443)^2$\n"
        "• $y \\approx 28.87 - 10.21 = \\mathbf{18.66 \\text{ m}}$\n\n"
        "(Nota: si consideras $g = 10 \\text{ m/s}^2$ para cálculos rápidos de colegio o PSU/PAES, da 18.45 m)."
    )
    formatted = format_latex_to_discord(raw_message)
    assert "$" not in formatted
    assert r"\frac" not in formatted
    assert r"\cdot" not in formatted
    assert r"\approx" not in formatted
    assert r"\text" not in formatted
    assert r"\cos" not in formatted
    assert r"\sin" not in formatted
    assert "y₀ = 0" in formatted
    assert "v₀ₓ" in formatted
    assert "v₀ᵧ" in formatted
    assert "30°" in formatted
    assert "t²" in formatted
    assert "(1.443)²" in formatted
    assert "**18.66 m**" in formatted
