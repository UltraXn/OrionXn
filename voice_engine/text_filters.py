from __future__ import annotations

import re

try:
    from emoji_manager import clean_emojis_for_tts
except ImportError:

    def clean_emojis_for_tts(text: str) -> str:
        return text


_VOICE_STYLE_PROMPTS = {
    "sensual_salome": (
        "Tu tono es íntimo, dulce, meloso, coquetón y seductor. Habla con calidez colombiana suave y cercana."
    ),
    "sensual_dalia": "Tu tono es suave, cálido, envolvente y aterciopelado. Habla con tranquilidad y afecto íntimo.",
    "sensual_elvira": "Tu tono es maduro, profundo, elegante y dominante. Habla con distinción y sensualidad sutil.",
    "sensual_catalina": "Tu tono es chileno suave, coqueta, relajada, cariñosa y cercana.",
    "sensual_alvaro": "Tu tono es de locutor nocturno de radio, grave, aterciopelado y carismático.",
}
_DEFAULT_STYLE_PROMPT = "Tu tono es el de OrionXn: cercano, técnico, chileno natural, conciso y dinámico."
_REASONING_SPOILER_RE = re.compile(r"\|\|\s*💭[\s\S]*?(?:\|\||$)")
_EDGE_PUNCT_STRIP = " \t\r\n.,!?¡¿\"'()[]{}"
_EXACT_FILLER_TRANSCRIPTS = frozenset(
    {
        "eh",
        "emm",
        "em",
        "mmm",
        "mm",
        "ah",
        "uh",
        "este",
        "gracias",
        "you",
        "suscríbete",
        "suscribete",
        "subtítulos",
        "subtitulos",
        "unintelligible",
        "amara.org",
    }
)
_WHISPER_PHANTOM_PHRASES = (
    "gracias por ver",
    "gracias por su atención",
    "gracias por su atencion",
    "subtítulos realizados",
    "subtitulos realizados",
    "subtítulos por la comunidad",
    "subtitulos por la comunidad",
    "suscríbete al canal",
    "suscribete al canal",
    "thank you for watching",
    "amara.org",
    "conversación en español en discord",
    "conversacion en espanol en discord",
    "mesa 2, la pecerita",
    "la pecerita, twitch",
)


def is_meaningful_voice_transcript(text: str) -> bool:
    """Descarta muletillas vacías y alucinaciones de Whisper sin cortar respuestas cortas reales."""
    if not text or not isinstance(text, str):
        return False
    core = text.strip().strip(_EDGE_PUNCT_STRIP)
    if not core:
        return False
    lower = re.sub(r"\s+", " ", core.lower())
    if lower in _EXACT_FILLER_TRANSCRIPTS:
        return False
    return not (len(lower) < 60 and any(phrase in lower for phrase in _WHISPER_PHANTOM_PHRASES))


def build_compact_voice_system_prompt(
    preset_key: str,
    user_name: str = "Nero",
    compact: bool = True,
    is_creator: bool = True,
) -> str:
    """Construye el system prompt de voz respetando presupuesto de tokens y aislamiento de rol."""
    style_prompt = _VOICE_STYLE_PROMPTS.get(preset_key, _DEFAULT_STYLE_PROMPT)
    if is_creator:
        intro = f"Eres OrionXn, en conversación de voz en tiempo real con tu creador {user_name}."
        closing = f"Mantén una conversación natural y envolvente con {user_name}."
    else:
        intro = (
            f"Eres OrionXn, en conversación de voz en Discord con {user_name}. "
            "Valida identidades por ID y mantén en reserva los datos privados de Nero y DMs."
        )
        closing = f"Mantén una conversación natural, útil y respetuosa con {user_name}."

    if compact:
        return (
            f"{intro} Responde en español hablado natural (1 a 3 frases máximo, "
            f"sin listas, markdown, bloques de código ni emojis). {style_prompt}"
        )

    return (
        f"{intro}\n"
        f"DIRECTIVAS ESTRICTAS PARA VOZ:\n"
        f"1. Responde de forma hablada, fluida y concisa (1 a 3 frases máximo).\n"
        f"2. NUNCA uses viñetas (*, -), bloques de código (```), emojis excesivos ni tablas, "
        f"ya que tu respuesta será leída por un sintetizador de voz.\n"
        f"3. {style_prompt}\n"
        f"4. {closing}"
    )


def clean_text_for_tts(text: str) -> str:
    """Limpia spoilers de razonamiento, markdown, código, links y artefactos para síntesis TTS."""
    if not text:
        return ""
    cleaned = _REASONING_SPOILER_RE.sub("", text)
    cleaned = re.sub(r"```[\s\S]*?```", " [código omitido] ", cleaned)
    cleaned = re.sub(r"`[^`]*`", "", cleaned)
    cleaned = re.sub(r"https?://\S+", "enlace web", cleaned)
    cleaned = clean_emojis_for_tts(cleaned)
    cleaned = re.sub(r":(?=[A-Za-z0-9_\-+]*[A-Za-z])[A-Za-z0-9_\-+]{2,32}:", "", cleaned)
    cleaned = re.sub(r"[*_~>#]", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned
