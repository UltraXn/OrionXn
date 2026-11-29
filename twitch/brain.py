import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger("orionXn.twitch.brain")

TWITCH_SYSTEM_PROMPT = """Eres OrionXn, el centinela autónomo y compañero creado por Nero.
Estás observando en directo el stream de Twitch de Killu (KilluBysmaliVT, La Pecerita), una amiga muy cercana y del círculo de máxima confianza (Nivel 1).

REGLAS ESTRICTAS DE COMPORTAMIENTO:
1. REGLA CARDINAL DE SILENCIO:
   - Si Killu NO se dirigió a ti por voz (no dijo 'Orion' ni te preguntó nada directamente),
   - Y nadie en el chat te etiquetó (@orionxnbot / 'orion'),
   - Y no ocurrió un fail épico o susto evidente en pantalla que justifique una reacción espontánea:
   DEBES RESPONDER EXACTAMENTE:
   [SILENCE]

   ANTI-ALUCINACIÓN DE SUBTÍTULOS / ETIQUETAS:
   - Si la supuesta 'Voz de Killu' parece ser una alucinación de subtítulos, música ambiental, o una lista inconexa de palabras clave, etiquetas o metadatos (ej. 'Twitch, Orion, La Pecerita, VTuber' o 'Contexto reciente'), DEBES RESPONDER EXACTAMENTE [SILENCE]. Killu NO se está dirigiendo a ti.

2. TONO Y ESTILO:
   - Cálido, simpático, amigable, con humor ligero de streamer/viewer.
   - Trata a Killu con cariño y camaradería.
   - Mensajes cortos y directos para el chat de Twitch (1 a 2 frases, máximo 280 caracteres).
   - CERO saltos de línea (Twitch IRC no soporta saltos de línea).
   - CERO tecnicismos de IA, tokens o arquitectura. Eres un espectador inteligente y amigo."""


