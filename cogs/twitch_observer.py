import asyncio
import logging
import re
import time
import unicodedata
from typing import List, Optional

import discord
from discord.ext import commands, tasks

import config
from twitch.auth import TwitchAuthManager
from twitch.brain import TwitchBrain
from twitch.irc import TwitchIRCClient, TwitchIRCMessage
from twitch.stream_listener import TwitchStreamListener
from twitch.stream_watcher import TwitchStreamWatcher

logger = logging.getLogger("orionXn.cogs.twitch")


def detect_chatter_language(text: str) -> str:
    """
    Detecta el idioma predominante de un mensaje en el chat de Twitch.
    Soporta alemán, inglés, japonés y español con coincidencia léxica.
    """
    if not text:
        return "español"

    # Japonés (Kana / Kanji)
    if re.search(r"[\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFF]", text):
        return "japonés"

    words = set(re.findall(r"\b\w+\b", text.lower()))
    if not words:
        return "español"

    de_words = {
        "und",
        "der",
        "die",
        "das",
        "nicht",
        "ich",
        "sie",
        "ist",
        "hallo",
        "wie",
        "gehts",
        "danke",
        "guten",
        "abend",
        "morgen",
        "schön",
        "toll",
        "bitte",
        "alles",
        "liebe",
        "sehr",
        "ein",
        "eine",
        "wir",
        "du",
        "mir",
        "dir",
        "ja",
        "nein",
        "was",
        "wer",
    }
    en_words = {
        "the",
        "and",
        "is",
        "you",
        "that",
        "this",
        "what",
        "with",
        "for",
        "have",
        "are",
        "not",
        "hello",
        "how",
        "good",
        "great",
        "cool",
        "nice",
        "yeah",
        "yes",
        "thanks",
        "look",
        "game",
        "stream",
        "why",
        "who",
        "where",
        "can",
        "will",
        "just",
    }
    es_words = {
        "el",
        "la",
        "los",
        "las",
        "un",
        "una",
        "que",
        "qué",
        "por",
        "para",
        "con",
        "hola",
        "cómo",
        "como",
        "estás",
        "estas",
        "bien",
        "jaja",
        "jajaja",
        "bueno",
        "pero",
        "amigo",
        "hermano",
        "gracias",
        "saludos",
        "mira",
        "ves",
    }

    de_matches = len(words & de_words)
    en_matches = len(words & en_words)
    es_matches = len(words & es_words)

    if de_matches > 0 and de_matches >= en_matches and de_matches >= es_matches:
        return "alemán"
    if en_matches > 0 and en_matches > es_matches and en_matches > de_matches:
        return "inglés"
    if es_matches > 0:
        return "español"

    return "español"


DM_REQUEST_PATTERN = re.compile(
    r"\b(?:mand|envi|abr|escrib)\w*\b.*?\b(?:un\s+)?(?:md|dm|privado|mensaje(?:\s+privado)?)\b|"
    r"\b(?:md|dm)\b.*?\b(?:discord|privado)\b|"
    r"\b(?:discord|privado)\b.*?\b(?:md|dm)\b|"
    r"\b(?:al|en|por)\s+discord\b.*?\b(?:md|dm|escrib\w*|mand\w*|envi\w*|abr\w*)",
    re.IGNORECASE,
)


def is_dm_request(text: str) -> bool:
    """Detecta si un mensaje solicita explícitamente abrir o enviar un mensaje directo (MD/DM) por Discord."""
    if not text:
        return False
    t_clean = unicodedata.normalize("NFKD", text).encode("ASCII", "ignore").decode("utf-8").lower()
    return bool(DM_REQUEST_PATTERN.search(t_clean))