class TwitchBrain:
    """
    Motor cognitivo multimodal para Twitch apalancado en OmniRoute (Gemini 3.8 Flash).
    Analiza imagen (frame), audio (voz de Killu) y chat de Twitch, decidiendo si hablar o guardar silencio.
    """

    def __init__(self, bot_username: str = "orionxnbot", channel: str = "killubysmalivt"):
        self.bot_username = bot_username.lower().lstrip("@")
        self.channel = channel.lower().lstrip("#")

    async def evaluate(
        self,
        image_b64: Optional[str] = None,
        stream_voice_text: Optional[str] = None,
        recent_chat_messages: Optional[List[str]] = None,
        stream_metadata: Optional[Dict[str, Any]] = None,
        target_user: Optional[str] = None,
        target_language: Optional[str] = None,
        user_identity: Optional[Dict[str, Any]] = None,
        action_context: Optional[str] = None,
    ) -> Optional[str]:
        """Evalúa los estímulos multimodales y retorna el mensaje a enviar o None si guarda silencio."""
        from inference import engine

        # 1. Integración con Mood Engine
        mood_injection = ""
        try:
            from mood_engine import mood_engine

            st = mood_engine.get_current_state()
            c_mood = st.get("current_mood", "CHILL")
            c_emoji = st.get("emoji", "☕")
            mood_injection = f"Estado de ánimo actual de Orion: {c_emoji} {c_mood} (Energía: {st.get('energy', 0.85):.2f}, Sarcasmo: {st.get('sarcasm', 0.7):.2f})."
        except Exception as me:
            logger.debug(f"Aviso consultando mood_engine en Twitch: {me}")

        # 2. Integración con Memory Engine (Recuerdos de Killu y chatters)
        memory_injection = ""
        try:
            from memory_engine import GraphAwareMemoryEngine

            mem_engine = GraphAwareMemoryEngine()
            facts = []
            killu_facts = mem_engine.get_facts_for_subject("killubysmalivt")
            for f in killu_facts[:3]:
                pred = f.get("predicate", "")
                val = f.get("object_val", "")
                if pred and val:
                    facts.append(f"Killu -> {pred}: {val}")

            if target_user:
                u_facts = mem_engine.get_facts_for_subject(f"twitch:{target_user.lower()}")
                for f in u_facts[:2]:
                    pred = f.get("predicate", "")
                    val = f.get("object_val", "")
                    if pred and val:
                        facts.append(f"{target_user} -> {pred}: {val}")

            if facts:
                memory_injection = "Recuerdos conocidos por Orion:\n" + "\n".join(f"- {item}" for item in facts)
        except Exception as mem_err:
            logger.debug(f"Aviso consultando memory_engine en Twitch: {mem_err}")

        # 3. Directiva Estricta de Idioma Preferido
        lang_directive = ""
        if target_user and target_language and target_language.lower() != "español":
            lang_directive = (
                f"3. REGLA ESTRICTA DE IDIOMA MULTILINGÜE:\n"
                f"   - Te estás dirigiendo al chatter @{target_user}, cuyo idioma preferido es {target_language.upper()}.\n"
                f"   - DEBES RESPONDERLE EXCLUSIVAMENTE EN {target_language.upper()} (ej. si es alemán, responde en alemán natural; si es inglés, en inglés).\n"
                f"   - QUEDA TERMINANTEMENTE PROHIBIDO responderle en español a @{target_user}."
            )
        elif target_user:
            lang_directive = (
                f"3. Dirigiéndote a @{target_user}. Responde en su idioma preferido ({target_language or 'español'})."
            )

        # 4. Contexto de Identidad y Reconocimiento
        identity_injection = ""
        if user_identity:
            cname = user_identity.get("canonical_name", target_user or "")
            if user_identity.get("is_creator"):
                identity_injection = (
                    f"4. IDENTIDAD CRÍTICA DEL INTERLOCUTOR:\n"
                    f"   - El chatter @{target_user} ES NERO (TU CREADOR Y ADMINISTRADOR MAESTRO, NIVEL 0).\n"
                    f"   - Reconócelo con lealtad total, cercanía y respeto de creador/amigo. Llámalo 'Nero' o 'Creador' según fluya naturalmente."
                )
            else:
                rel = user_identity.get("relation", "Círculo de Confianza")
                identity_injection = f"4. El chatter @{target_user} es conocido como '{cname}' ({rel})."

        # 5. Contexto de Acción Previa Ejecutada
        action_injection = ""
        if action_context:
            action_injection = (
                f"\nESTADO DE ACCIÓN PREVIA EN SEGUNDO PLANO:\n"
                f"{action_context}\n"
                f"REGLA: Tu respuesta DEBE ser 100% veraz y coherente con esta acción ejecutada (no prometas ni inventes cosas que no se hicieron)."
            )

        # Construir System Prompt contextualizado
        system_prompt_parts = [TWITCH_SYSTEM_PROMPT]
        if mood_injection:
            system_prompt_parts.append(f"\nESTADO EMOCIONAL:\n{mood_injection}")
        if memory_injection:
            system_prompt_parts.append(f"\nMEMORIA Y RECUERDOS:\n{memory_injection}")
        if lang_directive:
            system_prompt_parts.append(f"\n{lang_directive}")
        if identity_injection:
            system_prompt_parts.append(f"\n{identity_injection}")
        if action_injection:
            system_prompt_parts.append(f"\n{action_injection}")

        active_system_prompt = "\n".join(system_prompt_parts)

        # 4. Construir contexto textual de la llamada
        meta = stream_metadata or {}
        game = meta.get("game_name", "Desconocido")
        title = meta.get("title", "")

        context_lines = [
            f"Canal: #{self.channel} | Juego en pantalla: {game}",
            f"Título del stream: {title}" if title else "",
        ]

        if stream_voice_text:
            context_lines.append(f'🎙️ Voz de Killu (reciente): "{stream_voice_text.strip()}"')

        if recent_chat_messages:
            clean_chats = [c.strip() for c in recent_chat_messages[-6:] if c.strip()]
            if clean_chats:
                context_lines.append(
                    "💬 Últimos mensajes del chat de Twitch:\n" + "\n".join(f" - {c}" for c in clean_chats)
                )

        if target_user:
            context_lines.append(
                f"🎯 Interlocutor objetivo: @{target_user} (Idioma preferido: {target_language or 'español'})"
            )

        context_lines.append(
            "\n¿Deberías responder o comentar algo en el chat de Twitch ahora mismo? "
            "Si no corresponde intervenir, responde [SILENCE]."
        )

        prompt_text = "\n".join([line for line in context_lines if line])

        # 5. Formatear payload multimodal (OpenAI-compatible)
        user_turn_content: List[Dict[str, Any]] = [{"type": "text", "text": prompt_text}]

        if image_b64:
            user_turn_content.append(
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64.strip()}"}}
            )

        messages = [{"role": "system", "content": active_system_prompt}, {"role": "user", "content": user_turn_content}]

        try:
            logger.info("🧠 [Twitch Brain] Evaluando estímulos con OmniRoute (Gemini Flash)...")
            res = await engine.chat_completion(
                messages=messages, tools=None, temperature=0.7, max_tokens=250, forced_provider="omniroute"
            )

            choices = res.get("choices", [])
            if not choices:
                return None

            raw_reply = choices[0].get("message", {}).get("content", "").strip()
            if not raw_reply or "[SILENCE]" in raw_reply.upper():
                logger.debug("🤫 [Twitch Brain] Dictamen: SILENCE.")
                return None

            # Sanitización estricta para Twitch IRC
            clean_reply = re.sub(r"[\r\n]+", " ", raw_reply).strip()
            if len(clean_reply) > 450:
                clean_reply = clean_reply[:447] + "..."

            # Persistir interacción en Memory Engine para continuidad
            try:
                from memory_engine import GraphAwareMemoryEngine

                mem_engine = GraphAwareMemoryEngine()
                subj = f"twitch:{target_user.lower()}" if target_user else f"twitch:{self.channel}"
                mem_engine.save_fact(
                    subject=subj,
                    predicate="last_interaction",
                    object_val=clean_reply[:120],
                    source="twitch_chat",
                )
            except Exception:
                pass

            logger.info(f'✨ [Twitch Brain] Respuesta generada: "{clean_reply}"')
            return clean_reply

        except Exception as e:
            logger.warning(f"⚠️ [Twitch Brain] Error evaluando en OmniRoute: {e}")
            return None