def resolve_twitch_user_identity(username: str) -> Optional[dict]:
    """
    Resuelve la identidad de un chatter de Twitch a su perfil de usuario y Discord ID si existe.
    Comprueba primero si es el Creador (Nero / Nivel 0), luego mapas conocidos y Vault.
    """
    if not username:
        return None
    u_clean = username.lower().lstrip("@").strip()

    creator_id = config.CREATOR_ID

    # 1. Creador Inmutable (Nero / Hermes / Nivel 0)
    if u_clean in ("nerofernoultranix", "neroferno", "nero", "hermes", "ultraxn"):
        return {
            "discord_id": creator_id,
            "canonical_name": "Nero / Hermes",
            "primary_call_name": "Nero",
            "level": 0,
            "is_creator": True,
            "relation": "👑 Creador / Owner (Nivel 0)",
        }

    # 2. Consultar herramientas / mapa estático de nombres conocidos
    try:
        from tools import KNOWN_NAME_TO_DISCORD_ID

        if u_clean in KNOWN_NAME_TO_DISCORD_ID:
            uid = KNOWN_NAME_TO_DISCORD_ID[u_clean]
            is_c = uid == creator_id
            return {
                "discord_id": uid,
                "canonical_name": "Nero / Hermes" if is_c else u_clean.capitalize(),
                "primary_call_name": "Nero" if is_c else u_clean.capitalize(),
                "level": 0 if is_c else (1 if uid == 185179518451843072 else 2),
                "is_creator": is_c,
                "relation": "👑 Creador / Owner (Nivel 0)" if is_c else "Círculo de Confianza",
            }
    except Exception:
        pass

    # 3. Consultar Vault (30-Memoria-IA/Personas)
    try:
        personas_dir = getattr(config, "VAULT_DIR", None)
        if personas_dir:
            p_path = personas_dir / "30-Memoria-IA" / "Personas"
            if p_path.exists():
                for md in p_path.glob("*.md"):
                    txt = md.read_text(encoding="utf-8")
                    if f'twitch_username: "{u_clean}"' in txt or f"twitch_username: '{u_clean}'" in txt:
                        m_id = re.search(r"discord_id:\s*['\"]?(\d+)['\"]?", txt)
                        if m_id:
                            uid = int(m_id.group(1))
                            m_nom = re.search(r"nombre:\s*['\"]?([^'\"\n]+)['\"]?", txt)
                            name = m_nom.group(1).strip() if m_nom else md.stem
                            is_c = uid == creator_id
                            return {
                                "discord_id": uid,
                                "canonical_name": name,
                                "primary_call_name": name.split("/")[0].strip(),
                                "level": 0 if is_c else 1,
                                "is_creator": is_c,
                                "relation": "👑 Creador / Owner (Nivel 0)" if is_c else "Círculo de Confianza",
                            }
    except Exception as e:
        logger.debug(f"Aviso resolviendo identidad de Twitch en Vault: {e}")

    return None


WHISPER_HALLUCINATION_PATTERNS = [
    r"contexto reciente",
    r"killu en directo",
    r"en directo twitch",
    r"suscr[ií]bete al canal",
    r"sous[\s-]?titrage",
    r"amara\.org",
    r"subt[ií]tulos realizados",
    r"gracias por ver",
    r"thank you for watching",
    r"www\.[a-z0-9\.\-]+",
    r"\.com\.au\b",
    r"\bpookytamadance\b",
    r"\btamaklau\b",
    r"\btameklaude\b",
    r"\btumat\b",
]

RE_WHISPER_HALLUCINATIONS = [re.compile(p, re.IGNORECASE) for p in WHISPER_HALLUCINATION_PATTERNS]


def is_whisper_hallucination(text: str) -> bool:
    """
    Detecta si una transcripción de Whisper es una alucinación espuria provocada
    por música de fondo, silencio, repetición de tokens o regurgitación de prompts.
    """
    if not text:
        return True

    clean = text.strip()
    if len(clean) < 3:
        return True

    # 1. Frases conocidas de alucinación de Whisper / subtítulos
    for pattern in RE_WHISPER_HALLUCINATIONS:
        if pattern.search(clean):
            return True

    # 2. Detección de bucles repetitivos de tokens (ej. 'palabra palabra palabra')
    words = re.findall(r"\b\w+\b", clean.lower())
    if len(words) >= 3:
        for i in range(len(words) - 2):
            if words[i] == words[i + 1] == words[i + 2]:
                return True

    # 3. Listas inconexas de tags / metadatos (ej: 'twitch, orion, la pecerita, vtuber')
    return bool(clean.count(",") >= 2 and re.search(r"\b(vtuber|twitch)\b", clean, re.IGNORECASE))


class TwitchObserverCog(commands.Cog, name="Twitch Observer"):
    """
    Centinela y observador autónomo del stream de Twitch (Killu / KilluBysmaliVT).
    Monitorea estado en vivo, procesa visión multimodal con OmniRoute y participa en el chat.
    """

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.enabled = getattr(config, "TWITCH_OBSERVER_ENABLED", True)
        self.channel = getattr(config, "TWITCH_CHANNEL", "killubysmalivt")
        self.bot_username = getattr(config, "TWITCH_BOT_USERNAME", "orionxnbot")

        self.auth_manager = TwitchAuthManager.from_env()
        self.irc_client = TwitchIRCClient(
            auth_manager=self.auth_manager,
            bot_username=self.bot_username,
            channel=self.channel,
            on_message_callback=self.on_twitch_chat_message,
        )
        self.watcher = TwitchStreamWatcher(
            auth_manager=self.auth_manager,
            channel_login=self.channel,
        )
        self.brain = TwitchBrain(
            bot_username=self.bot_username,
            channel=self.channel,
        )
        self.listener = TwitchStreamListener(
            channel_login=self.channel,
        )

        self.recent_chat_buffer: List[str] = []
        self.user_languages: dict[str, str] = {
            "swiss_lisa": "alemán",
            "killubysmalivt": "español",
            "nerofernoultranix": "español",
        }
        self._irc_task: Optional[asyncio.Task] = None
        self._audio_task: Optional[asyncio.Task] = None
        self._last_voice_reply_time: float = 0.0
        self.voice_reply_cooldown: float = 25.0  # Mínimo 25s entre intervenciones de voz para no interrumpir
        self._last_chat_reply_time: float = 0.0
        self.chat_reply_cooldown: float = 1.5  # Mínimo 1.5s entre respuestas de chat
        self.twitch_turn_lock = asyncio.Lock()
        self.pending_chat_mentions: List[TwitchIRCMessage] = []
        self._mention_worker_task: Optional[asyncio.Task] = None
        try:
            from router.semantic_router import SemanticIntentRouter

            self.router = SemanticIntentRouter()
        except Exception:
            self.router = None

    async def dispatch_discord_dm(self, discord_id: int, original_text: str, twitch_user: str) -> bool:
        """
        Puente de Despacho Cruzado (Cross-Platform Dispatch: Twitch ➔ Discord DM).
        Envía un mensaje directo en Discord al usuario solicitado en tiempo real.
        """
        try:
            user = self.bot.get_user(discord_id)
            if not user:
                user = await self.bot.fetch_user(discord_id)
            if not user:
                logger.warning(f"❌ [Twitch Bridge] No se pudo encontrar al usuario Discord ID {discord_id}")
                return False

            dm_channel = user.dm_channel or await user.create_dm()

            embed = discord.Embed(
                title="📨 [Twitch ➔ Discord DM] Petición Directa desde el Stream",
                description=(
                    f"¡Hola **{user.display_name}**! Recibí tu petición en el stream de Twitch (`#{self.channel}`):\n\n"
                    f'> *"{original_text}"*\n\n'
                    f"Aquí estoy en privado para ayudarte con todo lo que necesites."
                ),
                color=0x9146FF,
                timestamp=discord.utils.utcnow(),
            )
            embed.set_footer(text=f"Origen: Twitch @{twitch_user} ➔ OrionXn Bridge")

            await dm_channel.send(embed=embed)
            logger.info(f"✅ [Twitch Bridge] DM despachado exitosamente a Discord ID {discord_id} ({user.name})")
            return True
        except Exception as e:
            logger.error(f"❌ [Twitch Bridge] Error enviando DM en Discord a {discord_id}: {e}")
            return False

    def get_user_language(self, username: str) -> str:
        """Obtiene el idioma preferido de un chatter desde la memoria o por detección heurística."""
        u_clean = username.lower().lstrip("@")
        if u_clean in self.user_languages:
            return self.user_languages[u_clean]

        try:
            from memory_engine import GraphAwareMemoryEngine

            mem = GraphAwareMemoryEngine()
            facts = mem.get_facts_for_subject(f"twitch:{u_clean}")
            for f in facts:
                if f.get("predicate") == "preferred_language":
                    val = f.get("object_val")
                    if val:
                        self.user_languages[u_clean] = val
                        return val
        except Exception:
            pass

        return "español"

    async def cog_load(self) -> None:
        """Inicia las tareas en segundo plano de IRC, polling de stream y escucha de audio."""
        if self.enabled and self.auth_manager.refresh_token:
            logger.info("🚀 [Twitch Cog] Iniciando cliente IRC, polling y audio listener...")
            self._irc_task = asyncio.create_task(self.irc_client.start())
            self._audio_task = asyncio.create_task(self.audio_listen_loop())
            if not self.poll_stream_task.is_running():
                self.poll_stream_task.start()
        else:
            logger.info("ℹ️ [Twitch Cog] Twitch Observer deshabilitado o sin credenciales configuradas.")

    async def cog_unload(self) -> None:
        """Detiene limpiamente las tareas de red."""
        if self.poll_stream_task.is_running():
            self.poll_stream_task.cancel()
        if self._irc_task and not self._irc_task.done():
            self._irc_task.cancel()
        if self._audio_task and not self._audio_task.done():
            self._audio_task.cancel()
        await self.listener.stop_audio_stream()
        await self.irc_client.stop()
        logger.info("🛑 [Twitch Cog] Twitch Observer detenido limpiamente.")

    async def audio_listen_loop(self) -> None:
        """
        Bucle continuo de escucha de voz del stream de Twitch con VAD adaptativo.
        Acumula frases habladas completas para evitar cortes a mitad de palabra,
        aplica prompt priming para vocabulario streamer y captura la pregunta completa tras mención.
        """
        from cogs.voice import transcribe_speech_audio
        from twitch.stream_listener import pcm_to_wav_bytes

        try:
            import audioop
        except ImportError:
            audioop = None

        logger.info("🎧 [Twitch Audio] Worker de escucha de voz adaptativo activo.")

        speech_buffer = bytearray()
        consecutive_silence = 0
        min_speech_bytes = int(16000 * 2 * 1.5)  # Mínimo 1.5s de habla para transcribir
        max_speech_bytes = int(16000 * 2 * 6.0)  # Máximo 6.0s por segmento para no demorar la respuesta

        while self.enabled:
            try:
                # Si aún no tenemos estado del stream, consultar inmediatamente
                if not self.watcher.last_status:
                    await self.watcher.check_stream_status()

                # Solo escuchar audio si el stream está LIVE
                if not self.watcher.last_status or not self.watcher.last_status.is_live:
                    speech_buffer.clear()
                    await self.listener.stop_audio_stream()
                    await asyncio.sleep(12.0)
                    continue

                # Leer frames de 1.8 segundos del stream en tiempo real
                frame_bytes = await self.listener.read_audio_pcm_chunk(duration_sec=1.8)
                if not frame_bytes:
                    await asyncio.sleep(0.3)
                    continue

                rms = audioop.rms(frame_bytes, 2) if audioop else 300
                # Umbral elevado a 220 para requerir voz humana real y no activarse con música ambiental
                is_speech = rms >= 220

                if is_speech:
                    speech_buffer.extend(frame_bytes)
                    consecutive_silence = 0
                else:
                    if speech_buffer:
                        consecutive_silence += 1

                # Disparar transcripción si:
                # 1. Hay suficiente habla y ocurrió una pausa natural (silencio tras hablar), O
                # 2. El buffer de habla alcanzó el tope de 6 segundos continuos
                should_transcribe = len(speech_buffer) >= min_speech_bytes and (
                    consecutive_silence >= 1 or len(speech_buffer) >= max_speech_bytes
                )

                if not should_transcribe:
                    continue

                pcm_to_process = bytes(speech_buffer)
                speech_buffer.clear()
                consecutive_silence = 0

                # Prompt neutro sin el nombre de Orion ni 'contexto reciente' para evitar regurgitaciones espurias de Whisper
                whisper_prompt = "Transmisión en directo en español de videojuegos y charla de VTuber."

                wav_bytes = pcm_to_wav_bytes(pcm_to_process)
                transcription = await transcribe_speech_audio(wav_bytes, prompt=whisper_prompt)
                if not transcription or len(transcription.strip()) < 3:
                    continue

                clean_text = transcription.strip()
                logger.info(f'🎙️ [Killu Frase Completa] "{clean_text}"')

                # Filtro anti-alucinaciones de Whisper (música ambiental / loops / subtítulos)
                if is_whisper_hallucination(clean_text):
                    logger.debug(f'⚠️ [Twitch Audio] Alucinación de Whisper descartada: "{clean_text}"')
                    continue

                # Detectar mención o llamada a Orion
                t_clean = unicodedata.normalize("NFKD", clean_text).encode("ASCII", "ignore").decode("utf-8").lower()
                mention_pattern = r"\b(orion|orionxn|orioncito|orionsita|centinela|el\s+bot)\b"
                is_addressed = bool(re.search(mention_pattern, t_clean))

                if is_addressed:
                    now = time.monotonic()
                    if (now - self._last_voice_reply_time) < self.voice_reply_cooldown:
                        logger.debug(
                            f"⏳ [Twitch Cooldown] Mención de voz ignorada ({now - self._last_voice_reply_time:.1f}s < {self.voice_reply_cooldown}s)"
                        )
                        continue

                    # Si Killu solo dijo el nombre o una frase muy corta ("Orion", "Oye Orion..."),
                    # esperar el siguiente chunk de 3s para capturar la pregunta que viene inmediatamente
                    if len(clean_text) < 22 or clean_text.lower().rstrip(".,?!") in (
                        "orion",
                        "oye orion",
                        "dime orion",
                        "orioncito",
                        "hola orion",
                    ):
                        logger.info(
                            f'⏳ [Twitch Voz] Detectado llamado a Orion ("{clean_text}"), capturando formulación de la pregunta...'
                        )
                        continuation_pcm = await self.listener.read_audio_pcm_chunk(duration_sec=3.2)
                        if continuation_pcm:
                            cont_rms = audioop.rms(continuation_pcm, 2) if audioop else 300
                            if cont_rms >= 135:
                                cont_wav = pcm_to_wav_bytes(continuation_pcm)
                                cont_text = await transcribe_speech_audio(cont_wav, prompt=f"{clean_text}...")
                                if cont_text:
                                    clean_text = f"{clean_text} {cont_text}".strip()
                                    logger.info(f'🎙️ [Killu Pregunta Completa] "{clean_text}"')

                    logger.info(f'🎯 [Twitch Voz Detectada para Evaluar] Killu: "{clean_text}"')
                    frame_b64 = await self.listener.capture_video_frame()
                    stream_meta = {
                        "game_name": self.watcher.last_status.game_name,
                        "title": self.watcher.last_status.title,
                    }

                    async with self.twitch_turn_lock:
                        reply = await self.brain.evaluate(
                            image_b64=frame_b64,
                            stream_voice_text=clean_text,
                            recent_chat_messages=self.recent_chat_buffer,
                            stream_metadata=stream_meta,
                            target_user="Killu",
                            target_language="español",
                        )

                        if reply:
                            await self.irc_client.send_message(reply)
                            self._last_voice_reply_time = time.monotonic()
                            await asyncio.sleep(4.0)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.debug(f"Aviso en loop de audio continuo de Twitch: {e}")
                await asyncio.sleep(1.5)

    @tasks.loop(seconds=60)
    async def poll_stream_task(self) -> None:
        """Sondeo periódico de la Helix API para detectar inicio/fin del stream."""
        try:
            status = await self.watcher.check_stream_status()
            if status.is_live:
                logger.info(
                    f"🔴 [Twitch Stream LIVE] {status.channel_login} jugando a {status.game_name} ({status.viewer_count} viewers)"
                )
        except Exception as e:
            logger.warning(f"⚠️ [Twitch Cog] Error consultando estado del stream: {e}")

    @poll_stream_task.before_loop
    async def before_poll_stream(self) -> None:
        await self.bot.wait_until_ready()

    async def on_twitch_chat_message(self, msg: TwitchIRCMessage) -> None:
        """Callback invocado por TwitchIRCClient al recibir un PRIVMSG en el chat."""
        # Mantener buffer rotativo de últimos 8 mensajes del chat
        formatted = f"{msg.user}: {msg.text}"
        self.recent_chat_buffer.append(formatted)
        if len(self.recent_chat_buffer) > 8:
            self.recent_chat_buffer.pop(0)

        # Detectar y recordar idioma del usuario si aún no está mapeado
        user_lower = msg.user.lower()
        detected_lang = detect_chatter_language(msg.text)
        if detected_lang and user_lower not in self.user_languages:
            self.user_languages[user_lower] = detected_lang
            try:
                from memory_engine import GraphAwareMemoryEngine

                mem = GraphAwareMemoryEngine()
                mem.save_fact(f"twitch:{user_lower}", "preferred_language", detected_lang, source="twitch_chat")
            except Exception:
                pass

        # Si el mensaje alude a Orion o es una mención directa
        if msg.is_mention(self.bot_username) or msg.is_mention("orion"):
            logger.info(f"🎯 [Twitch Mención Encolada] {msg.user}: {msg.text}")
            self.pending_chat_mentions.append(msg)
            if not self._mention_worker_task or self._mention_worker_task.done():
                self._mention_worker_task = asyncio.create_task(self.process_pending_mentions())

    async def process_pending_mentions(self) -> None:
        """Procesa menciones acumuladas en el chat de forma serializada y coordinada con turn_lock."""
        async with self.twitch_turn_lock:
            # Micro-pausa de cohesión para acumular ráfagas de menciones de distintos chatters
            await asyncio.sleep(0.35)

            while self.pending_chat_mentions:
                msg = self.pending_chat_mentions.pop(0)

                # Pausa mínima entre respuestas consecutivas en el chat para no spamear
                elapsed = time.monotonic() - self._last_chat_reply_time
                if elapsed < self.chat_reply_cooldown:
                    await asyncio.sleep(self.chat_reply_cooldown - elapsed)

                stream_meta = {}
                if self.watcher.last_status:
                    stream_meta = {
                        "game_name": self.watcher.last_status.game_name,
                        "title": self.watcher.last_status.title,
                    }

                target_lang = self.get_user_language(msg.user)
                identity = resolve_twitch_user_identity(msg.user)
                identity_name = identity.get("canonical_name") if identity else "Desconocido"
                logger.info(f"🎯 [Twitch Procesando Mención] {msg.user} ({target_lang}) [{identity_name}]: {msg.text}")

                action_context = None
                route_intent = self.router.route(msg.text) if getattr(self, "router", None) else None
                if identity and (is_dm_request(msg.text) or route_intent == "twitch_dm"):
                    # Solo Creador (Nivel 0) o Círculo de Confianza pueden ordenar DMs por Twitch
                    if identity.get("is_creator") or identity.get("level", 99) <= 1:
                        logger.info(
                            f"🚀 [Twitch Bridge] Intención de DM detectada para {identity['canonical_name']} "
                            f"(Discord ID: {identity['discord_id']}). Despachando..."
                        )
                        dm_success = await self.dispatch_discord_dm(
                            discord_id=identity["discord_id"],
                            original_text=msg.text,
                            twitch_user=msg.user,
                        )
                        if dm_success:
                            action_context = (
                                "ACCIÓN REALIZADA EXITOSAMENTE: Acabas de abrirle y enviarle un Mensaje Directo (MD) en Discord en este instante. "
                                "Confírmaselo en el chat de Twitch de forma concisa y amigable para que revise sus DMs."
                            )
                        else:
                            action_context = (
                                "ACCIÓN FALLIDA: Intentaste enviarle un MD en Discord pero ocurrió un error técnico al contactarlo. "
                                "Avísale en Twitch que no pudiste abrir el MD en este momento."
                            )
                    else:
                        action_context = (
                            "RESTRICCIÓN: El usuario pidió un MD pero no tiene autorización RBAC para solicitar DMs."
                        )

                # Evaluar con OmniRoute respetando idioma, identidad y acción ejecutada
                reply = await self.brain.evaluate(
                    image_b64=None,
                    stream_voice_text=None,
                    recent_chat_messages=self.recent_chat_buffer,
                    stream_metadata=stream_meta,
                    target_user=msg.user,
                    target_language=target_lang,
                    user_identity=identity,
                    action_context=action_context,
                )

                if reply:
                    await self.irc_client.send_message(reply)
                    self._last_chat_reply_time = time.monotonic()

    @commands.command(name="twitch_status", aliases=["twitch", "stream_status"])
    async def twitch_status(self, ctx: commands.Context) -> None:
        """Muestra el estado en vivo de Killu y la conexión del centinela en Twitch."""
        status = await self.watcher.check_stream_status()
        is_irc_connected = self.irc_client._ws is not None and not getattr(self.irc_client._ws, "closed", True)

        embed = discord.Embed(
            title=f"👁️ Centinela de Twitch — {status.channel_login.upper()}",
            color=0x9146FF if status.is_live else 0x5865F2,
        )

        live_badge = "🔴 **EN VIVO**" if status.is_live else "⚪ **OFFLINE**"
        embed.add_field(name="Estado del Stream", value=live_badge, inline=True)
        embed.add_field(name="Chat IRC", value="🟢 Conectado" if is_irc_connected else "🔴 Desconectado", inline=True)
        embed.add_field(name="Observador Activo", value="✅ Sí" if self.enabled else "⏸️ Pausado", inline=True)

        if status.is_live:
            embed.add_field(name="Título", value=status.title or "Sin título", inline=False)
            embed.add_field(name="Juego / Categoría", value=status.game_name or "Charlando", inline=True)
            embed.add_field(name="Espectadores", value=f"👥 {status.viewer_count}", inline=True)

        embed.set_footer(text=f"Bot: {self.bot_username} | Canal: #{self.channel} • Inferencia: OmniRoute (Gemini)")
        await ctx.send(embed=embed)

    @commands.command(name="twitch_say")
    async def twitch_say(self, ctx: commands.Context, *, mensaje: str) -> None:
        """Envía un mensaje manual al chat de Twitch a través de OrionXn (Solo Creador y Círculo Íntimo)."""
        if ctx.author.id not in config.TRUSTED_USER_IDS and ctx.author.id != config.CREATOR_ID:
            await ctx.send("❌ No tienes permisos para enviar mensajes al chat de Twitch.")
            return

        clean = mensaje.strip()
        if not clean:
            await ctx.send("⚠️ El mensaje no puede estar vacío.")
            return

        await self.irc_client.send_message(clean)
        await ctx.send(f'✅ Mensaje enviado a `#{self.channel}`: "{clean}"')

    @commands.command(name="twitch_watch")
    async def twitch_watch(self, ctx: commands.Context, modo: str) -> None:
        """Activa o pausa la observación del stream (!twitch_watch on/off)."""
        if ctx.author.id not in config.ADMIN_USER_IDS:
            await ctx.send("❌ Solo administradores pueden configurar el observador de Twitch.")
            return

        m = modo.strip().lower()
        if m in ("on", "1", "activar", "start"):
            self.enabled = True
            if not self.poll_stream_task.is_running():
                self.poll_stream_task.start()
            if not self._irc_task or self._irc_task.done():
                self._irc_task = asyncio.create_task(self.irc_client.start())
            await ctx.send(f"🟢 Observador de Twitch activado para `#{self.channel}`.")
        elif m in ("off", "0", "pausar", "stop"):
            self.enabled = False
            if self.poll_stream_task.is_running():
                self.poll_stream_task.cancel()
            await ctx.send(f"⏸️ Observador de Twitch pausado para `#{self.channel}`.")
        else:
            await ctx.send("⚠️ Uso: `!twitch_watch on` o `!twitch_watch off`.")


async def setup(bot: commands.Bot) -> None:
    """Función de carga estándar para extensiones de Discord.py."""
    await bot.add_cog(TwitchObserverCog(bot))
