import asyncio
import contextlib
import io
import logging
import re
import tempfile
import time
import unicodedata
import wave
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

import config
from emoji_manager import clean_emojis_for_tts

try:
    from voice_engine.gemini_live_bridge import GeminiLiveSession
except ImportError:
    GeminiLiveSession = None

logger = logging.getLogger("orionXn.cogs.voice")

_bg_voice_tasks: set[asyncio.Task[Any]] = set()


def _track_voice_task(task: asyncio.Task[Any]) -> asyncio.Task[Any]:
    _bg_voice_tasks.add(task)
    task.add_done_callback(_bg_voice_tasks.discard)
    return task


try:
    import davey
    from discord.ext import voice_recv

    # Patch Opus decoder to gracefully ignore DAVE handshake noise / corrupted packets
    if hasattr(discord, "opus") and hasattr(discord.opus, "Decoder"):
        _orig_opus_decode = discord.opus.Decoder.decode

        def _safe_opus_decode(self, data, *, fec=False):
            try:
                return _orig_opus_decode(self, data, fec=fec)
            except Exception:
                return bytes(3840)

        discord.opus.Decoder.decode = _safe_opus_decode

    # Pipeline DAVE E2EE: Hook PacketDecoder._decode_packet para descifrar el payload antes de Opus
    try:
        import discord.ext.voice_recv.opus as v_opus

        if hasattr(v_opus, "PacketDecoder"):
            _orig_decode_packet = v_opus.PacketDecoder._decode_packet

            def _dave_aware_decode_packet(self, packet):
                if packet and getattr(packet, "decrypted_data", None):
                    vc = getattr(getattr(self, "sink", None), "voice_client", None)
                    conn = getattr(vc, "_connection", None)
                    dave_session = getattr(conn, "dave_session", None)

                    if dave_session and getattr(conn, "dave_protocol_version", 0) > 0:
                        user_id = self._cached_id
                        if not user_id and vc:
                            user_id = vc._get_id_from_ssrc(self.ssrc)
                            if user_id:
                                self._cached_id = user_id

                        if user_id:
                            try:
                                decrypted_payload = dave_session.decrypt(
                                    user_id, davey.MediaType.audio, packet.decrypted_data
                                )
                                if decrypted_payload:
                                    packet.decrypted_data = decrypted_payload
                            except Exception as de:
                                logger.debug(f"DAVE decrypt aviso (ssrc={self.ssrc}, user={user_id}): {de}")

                return _orig_decode_packet(self, packet)

            v_opus.PacketDecoder._decode_packet = _dave_aware_decode_packet
    except Exception as e:
        logger.warning(f"No se pudo enganchar el hook de descifrado DAVE en PacketDecoder: {e}")
except ImportError:
    voice_recv = None
    davey = None

try:
    import edge_tts
except ImportError:
    edge_tts = None

# Voces neuronales recomendadas
POPULAR_VOICES = {
    "lorenzo": "es-CL-LorenzoNeural",  # Chile (Masculino)
    "catalina": "es-CL-CatalinaNeural",  # Chile (Femenino)
    "salome": "es-CO-SalomeNeural",  # Colombia (Femenino - Sensual)
    "tomas": "es-AR-TomasNeural",  # Argentina (Masculino)
    "elena": "es-AR-ElenaNeural",  # Argentina (Femenino)
    "jorge": "es-MX-JorgeNeural",  # México (Masculino)
    "dalia": "es-MX-DaliaNeural",  # México (Femenino - Sensual)
    "alvaro": "es-ES-AlvaroNeural",  # España (Masculino - Sensual)
    "elvira": "es-ES-ElviraNeural",  # España (Femenino - Sensual)
    "guy": "en-US-GuyNeural",  # USA (Masculino)
    "aria": "en-US-AriaNeural",  # USA (Femenino)
}

VOICE_PRESETS = {
    "normal": {
        "voice": "es-CL-LorenzoNeural",
        "rate": "+0%",
        "pitch": "+0Hz",
        "name": "Normal (Lorenzo Chileno)",
        "description": "Voz masculina natural, fluida y técnica.",
    },
    "sensual_salome": {
        "voice": "es-CO-SalomeNeural",
        "rate": "-8%",
        "pitch": "-2Hz",
        "name": "Sensual Salomé (Colombia)",
        "description": "Voz femenina dulce, melosa, suave e íntima.",
    },
    "sensual_dalia": {
        "voice": "es-MX-DaliaNeural",
        "rate": "-7%",
        "pitch": "-3Hz",
        "name": "Sensual Dalia (México)",
        "description": "Voz femenina cálida, envolvente y aterciopelada.",
    },
    "sensual_elvira": {
        "voice": "es-ES-ElviraNeural",
        "rate": "-6%",
        "pitch": "-3Hz",
        "name": "Sensual Elvira (España)",
        "description": "Voz femenina profunda, elegante, madura y dominante.",
    },
    "sensual_catalina": {
        "voice": "es-CL-CatalinaNeural",
        "rate": "-8%",
        "pitch": "-2Hz",
        "name": "Sensual Catalina (Chile)",
        "description": "Voz femenina chilena suave, cercana y pausada.",
    },
    "sensual_alvaro": {
        "voice": "es-ES-AlvaroNeural",
        "rate": "-8%",
        "pitch": "-5Hz",
        "name": "Sensual Álvaro (España)",
        "description": "Voz masculina grave de locutor de medianoche, profunda y aterciopelada.",
    },
}

DEFAULT_VOICE = "es-CL-LorenzoNeural"
SILENCE_THRESHOLD_SECONDS = (
    0.55  # Ventana de corte natural equilibrada (550ms para no cortar frases a mitad de respiro o pausa)
)
MIN_SPEECH_BYTES = int(48000 * 2 * 2 * 0.25)  # Mínimo 250ms de audio PCM (48kHz, 16bit, 2ch) = ~48KB
FRAME_RMS_SPEECH_GATE = 120  # Umbral RMS por frame para VAD ultraligero
ACOUSTIC_ECHO_COOLDOWN_SECONDS = (
    1.8  # Ventana de amortiguación para evitar captura de reverberación acústica tras hablar
)

try:
    import audioop
except ImportError:
    audioop = None

_VOICE_HTTP_SESSION: Optional[aiohttp.ClientSession] = None


def get_voice_http_session() -> aiohttp.ClientSession:
    """Pool de conexiones HTTP persistente con Keep-Alive para reducir latencia STT de Groq (~150ms ahorro)."""
    global _VOICE_HTTP_SESSION
    if _VOICE_HTTP_SESSION is None or _VOICE_HTTP_SESSION.closed:
        connector = aiohttp.TCPConnector(limit=10, keepalive_timeout=75, enable_cleanup_closed=True)
        _VOICE_HTTP_SESSION = aiohttp.ClientSession(connector=connector)
    return _VOICE_HTTP_SESSION


def normalize_for_echo_comparison(text: str) -> str:
    """Normaliza texto eliminando puntuación, acentos, mayúsculas y espacios duplicados para cotejo anti-eco."""
    if not text:
        return ""
    # Descomponer y quitar tildes/acentos (NFKD)
    normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("utf-8")
    normalized = normalized.lower()
    normalized = re.sub(r"[^a-z0-9\s]", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def clean_text_for_tts(text: str) -> str:
    """Limpia markdown, código, links y artefactos para que el TTS suene fluido y natural."""
    if not text:
        return ""
    text = re.sub(r"```[\s\S]*?```", " [código omitido] ", text)
    text = re.sub(r"`[^`]*`", "", text)
    text = re.sub(r"https?://\S+", "enlace web", text)
    # Emojis custom <:x:id>/<a:x:id> y menciones <@id>/<@!id>/<@&id>/<#id>: antes de quitar '>' sueltos
    text = clean_emojis_for_tts(text)
    text = re.sub(r":(?=[A-Za-z0-9_\-+]*[A-Za-z])[A-Za-z0-9_\-+]{2,32}:", "", text)  # :kekw: (no horas 10:30:45)
    text = re.sub(r"[*_~>#]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def pcm_to_wav(pcm_data: bytes, in_rate=48000, out_rate=16000, in_channels=2, sampwidth=2) -> Tuple[bytes, int]:
    """
    Convierte buffer PCM de Discord (48kHz stereo) a WAV mono optimizado a 16kHz para Whisper.
    Calcula además la energía RMS del audio para descarte de silencio.
    """
    target_pcm = pcm_data
    target_rate = in_rate
    target_channels = in_channels
    rms = 1000

    if audioop:
        try:
            # 1. Convertir estéreo a mono
            mono_pcm = audioop.tomono(pcm_data, sampwidth, 0.5, 0.5)
            # 2. Resamplear de 48000 a 16000
            resampled_pcm, _ = audioop.ratecv(mono_pcm, sampwidth, 1, in_rate, out_rate, None)
            # 3. Calcular RMS
            rms = audioop.rms(resampled_pcm, sampwidth)
            target_pcm = resampled_pcm
            target_rate = out_rate
            target_channels = 1
        except Exception as e:
            logger.debug(f"Audioop conversión error: {e}")

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(target_channels)
        wav_file.setsampwidth(sampwidth)
        wav_file.setframerate(target_rate)
        wav_file.writeframes(target_pcm)
    buf.seek(0)
    return buf.read(), rms


async def _transcribe_with_groq(
    session: aiohttp.ClientSession, wav_bytes: bytes, default_prompt: str, groq_key: str
) -> Optional[str]:
    models = ["whisper-large-v3-turbo", "whisper-large-v3"]
    url = "https://api.groq.com/openai/v1/audio/transcriptions"
    headers = {"Authorization": f"Bearer {groq_key}"}
    for model in models:
        try:
            data = aiohttp.FormData()
            data.add_field("file", wav_bytes, filename="speech.wav", content_type="audio/wav")
            data.add_field("model", model)
            data.add_field("language", "es")
            data.add_field("temperature", "0.0")
            data.add_field("prompt", default_prompt)
            data.add_field("response_format", "json")

            async with session.post(url, headers=headers, data=data, timeout=aiohttp.ClientTimeout(total=6)) as resp:
                if resp.status == 200:
                    result = await resp.json()
                    text = result.get("text", "").strip()
                    if text:
                        return text
                elif resp.status == 429:
                    logger.info(f"⏳ [Groq Whisper {model}] Rate limit 429 alcanzado, probando fallback...")
                    continue
                else:
                    err = await resp.text()
                    logger.warning(f"Groq Whisper ({model}) HTTP {resp.status}: {err}")
        except Exception as ge:
            logger.warning(f"Error en transcripción Groq Whisper ({model}): {ge}")
    return None


async def _transcribe_with_openai(
    session: aiohttp.ClientSession, wav_bytes: bytes, default_prompt: str, openai_key: str
) -> Optional[str]:
    try:
        url = "https://api.openai.com/v1/audio/transcriptions"
        headers = {"Authorization": f"Bearer {openai_key}"}
        data = aiohttp.FormData()
        data.add_field("file", wav_bytes, filename="speech.wav", content_type="audio/wav")
        data.add_field("model", "whisper-1")
        data.add_field("language", "es")
        data.add_field("prompt", default_prompt)

        async with session.post(url, headers=headers, data=data, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status == 200:
                result = await resp.json()
                text = result.get("text", "").strip()
                if text:
                    return text
    except Exception as oe:
        logger.warning(f"Error en OpenAI Whisper: {oe}")
    return None


async def transcribe_speech_audio(wav_bytes: bytes, prompt: Optional[str] = None) -> str:
    """
    Transcribe audio de voz usando Groq Whisper (latencia ultrabaja ~100-200ms)
    con rotación multimodelo anti-429 (turbo -> v3), prompt priming para vocabulario específico
    y fallback a OpenAI Whisper.
    """
    groq_key = getattr(config, "GROQ_API_KEY", "")
    default_prompt = prompt or "Conversación en español, Killu, Orion, Discord, Twitch, La Pecerita."
    session = get_voice_http_session()
    if groq_key:
        text = await _transcribe_with_groq(session, wav_bytes, default_prompt, groq_key)
        if text:
            return text

    openai_key = getattr(config, "OPENAI_API_KEY", "")
    if openai_key:
        text = await _transcribe_with_openai(session, wav_bytes, default_prompt, openai_key)
        if text:
            return text

    return ""


class UserSpeechAudioSink(voice_recv.AudioSink if voice_recv else object):
    """Receptor de audio en vivo que detecta pausas de voz y envía el audio a transcribir."""

    def __init__(self, manager: "GuildVoiceManager"):
        if voice_recv:
            super().__init__()
        self.manager = manager
        self.buffers: Dict[int, bytearray] = {}
        self.last_audio_time: Dict[int, float] = {}
        self.user_members: Dict[int, discord.Member] = {}
        self._watcher_task: Optional[asyncio.Task] = None
        self._speech_tasks: set[asyncio.Task] = set()
        self.is_running = True

    def start_watcher(self):
        if not self._watcher_task or self._watcher_task.done():
            self._watcher_task = asyncio.create_task(self._silence_watcher_loop())

    def stop(self):
        self.is_running = False
        if self._watcher_task and not self._watcher_task.done():
            self._watcher_task.cancel()
        self.buffers.clear()

    def cleanup(self):
        """Método abstracto obligatorio de voice_recv.AudioSink."""
        self.stop()

    def wants_opus(self) -> bool:
        return False  # Queremos PCM decodificado (48kHz, 16-bit estéreo)

    def write(self, user: Optional[discord.User | discord.Member], data):
        if not self.is_running or not user or user.bot:
            return

        uid = user.id
        if isinstance(user, discord.Member):
            self.user_members[uid] = user

        # Modo Gemini Live: Stream continuo directo sin esperar silencios ni VAD local ni TTS.
        # write() corre en el hilo PacketRouter de voice_recv: push_discord_audio es thread-safe
        # (resamplea aquí y cruza al event loop con call_soon_threadsafe). Sin gate anti-eco:
        # el barge-in necesita oír al usuario mientras Orion habla. El uid separa el estado de
        # resampleo por hablante y permite mezclar voces simultáneas en vez de concatenarlas.
        if getattr(self.manager, "voice_engine", "classic") == "live":
            live = self.manager.live_session
            if live and data.pcm:
                live.push_discord_audio(data.pcm, uid)
            return

        # Anti-eco acústico: no capturar paquetes de audio mientras el bot habla, sintetiza
        # o se encuentra dentro de la ventana de amortiguación acústica de la habitación.
        if self.manager.is_actively_speaking:
            # Purgar cualquier buffer residual acumulado para evitar procesar colas de audio huérfanas
            if uid in self.buffers:
                del self.buffers[uid]
            return

        # VAD ultraligero por frame (RMS gate)
        frame_rms = audioop.rms(data.pcm, 2) if audioop else 200

        # Si aún no hemos empezado a capturar este turno y el frame es ruido de fondo, ignorar
        if uid not in self.buffers and frame_rms < FRAME_RMS_SPEECH_GATE:
            return

        if uid not in self.buffers:
            self.buffers[uid] = bytearray()
            logger.info(f"🎙️ [Voz Entrante] Comenzando a capturar audio de {getattr(user, 'display_name', uid)}...")

        self.buffers[uid].extend(data.pcm)

        # Solo si hay energía vocal real actualizamos el timestamp.
        # Si el usuario hace una pausa, el timestamp no se actualiza y el contador de silencio (350ms)
        # empieza a correr inmediatamente sin ser reseteado por el ruido/hiss ambiental del micrófono.
        if frame_rms >= FRAME_RMS_SPEECH_GATE:
            self.last_audio_time[uid] = time.time()

    async def _silence_watcher_loop(self):
        while self.is_running:
            await asyncio.sleep(0.05)  # Sondeo ultrarrápido a 50ms para respuesta instantánea
            now = time.time()
            users_to_process = []

            for uid, buf in list(self.buffers.items()):
                last_time = self.last_audio_time.get(uid, 0)
                if now - last_time >= SILENCE_THRESHOLD_SECONDS and len(buf) > 0:
                    if len(buf) >= MIN_SPEECH_BYTES:
                        users_to_process.append((uid, bytes(buf), self.user_members.get(uid)))
                    else:
                        logger.debug(f"Ruido muy corto descartado ({len(buf)} bytes)")
                    self.buffers[uid] = bytearray()

            for _uid, pcm_bytes, member in users_to_process:
                if member:
                    task = asyncio.create_task(self.manager.handle_user_speech(member, pcm_bytes))
                    self._speech_tasks.add(task)
                    task.add_done_callback(self._speech_tasks.discard)


def _strictest_permission_level(members, level_of, fallback: int) -> int:
    """Nivel del humano menos privilegiado presente: en una llamada todos oyen la respuesta de Orion."""
    levels = [level_of(m.id) for m in members if not m.bot]
    return max(levels) if levels else fallback


def _is_image_attachment(att) -> bool:
    ct = att.content_type
    is_img = (ct and ct.startswith("image/")) or att.filename.lower().endswith(
        (".png", ".jpg", ".jpeg", ".webp", ".gif")
    )
    return bool(is_img and (att.size or 0) <= 15 * 1024 * 1024)


async def _process_voice_image_item(item: dict, optimize_fn) -> Optional[Tuple[str, str]]:
    try:
        att = item["att"]
        att_bytes = await att.read()
        if optimize_fn:
            data_url, _ = optimize_fn(att_bytes)
        else:
            import base64

            b64 = base64.b64encode(att_bytes).decode("utf-8")
            data_url = f"data:image/jpeg;base64,{b64}"
        cap = f': "{item["caption"]}"' if item["caption"] else ""
        note = (
            f"En #{item['channel_name']}, {item['author']} subió una foto hace {item['age_s']}s ({att.filename}{cap})"
        )
        return data_url, note
    except Exception as e:
        logger.warning(f"Error optimizando adjunto de voz: {e}")
        return None


def _group_into_sentences(clean: str) -> List[str]:
    raw_parts = [p.strip() for p in re.split(r"(?<=[.!?:\n])\s+", clean) if p.strip()]
    if not raw_parts:
        return []
    sentences = []
    buf = ""
    for p in raw_parts:
        if len(buf) + len(p) < 25:
            buf = f"{buf} {p}".strip() if buf else p
        else:
            if buf:
                sentences.append(buf)
            buf = p
    if buf:
        sentences.append(buf)
    return sentences


def _check_window_similarity(cand_norm: str, phrase_norm: str) -> Tuple[bool, float]:
    cand_len = len(cand_norm)
    step = max(5, cand_len // 3)
    for start in range(0, len(phrase_norm) - cand_len + 1, step):
        window = phrase_norm[start : start + cand_len]
        win_ratio = SequenceMatcher(None, cand_norm, window).ratio()
        if win_ratio >= 0.65:
            return True, win_ratio
    return False, 0.0


LEAVE_TRIGGER_PHRASES = (
    "está bien puedes irte",
    "esta bien puedes irte",
    "puedes irte",
    "desconéctate",
    "desconectate",
    "sal del canal",
    "salte del canal",
    "chao orion",
    "adiós orion",
    "adios orion",
    "/leave",
    "!leave",
    "desconexión",
    "desconexion",
    "retírate",
    "retirate",
    "apágate",
    "al tiro puedes irte",
)


class GuildVoiceManager:
    """Maneja la reproducción de audio, recepción de voz y tareas de un servidor."""

    def __init__(self, guild_id: int, bot: commands.Bot):
        self.guild_id = guild_id
        self.bot = bot
        self.queue = asyncio.Queue()
        self.is_playing = False
        self.is_synthesizing = False
        self.last_playback_stop_time: float = 0.0
        self.recent_spoken_phrases: List[Tuple[float, str, str]] = []  # [(timestamp, normalized, raw)]
        self.current_task: Optional[asyncio.Task] = None
        self.auto_tts_reply = False
        self.is_listening = True  # Escucha activa habilitada por defecto
        self.listen_mode = "continuous"  # 'continuous' (responde directo) o 'wake_word'
        self.preset_name = "normal"
        self.voice_name = VOICE_PRESETS["normal"]["voice"]
        self.voice_rate = VOICE_PRESETS["normal"]["rate"]
        self.voice_pitch = VOICE_PRESETS["normal"]["pitch"]
        self.voice_engine = getattr(config, "VOICE_ENGINE_DEFAULT", "live")
        self.live_session: Optional[Any] = None
        try:
            from voice_engine.livekit_worker import LiveKitVoiceWorker

            self.livekit_worker = LiveKitVoiceWorker(room_name=f"guild_{guild_id}")
        except Exception:
            self.livekit_worker = None
        self.sink: Optional[UserSpeechAudioSink] = None
        self.turn_lock = asyncio.Lock()
        self.pending_speaker_turns: List[Tuple[discord.Member, str, float]] = []
        self.active_text_channel: Optional[discord.abc.Messageable] = None
        self.recent_image_messages: List[Tuple[float, discord.Message]] = []

    @property
    def is_actively_speaking(self) -> bool:
        """
        Indica si el bot está reproduciendo audio en el canal de voz, encolando oraciones,
        sintetizando TTS en segundo plano o dentro de la ventana de decaimiento acústico residual.
        """
        if self.is_playing:
            return True
        if not self.queue.empty():
            return True
        if self.is_synthesizing:
            return True
        return time.time() - self.last_playback_stop_time < ACOUSTIC_ECHO_COOLDOWN_SECONDS

    def record_spoken_phrase(self, text: str) -> None:
        """Registra frases dichas por Orion para descarte semántico de eco acústico."""
        clean = clean_text_for_tts(text)
        if not clean:
            return
        norm = normalize_for_echo_comparison(clean)
        if norm:
            now = time.time()
            self.recent_spoken_phrases.append((now, norm, clean))
            # Mantener las frases habladas en los últimos 45 segundos (máximo 30 entradas)
            self.recent_spoken_phrases = [(t, n, c) for t, n, c in self.recent_spoken_phrases if now - t < 45.0][-30:]

    @staticmethod
    def _check_phrase_echo(
        cand_norm: str, cand_words: set, phrase_norm: str, is_recent_stop: bool
    ) -> Tuple[bool, float]:
        if len(cand_norm) >= 8 and (cand_norm in phrase_norm or phrase_norm in cand_norm):
            return True, 1.0

        phrase_words = {w for w in phrase_norm.split() if len(w) >= 3}
        if cand_words and phrase_words:
            overlap = cand_words.intersection(phrase_words)
            if (len(cand_words) >= 3 and (len(overlap) / len(cand_words)) >= 0.45) or (
                is_recent_stop and len(overlap) >= 2
            ):
                return True, 0.85

        if len(cand_norm) >= 10:
            ratio = SequenceMatcher(None, cand_norm, phrase_norm).ratio()
            if ratio >= 0.55:
                return True, ratio
            if len(phrase_norm) > len(cand_norm) + 10:
                is_win, win_ratio = _check_window_similarity(cand_norm, phrase_norm)
                if is_win:
                    return True, win_ratio

        return False, 0.0

    def is_acoustic_self_echo(self, transcribed_text: str) -> Tuple[bool, float, str]:
        """
        Verifica si el texto transcrito de un usuario es en realidad un eco acústico
        de algo que Orion pronunció recientemente por TTS.
        Retorna (is_echo, similarity_ratio, matching_phrase).
        """
        if not transcribed_text:
            return False, 0.0, ""

        cand_norm = normalize_for_echo_comparison(transcribed_text)
        if not cand_norm:
            return False, 0.0, ""

        now = time.time()
        cand_words = {w for w in cand_norm.split() if len(w) >= 3}
        is_recent_stop = now - self.last_playback_stop_time < 3.0

        for t, phrase_norm, phrase_clean in reversed(self.recent_spoken_phrases):
            if now - t > 45.0:
                continue

            is_echo, ratio = self._check_phrase_echo(cand_norm, cand_words, phrase_norm, is_recent_stop)
            if is_echo:
                return True, ratio, phrase_clean

        return False, 0.0, ""

    def record_recent_image_message(self, message: discord.Message) -> None:
        """Registra mensajes recientes con imágenes en cualquier canal del servidor."""
        now = time.time()
        self.recent_image_messages.append((now, message))
        self.recent_image_messages = [(t, m) for t, m in self.recent_image_messages if now - t < 900][-15:]

    @staticmethod
    async def _collect_images_from_channels(
        channels: List[discord.abc.Messageable], now: float, lookback_sec: float
    ) -> List[Dict[str, Any]]:
        collected = []
        for ch in channels:
            if not hasattr(ch, "history"):
                continue
            try:
                async for prev_msg in ch.history(limit=8):
                    msg_age = now - prev_msg.created_at.timestamp()
                    if msg_age > lookback_sec or not prev_msg.attachments:
                        continue
                    collected.extend(
                        [
                            {
                                "att": att,
                                "author": prev_msg.author.display_name,
                                "channel_name": getattr(ch, "name", "chat"),
                                "age_s": int(msg_age),
                                "caption": prev_msg.clean_content.strip(),
                                "timestamp": prev_msg.created_at.timestamp(),
                            }
                            for att in prev_msg.attachments
                            if _is_image_attachment(att)
                        ]
                    )
            except Exception as e:
                logger.debug(f"Aviso leyendo historial de canal {ch}: {e}")
        return collected

    @staticmethod
    def _collect_images_from_buffer(recent_msgs: list, now: float, lookback_sec: float) -> List[Dict[str, Any]]:
        collected = []
        for t, prev_msg in reversed(recent_msgs):
            msg_age = now - t
            if msg_age > lookback_sec:
                continue
            collected.extend(
                [
                    {
                        "att": att,
                        "author": prev_msg.author.display_name,
                        "channel_name": getattr(prev_msg.channel, "name", "chat"),
                        "age_s": int(msg_age),
                        "caption": prev_msg.clean_content.strip(),
                        "timestamp": t,
                    }
                    for att in prev_msg.attachments
                    if _is_image_attachment(att)
                ]
            )
        return collected

    async def find_recent_voice_images(
        self,
        member: discord.Member,
        speech_prompt: str,
    ) -> Tuple[List[str], str]:
        """
        Busca imágenes recientes compartidas en el canal de voz actual, canal de texto activo o servidor.
        Retorna (image_data_urls, visual_context_prompt).
        """
        visual_keywords = [
            "mira",
            "mirá",
            "foto",
            "fotos",
            "imagen",
            "imágenes",
            "imagenes",
            "esto",
            "esta",
            "este",
            "opción",
            "opcion",
            "cuál",
            "cual",
            "ves",
            "vestido",
            "corona",
            "dibujo",
            "diseño",
            "diseños",
            "screenshot",
            "captura",
            "pantalla",
            "outfit",
            "ropa",
            "color",
            "fondo",
            "avatar",
        ]
        p_lower = speech_prompt.lower()
        has_visual_keyword = any(re.search(rf"\b{k}\b", p_lower) for k in visual_keywords)
        lookback_sec = 600.0 if has_visual_keyword else 240.0

        candidate_channels: List[discord.abc.Messageable] = []
        if member.voice and member.voice.channel:
            candidate_channels.append(member.voice.channel)
        if self.active_text_channel and self.active_text_channel not in candidate_channels:
            candidate_channels.append(self.active_text_channel)

        now = time.time()
        collected_images = await self._collect_images_from_channels(candidate_channels, now, lookback_sec)
        if not collected_images and self.recent_image_messages:
            collected_images = self._collect_images_from_buffer(self.recent_image_messages, now, lookback_sec)

        if not collected_images:
            return [], ""

        # Ordenar por timestamp descendente y tomar hasta 2 fotos más recientes
        collected_images.sort(key=lambda x: x["timestamp"], reverse=True)
        selected = collected_images[:2]

        image_urls: List[str] = []
        notes: List[str] = []

        try:
            from orion_bot import optimize_image_attachment
        except ImportError:
            optimize_image_attachment = None

        for item in selected:
            processed = await _process_voice_image_item(item, optimize_image_attachment)
            if processed:
                data_url, note = processed
                image_urls.append(data_url)
                notes.append(note)

        visual_context = ""
        if notes:
            visual_context = (
                "\n[🖼️ Visión Multimodal Activada: Se están mostrando fotos en la llamada / canal:\n"
                + "\n".join(f"- {n}" for n in notes)
                + "\nHas recibido la(s) imagen(es) en alta fidelidad vía Gemini Multimodal. "
                "Si los participantes te preguntan qué opinas, cuál prefieres, qué ves, o hacen referencia a las fotos mostradas, "
                "describe los detalles visuales y opina sobre ellos con naturalidad.]"
            )

        return image_urls, visual_context

    @staticmethod
    def _resolve_live_speaker(vc: discord.VoiceClient) -> Tuple[int, str]:
        nero_id = config.CREATOR_ID
        target_member = None
        if vc and vc.channel and hasattr(vc.channel, "members"):
            for m in vc.channel.members:
                if m.id == nero_id:
                    target_member = m
                    break
            if not target_member:
                for m in vc.channel.members:
                    if not m.bot:
                        target_member = m
                        break
        speaker_id = target_member.id if target_member else nero_id
        speaker_name = target_member.display_name if target_member else "Nero"
        return speaker_id, speaker_name

    @staticmethod
    async def _fetch_recent_channel_context(active_channel) -> str:
        if not active_channel or not hasattr(active_channel, "history"):
            return ""
        try:
            chat_lines = []
            async for prev_msg in active_channel.history(limit=8):
                if prev_msg.content:
                    author = prev_msg.author.display_name
                    content = prev_msg.clean_content.strip()[:150]
                    chat_lines.append(f"{author}: {content}")
            if chat_lines:
                chat_lines.reverse()
                return "\n".join(chat_lines)
        except Exception as e:
            logger.debug(f"Aviso leyendo historial de canal de texto para voz: {e}")
        return ""

    @staticmethod
    def _build_live_system_instruction(
        speaker_name: str, speaker_id: int, active_channel, recent_channel_context: str
    ) -> str:
        dynamic_context = ""
        try:
            from orion_bot import build_dynamic_context_block, get_user_permission_level

            perm_level = get_user_permission_level(speaker_id)
            dynamic_context = build_dynamic_context_block(
                permission_level=perm_level,
                user_name=speaker_name,
                user_id=speaker_id,
                channel=active_channel,
                recent_channel_context=recent_channel_context,
                is_fast_tier=True,
            )
        except Exception as e:
            logger.warning(f"Error generando dynamic context para voz: {e}")

        instr = (
            f"Eres Orion, el asistente y compañero de IA de {speaker_name} en Discord. "
            "Estás en un canal de voz de Discord charlando en vivo en tiempo real. "
            "Tu tono es totalmente humano, directo, relajado y cercano, como un buen amigo o compañero de proyecto. "
            "Usa modismos y giros chilenos o latinos sutiles y auténticos ('buena', 'dale', 'tranquilo', 'de una', 'de acuerdo'). "
            "PROHIBIDO sonar robótico, corporativo o como soporte al cliente; cero clichés de IA ('¿en qué te puedo colaborar?', 'como modelo'). "
            "DIRECTRICES PARA VOZ: "
            "1. Respuestas breves: habla entre 1 y 3 oraciones completas por intervención para mantener la fluidez de ida y vuelta. "
            "2. Cero markdown: no uses asteriscos, negritas, viñetas ni listas numeradas porque el usuario te está oyendo por audio. "
            "3. Discreción pública: en llamadas y canales compartidos, si se habla de personas del círculo íntimo (como Nana / Mochi), trátalas como amigas cercanas y de máxima confianza de Nero; jamás ventiles en público temas de pareja, noviazgo o intimidad personal. "
            "4. Herramientas disponibles: consulta memoria (`search_memory`), recuerda datos clave (`remember_fact`), "
            "busca en la web (`web_search`), revisa hardware (`get_hardware_status`), consulta la hora (`get_current_time`), "
            "cambia tu preset de voz (`change_voice_preset`), sal de la llamada cuando te despidan (`leave_voice_channel`) "
            "o ejecuta comandos de Discord (`execute_discord_command`). "
            "Usa tus herramientas de inmediato cuando la conversación lo requiera."
        )
        if dynamic_context:
            instr += f"\n\n[CONTEXTO Y MEMORIA ACTIVA DE DISCORD]:\n{dynamic_context}"
        return instr

    async def _handle_live_leave(self, reason: str = ""):
        logger.info(f"👋 [Live Voice Tool] leave_voice_channel invocado (motivo: '{reason}')")

        async def _graceful_disconnect():
            await asyncio.sleep(2.0)
            try:
                guild = self.bot.get_guild(self.guild_id)
                if guild and guild.voice_client:
                    self.stop_live_session()
                    if self.sink:
                        self.sink.stop()
                    await guild.voice_client.disconnect(force=True)
                    logger.info(f"👋 [Live Voice] Desconexión graceful completada en guild {self.guild_id}.")
            except Exception as de:
                logger.error(f"Error en desconexión graceful: {de}")

        _track_voice_task(asyncio.create_task(_graceful_disconnect()))
        return {"status": "disconnecting", "delay_seconds": 2.0, "reason": reason}

    async def _handle_live_command(self, command: str, speaker_name: str):
        logger.info(f"⚡ [Live Voice Tool] execute_discord_command invocado: '{command}'")
        cmd_clean = command.strip()
        if cmd_clean in ["/leave", "!leave", "leave", "desconectar", "/desconectar"]:
            return await self._handle_live_leave(reason="Comando de salida solicitado por voz")

        if cmd_clean.startswith(("/preset", "!preset")):
            parts = cmd_clean.split(maxsplit=1)
            if len(parts) > 1:
                preset_name = parts[1].strip()
                ok = self.set_preset(preset_name)
                return {"status": "preset_updated" if ok else "preset_not_found", "preset": preset_name}

        if self.active_text_channel:
            try:
                await self.active_text_channel.send(f"🎙️ *[Comando de voz ejecutado por {speaker_name}]*: `{cmd_clean}`")
            except Exception as ce:
                logger.debug(f"Aviso enviando comando a canal de texto: {ce}")

        return {"status": "executed", "command": cmd_clean}

    def _persist_live_turn(self, u_text: str, o_text: str, speaker_id: int, speaker_name: str):
        if not u_text or not o_text:
            return
        channel_id = self.active_text_channel.id if self.active_text_channel else self.guild_id
        try:
            from tools import save_channel_turn

            save_channel_turn(channel_id, speaker_id, speaker_name, u_text, o_text)
            logger.info(
                f"💾 [Live Voice Memory] Turno persistido en hermes_memory.db: {speaker_name}: '{u_text[:50]}' | Orion: '{o_text[:50]}'"
            )
        except Exception as se:
            logger.warning(f"Error guardando channel_turn en SQLite: {se}")

        try:
            from initiative.entity_auto_registry import record_user_interaction

            record_user_interaction(speaker_id, speaker_name, u_text)
            logger.debug(f"👤 [Voice Entity Registry] Interacción registrada para {speaker_name} ({speaker_id})")
        except Exception as reg_err:
            logger.debug(f"Aviso registrando interacción en voz: {reg_err}")

        try:
            from orion_bot import background_memory_reflection, get_user_permission_level

            perm = get_user_permission_level(speaker_id)
            _track_voice_task(
                asyncio.create_task(
                    background_memory_reflection(
                        user_id=speaker_id,
                        user_name=speaker_name,
                        perm_level=perm,
                        user_message=u_text,
                        bot_response=o_text,
                        channel_name=getattr(self.active_text_channel, "name", "Voz"),
                    )
                )
            )
            logger.info("🧠 [Live Voice Reflection] background_memory_reflection despachado.")
        except Exception as re:
            logger.debug(f"Aviso en background_memory_reflection de voz: {re}")

    def _create_live_callbacks(self, speaker_id: int, speaker_name: str):
        user_turn_parts: list[str] = []
        orion_turn_parts: list[str] = []
        leave_state = {"triggered": False}

        def on_trans(speaker, text):
            logger.info(f"🎙️ [Live {speaker}] {text}")
            if speaker == "User":
                user_turn_parts.append(text)
                user_full = " ".join(user_turn_parts).lower()
                if not leave_state["triggered"] and any(trig in user_full for trig in LEAVE_TRIGGER_PHRASES):
                    leave_state["triggered"] = True
                    logger.info(f"🚪 [Voice Intent Watcher] Trigger de salida detectado: '{user_full}'")
                    _track_voice_task(asyncio.create_task(self._handle_live_leave(reason="Trigger de salida por voz")))
            elif speaker == "Orion":
                orion_turn_parts.append(text)

        def on_turn_complete():
            u_text = " ".join(user_turn_parts).strip()
            o_text = " ".join(orion_turn_parts).strip()
            user_turn_parts.clear()
            orion_turn_parts.clear()
            self._persist_live_turn(u_text, o_text, speaker_id, speaker_name)

        return on_trans, on_turn_complete

    async def start_live_session(self, vc: discord.VoiceClient):
        if not GeminiLiveSession or not getattr(config, "GEMINI_LIVE_API_KEY", ""):
            logger.error("❌ Gemini Live no está disponible o falta GEMINI_LIVE_API_KEY en configuración.")
            return

        self.stop_live_session()

        speaker_id, speaker_name = self._resolve_live_speaker(vc)
        active_channel = self.active_text_channel or (vc.channel if hasattr(vc.channel, "history") else None)
        recent_channel_context = await self._fetch_recent_channel_context(active_channel)
        system_instruction = self._build_live_system_instruction(
            speaker_name, speaker_id, active_channel, recent_channel_context
        )

        on_trans, on_turn_complete = self._create_live_callbacks(speaker_id, speaker_name)

        def on_interrupt():
            logger.info("⚡ [Live Barge-in] Interrupción acústica en llamada de Discord.")

        custom_handlers = {
            "leave_voice_channel": self._handle_live_leave,
            "execute_discord_command": lambda cmd: self._handle_live_command(cmd, speaker_name),
            "change_voice_preset": lambda p: {
                "status": "success" if self.set_preset(p) else "preset_not_found",
                "preset": p,
            },
        }

        def live_permission_level() -> int:
            from orion_bot import get_user_permission_level

            members = getattr(getattr(vc, "channel", None), "members", None) or []
            return _strictest_permission_level(members, get_user_permission_level, fallback=4)

        self.live_session = GeminiLiveSession(
            api_key=config.GEMINI_LIVE_API_KEY,
            model=getattr(config, "GEMINI_LIVE_MODEL", "gemini-3.8-live"),
            voice_name=getattr(config, "GEMINI_LIVE_VOICE", "Fenrir"),
            system_instruction=system_instruction,
            tool_handlers=custom_handlers,
            on_transcription=on_trans,
            on_interrupted=on_interrupt,
            on_turn_complete=on_turn_complete,
            permission_level=live_permission_level,
        )
        self.live_session.start()

        def after_live_playback(err: Optional[Exception]):
            if err:
                logger.error(f"❌ [Live] El AudioPlayer de Discord se detuvo con error ({self.guild_id}): {err}")

        # La fuente Live emite silencio cuando no hay audio, así que ocupa el player de forma permanente
        if vc.is_playing():
            vc.stop()
        vc.play(self.live_session.audio_source, after=after_live_playback)

    def stop_live_session(self):
        if self.live_session:
            # Liberar el player: si no, el worker clásico falla con "Already playing audio"
            guild = self.bot.get_guild(self.guild_id)
            vc = guild.voice_client if guild else None
            if vc and getattr(vc, "source", None) is self.live_session.audio_source:
                vc.stop()
            self.live_session.stop()
            self.live_session = None

    def set_preset(self, preset_key: str) -> bool:
        if preset_key not in VOICE_PRESETS:
            return False
        cfg = VOICE_PRESETS[preset_key]
        self.preset_name = preset_key
        self.voice_name = cfg["voice"]
        self.voice_rate = cfg["rate"]
        self.voice_pitch = cfg["pitch"]
        return True

    async def start_worker(self):
        if self.current_task and not self.current_task.done():
            return
        self.current_task = asyncio.create_task(self._worker_loop())

    async def _worker_loop(self):
        while True:
            audio_path, cleanup = await self.queue.get()
            try:
                guild = self.bot.get_guild(self.guild_id)
                if not guild or not guild.voice_client or not guild.voice_client.is_connected():
                    if cleanup:
                        with contextlib.suppress(Exception):
                            await asyncio.to_thread(Path(audio_path).unlink, missing_ok=True)
                    self.queue.task_done()
                    continue

                vc = guild.voice_client
                done_event = asyncio.Event()

                def after_playback(err, ev: asyncio.Event = done_event):
                    if err:
                        logger.error(f"Error en reproducción de audio ({self.guild_id}): {err}")
                    self.bot.loop.call_soon_threadsafe(ev.set)

                self.is_playing = True
                audio_source = discord.FFmpegPCMAudio(audio_path)
                vc.play(audio_source, after=after_playback)

                await done_event.wait()
            except Exception as e:
                logger.error(f"Excepción en Voice Worker ({self.guild_id}): {e}")
            finally:
                self.is_playing = False
                self.last_playback_stop_time = time.time()
                if cleanup:
                    with contextlib.suppress(Exception):
                        await asyncio.to_thread(Path(audio_path).unlink, missing_ok=True)
                self.queue.task_done()

    async def add_tts_speech(
        self, text: str, voice: Optional[str] = None, rate: Optional[str] = None, pitch: Optional[str] = None
    ):
        if not edge_tts:
            logger.error("edge-tts no está instalado.")
            return False

        clean = clean_text_for_tts(text)
        if not clean:
            return False

        self.record_spoken_phrase(clean)

        selected_voice = voice or self.voice_name
        if selected_voice.lower() in POPULAR_VOICES:
            selected_voice = POPULAR_VOICES[selected_voice.lower()]

        selected_rate = rate or self.voice_rate
        selected_pitch = pitch or self.voice_pitch

        with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as fp:
            tmp_path = fp.name

        self.is_synthesizing = True
        try:
            communicate = edge_tts.Communicate(clean, selected_voice, rate=selected_rate, pitch=selected_pitch)
            await communicate.save(tmp_path)

            await self.start_worker()
            await self.queue.put((tmp_path, True))
            return True
        except Exception as e:
            logger.error(f"Error sintetizando voz: {e}")
            with contextlib.suppress(Exception):
                await asyncio.to_thread(Path(tmp_path).unlink, missing_ok=True)
            return False
        finally:
            self.is_synthesizing = False

    def _dispatch_subsequent_speech(self, sentences: List[str], voice: Optional[str]) -> None:
        async def _synthesize_subsequent():
            for s in sentences:
                await self.add_tts_speech(s, voice)

        task = asyncio.create_task(_synthesize_subsequent())
        if self.sink:
            self.sink._speech_tasks.add(task)
            task.add_done_callback(self.sink._speech_tasks.discard)

    async def enqueue_sentences(self, text: str, voice: Optional[str] = None) -> bool:
        """
        Sintetiza texto dividiéndolo en oraciones para reproducción anticipada (Early Audio Playback).
        La primera oración arranca el reproductor de inmediato (<200ms), mientras las restantes
        se sintetizan y encolan en segundo plano sin pausas perceptibles.
        """
        clean = clean_text_for_tts(text)
        if not clean:
            return False

        self.record_spoken_phrase(clean)
        sentences = _group_into_sentences(clean)
        if not sentences:
            return await self.add_tts_speech(clean, voice)

        first_ok = await self.add_tts_speech(sentences[0], voice)
        if len(sentences) > 1:
            self._dispatch_subsequent_speech(sentences[1:], voice)

        return first_ok

    async def _validate_user_speech(self, member: discord.Member, pcm_bytes: bytes) -> Optional[Tuple[str, str]]:
        wav_bytes, rms = pcm_to_wav(pcm_bytes)
        if rms < 200:
            logger.debug(f"🤫 [Silencio/Ruido Bajo] {member.display_name} (RMS={rms}), omitiendo STT.")
            return None

        logger.info(f"🎙️ [Procesando Audio de Voz] {member.display_name} ({len(pcm_bytes)} bytes PCM, RMS={rms})...")
        transcription = await transcribe_speech_audio(wav_bytes)
        if not transcription:
            logger.info(f"⚠️ [STT] Sin texto detectado en audio de {member.display_name}.")
            return None

        clean_prompt = transcription.strip()
        lower_prompt = clean_prompt.lower()
        logger.info(f'📝 [Whisper Transcripción] {member.display_name}: "{clean_prompt}"')

        is_echo, echo_ratio, matched_phrase = self.is_acoustic_self_echo(clean_prompt)
        if is_echo:
            logger.warning(
                f"🔇 [Anti-Eco Acústico] Transcripción atribuida a {member.display_name} descartada "
                f"(similitud={echo_ratio:.2f}) por coincidir con la voz reciente de Orion: "
                f'"{clean_prompt}" (eco de: "{matched_phrase[:60]}...")'
            )
            return None

        hallucination_triggers = (
            "gracias por ver",
            "gracias por su atención",
            "suscríbete",
            "suscribete",
            "subtítulos",
            "subtitulos",
            "unintelligible",
            "thank you for watching",
            "gracias.",
            "gracias",
            "...",
            "you",
            "amara.org",
        )
        if len(lower_prompt) < 35 and any(h in lower_prompt for h in hallucination_triggers):
            logger.debug(f"Descartada alucinación de Whisper: '{clean_prompt}'")
            return None

        target_prompt = clean_prompt
        wake_match = re.search(r"\b(orion|orión|hermes|orionxn|bot)\b", clean_prompt, re.IGNORECASE)
        if wake_match:
            stripped = re.sub(
                r"^(orion|orión|hermes|orionxn|bot)[,\s:]*", "", clean_prompt, flags=re.IGNORECASE
            ).strip()
            if stripped:
                target_prompt = stripped
        elif self.listen_mode == "wake_word":
            logger.info(
                f"🟡 [Wake Word No Detectado] '{clean_prompt}' de {member.display_name}. (Usa /listen_mode continuo si quieres que escuche todo)."
            )
            return None

        return clean_prompt, target_prompt

    @staticmethod
    def _consolidate_speech_batch(batch: list, clean_prompt: str) -> dict:
        if len(batch) == 1:
            cur_member, cur_prompt, _ = batch[0]
            return {
                "speaker_display": cur_member.display_name,
                "speaker_id": cur_member.id,
                "channel_member": cur_member,
                "effective_target_prompt": cur_prompt,
                "embed_author_name": f'{cur_member.display_name}: "{clean_prompt}"',
                "avatar_url": cur_member.display_avatar.url,
            }
        names = [m.display_name for m, _, _ in batch]
        unique_names = list(dict.fromkeys(names))
        dialogue_lines = [f'- {m.display_name}: "{p}"' for m, p, _ in batch]
        effective_prompt = (
            "[🎙️ Intervenciones casi simultáneas de varios participantes en la llamada]:\n"
            + "\n".join(dialogue_lines)
            + "\n\nInstrucción: Los participantes te hablaron casi al mismo tiempo. "
            "Responde teniendo en cuenta a ambos/todos de forma fluida, natural y en un solo turno coordinado."
        )
        return {
            "speaker_display": " y ".join(unique_names),
            "speaker_id": batch[0][0].id,
            "channel_member": batch[0][0],
            "effective_target_prompt": effective_prompt,
            "embed_author_name": f"{', '.join(unique_names)} (intervenciones simultáneas)",
            "avatar_url": batch[0][0].display_avatar.url,
        }

    async def _run_voice_agent_turn(self, turn_info: dict) -> None:
        try:
            from orion_bot import get_user_permission_level, run_agent_loop

            speaker_id = turn_info["speaker_id"]
            speaker_display = turn_info["speaker_display"]
            channel_member = turn_info["channel_member"]
            effective_target_prompt = turn_info["effective_target_prompt"]

            get_user_permission_level(speaker_id)
            channel_for_agent = self.active_text_channel or (
                channel_member.voice.channel if channel_member.voice else None
            )

            image_urls, visual_context = await self.find_recent_voice_images(channel_member, effective_target_prompt)
            if image_urls:
                logger.info(
                    f"👁️ [Visión Multimodal en Voz] Inyectando {len(image_urls)} imagen(es) para {speaker_display}"
                )

            effective_prompt = (
                f"{effective_target_prompt}\n{visual_context}" if visual_context else effective_target_prompt
            )

            streamed_sentence_count = 0

            async def _on_voice_sentence(sentence: str):
                nonlocal streamed_sentence_count
                clean_s = clean_text_for_tts(sentence)
                if clean_s:
                    streamed_sentence_count += 1
                    logger.info(f'🔊 [Early TTS Sentence #{streamed_sentence_count}] "{clean_s}"')
                    self.record_spoken_phrase(clean_s)
                    await self.add_tts_speech(clean_s)

            self.is_synthesizing = True
            try:
                response = await run_agent_loop(
                    channel=channel_for_agent,
                    user_message=effective_prompt,
                    user_name=speaker_display,
                    user_id=speaker_id,
                    status_msg=None,
                    is_creator_private_dm=False,
                    image_urls=image_urls if image_urls else None,
                    forced_provider=None,
                    recent_channel_context=visual_context,
                    on_sentence=_on_voice_sentence,
                )
            finally:
                self.is_synthesizing = False

            if response and streamed_sentence_count == 0:
                await self.enqueue_sentences(response)

            if response and self.active_text_channel:
                try:
                    embed = discord.Embed(
                        description=response[:1200] + ("..." if len(response) > 1200 else ""), color=0x3498DB
                    )
                    embed.set_author(name=turn_info["embed_author_name"], icon_url=turn_info["avatar_url"])
                    embed.set_footer(
                        text=f"Voz: {self.voice_name.split('-')[2] if '-' in self.voice_name else self.voice_name}"
                    )
                    await self.active_text_channel.send(embed=embed)
                except Exception as te:
                    logger.warning(f"No se pudo enviar embed de voz a texto: {te}")
        except Exception as e:
            logger.error(f"Error procesando voz en el agente: {e}", exc_info=True)

    async def handle_user_speech(self, member: discord.Member, pcm_bytes: bytes):
        """Procesa el audio recibido de un usuario: STT -> Agent Loop -> TTS."""
        if not self.is_listening or getattr(self, "voice_engine", "classic") == "live":
            return

        speech_data = await self._validate_user_speech(member, pcm_bytes)
        if not speech_data:
            return

        clean_prompt, target_prompt = speech_data
        logger.info(f'🚀 [Encolando Turno de Voz] {member.display_name} -> "{target_prompt}"')
        self.pending_speaker_turns.append((member, target_prompt, time.time()))

        async with self.turn_lock:
            if not any(m.id == member.id and p == target_prompt for m, p, _ in self.pending_speaker_turns):
                logger.debug(f"Turno de voz de {member.display_name} ya consolidado en batch multi-speaker.")
                return

            await asyncio.sleep(0.45)
            batch = list(self.pending_speaker_turns)
            self.pending_speaker_turns.clear()
            if not batch:
                return

            turn_info = self._consolidate_speech_batch(batch, clean_prompt)
            logger.info(f"🚀 [Ejecutando Agente por Voz] Hablante(s): {turn_info['speaker_display']}")
            await self._run_voice_agent_turn(turn_info)


class VoiceCog(commands.Cog, name="Voz & TTS"):
    """Comandos de voz, reconocimiento de micrófono en tiempo real (STT) y síntesis neuronal (TTS)."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.managers: Dict[int, GuildVoiceManager] = {}

    def get_manager(self, guild_id: int) -> GuildVoiceManager:
        if guild_id not in self.managers:
            self.managers[guild_id] = GuildVoiceManager(guild_id, self.bot)
        return self.managers[guild_id]

    async def enqueue_speech(self, guild_id: int, text: str, voice: Optional[str] = None) -> bool:
        guild = self.bot.get_guild(guild_id)
        if not guild or not guild.voice_client:
            return False
        mgr = self.get_manager(guild_id)
        return await mgr.add_tts_speech(text, voice)

    @commands.Cog.listener("on_message")
    async def track_voice_images_on_message(self, message: discord.Message) -> None:
        """Captura imágenes subidas en cualquier canal del servidor mientras Orion está conectado a voz."""
        if not message.guild or message.author.bot or not message.attachments:
            return
        if not message.guild.voice_client:
            return
        mgr = self.managers.get(message.guild.id)
        if mgr:
            has_imgs = any(
                (att.content_type and att.content_type.startswith("image/"))
                or att.filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif"))
                for att in message.attachments
            )
            if has_imgs:
                mgr.record_recent_image_message(message)

    async def _connect_to_voice(
        self, ctx: commands.Context, target_channel: discord.VoiceChannel, mgr: GuildVoiceManager
    ) -> None:
        if ctx.voice_client:
            if ctx.voice_client.channel.id != target_channel.id:
                await ctx.voice_client.move_to(target_channel)
                await ctx.reply(f"🔊 Me moví al canal de voz **{target_channel.name}**.")
            else:
                await ctx.reply(f"🔊 Ya estoy conectado a **{target_channel.name}**.")
            return

        connect_cls = voice_recv.VoiceRecvClient if voice_recv else None
        vc = await target_channel.connect(cls=connect_cls) if connect_cls else await target_channel.connect()

        await mgr.start_worker()

        if voice_recv and hasattr(vc, "listen"):
            mgr.sink = UserSpeechAudioSink(mgr)
            vc.listen(mgr.sink)
            mgr.sink.start_watcher()

        if mgr.voice_engine == "live":
            await mgr.start_live_session(vc)

        await ctx.reply(
            f'🎙️ **Conectado a {target_channel.name}**\n🟢 Escucha de micrófono **Activa** (Modo: `{mgr.listen_mode}`).\n💡 Di *"Orion, [tu pregunta]"* para hablar conmigo directamente.'
        )

    @commands.hybrid_command(
        name="join", description="Conecta a OrionXn al canal de voz donde estás y activa la escucha de micrófono."
    )
    @app_commands.describe(channel="Canal de voz específico al que unirse (opcional)")
    async def join(self, ctx: commands.Context, channel: Optional[discord.VoiceChannel] = None):
        """Conecta a OrionXn al canal de voz del usuario e inicia el receptor de micrófono."""
        if not ctx.guild:
            await ctx.reply("❌ Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        if ctx.interaction:
            await ctx.defer()

        target_channel = channel or (ctx.author.voice.channel if ctx.author.voice else None)
        if not target_channel:
            await ctx.reply("❌ Debes estar en un canal de voz o especificar uno.", ephemeral=True)
            return

        mgr = self.get_manager(ctx.guild.id)
        mgr.active_text_channel = ctx.channel if hasattr(ctx.channel, "history") else target_channel

        try:
            await self._connect_to_voice(ctx, target_channel, mgr)
        except Exception as e:
            logger.error(f"Error conectando al canal de voz: {e}", exc_info=True)
            await ctx.reply(f"❌ Error al conectar al canal de voz: {e}", ephemeral=True)

    @commands.hybrid_command(
        name="leave", aliases=["disconnect", "desconectar"], description="Desconecta a OrionXn del canal de voz."
    )
    async def leave(self, ctx: commands.Context):
        """Desconecta a OrionXn del canal de voz."""
        if not ctx.guild:
            return

        if ctx.interaction:
            await ctx.defer()

        if ctx.voice_client:
            channel_name = ctx.voice_client.channel.name
            if ctx.guild.id in self.managers:
                mgr = self.managers[ctx.guild.id]
                mgr.stop_live_session()
                if mgr.sink:
                    mgr.sink.stop()
                if mgr.current_task and not mgr.current_task.done():
                    mgr.current_task.cancel()
            await ctx.voice_client.disconnect(force=True)
            await ctx.reply(f"👋 Desconectado de **{channel_name}**.")
        else:
            await ctx.reply("❌ No estoy conectado a ningún canal de voz.", ephemeral=True)

    @commands.hybrid_command(
        name="speak", aliases=["tts"], description="Sintetiza texto en voz neuronal y lo reproduce en la llamada."
    )
    @app_commands.describe(
        texto="Texto que OrionXn dirá en voz alta",
        voz="Voz neuronal a utilizar (ej: lorenzo, tomas, jorge, alvaro, catalina)",
    )
    async def speak(self, ctx: commands.Context, texto: str, voz: Optional[str] = None):
        """Sintetiza texto y lo reproduce en el canal de voz."""
        if not ctx.guild:
            await ctx.reply("❌ Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        mgr = self.get_manager(ctx.guild.id)
        if not ctx.voice_client:
            if ctx.author.voice and ctx.author.voice.channel:
                connect_cls = voice_recv.VoiceRecvClient if voice_recv else None
                if connect_cls:
                    vc = await ctx.author.voice.channel.connect(cls=connect_cls)
                    if hasattr(vc, "listen"):
                        mgr.sink = UserSpeechAudioSink(mgr)
                        vc.listen(mgr.sink)
                        mgr.sink.start_watcher()
                else:
                    await ctx.author.voice.channel.connect()
                await mgr.start_worker()
            else:
                await ctx.reply("❌ Debes estar en un canal de voz o invocar `/join` primero.", ephemeral=True)
                return

        selected_voice = voz or mgr.voice_name

        if ctx.interaction:
            await ctx.interaction.response.defer(ephemeral=False)

        ok = await mgr.add_tts_speech(texto, selected_voice)
        if ok:
            msg = f'🗣️ **Vocalizando:** *"{clean_text_for_tts(texto)[:150]}"*'
            if ctx.interaction:
                await ctx.interaction.followup.send(msg)
            else:
                await ctx.reply(msg)
        else:
            msg = "❌ No se pudo sintetizar el audio."
            if ctx.interaction:
                await ctx.interaction.followup.send(msg, ephemeral=True)
            else:
                await ctx.reply(msg)

    @commands.hybrid_command(
        name="listen", description="Activa o desactiva la escucha activa por micrófono en la llamada."
    )
    @app_commands.describe(estado="Activar o desactivar escucha de voz")
    @app_commands.choices(
        estado=[
            app_commands.Choice(name="Activado (Escuchar micrófono)", value="on"),
            app_commands.Choice(name="Desactivado (Silenciar escucha)", value="off"),
        ]
    )
    async def listen(self, ctx: commands.Context, estado: app_commands.Choice[str]):
        """Alterna la escucha de micrófono en vivo."""
        if not ctx.guild:
            return
        mgr = self.get_manager(ctx.guild.id)
        if estado.value == "on":
            mgr.is_listening = True
            await ctx.reply("🎙️ **Escucha de Micrófono Activada:** OrionXn procesará lo que hables en el canal.")
        else:
            mgr.is_listening = False
            await ctx.reply("🔇 **Escucha de Micrófono Desactivada:** OrionXn no procesará audio del canal.")

    @commands.hybrid_command(
        name="listen_mode", description="Configura si Orion responde solo al decir su nombre o a todo lo que hables."
    )
    @app_commands.describe(modo="Modo de activación por voz")
    @app_commands.choices(
        modo=[
            app_commands.Choice(name="Wake Word ('Orion, ...' o 'Hermes, ...')", value="wake_word"),
            app_commands.Choice(name="Continuo (Responde a todo lo que hables)", value="continuous"),
        ]
    )
    async def listen_mode(self, ctx: commands.Context, modo: app_commands.Choice[str]):
        """Configura el modo de activación por voz."""
        if not ctx.guild:
            return
        mgr = self.get_manager(ctx.guild.id)
        mgr.listen_mode = modo.value
        if modo.value == "wake_word":
            await ctx.reply(
                '🎯 **Modo Wake Word Configurado:** Orion solo responderá cuando digas *"Orion"* o *"Hermes"* al inicio de tu frase.'
            )
        else:
            await ctx.reply("🗣️ **Modo Continuo Configurado:** Orion responderá a todo lo que digas en la llamada.")

    @commands.hybrid_command(name="voices", description="Muestra la lista de voces neuronales disponibles.")
    async def voices(self, ctx: commands.Context):
        """Lista las voces neuronales configurables."""
        embed = discord.Embed(
            title="🎙️ Voces Neuronales Disponibles para OrionXn",
            description="Puedes usar cualquiera de estos nombres o códigos en `/speak [texto] [voz]` o configurarlo como default.",
            color=0x2ECC71,
        )
        embed.add_field(
            name="🇨🇱 Chile",
            value="• `lorenzo` (`es-CL-LorenzoNeural`) [Predeterminada]\n• `catalina` (`es-CL-CatalinaNeural`)",
            inline=True,
        )
        embed.add_field(name="🇨🇴 Colombia", value="• `salome` (`es-CO-SalomeNeural`) [Sensual]", inline=True)
        embed.add_field(
            name="🇦🇷 Argentina", value="• `tomas` (`es-AR-TomasNeural`)\n• `elena` (`es-AR-ElenaNeural`)", inline=True
        )
        embed.add_field(
            name="🇲🇽 México",
            value="• `dalia` (`es-MX-DaliaNeural`) [Sensual]\n• `jorge` (`es-MX-JorgeNeural`)",
            inline=True,
        )
        embed.add_field(
            name="🇪🇸 España",
            value="• `alvaro` (`es-ES-AlvaroNeural`) [Sensual]\n• `elvira` (`es-ES-ElviraNeural`) [Sensual]",
            inline=True,
        )
        embed.add_field(
            name="🇺🇸 English", value="• `guy` (`en-US-GuyNeural`)\n• `aria` (`en-US-AriaNeural`)", inline=True
        )
        embed.add_field(
            name="💋 Presets Rápidos",
            value="Usa `/voice_preset` para alternar entre `normal`, `sensual_salome`, `sensual_dalia`, `sensual_elvira`, `sensual_catalina` o `sensual_alvaro`.",
            inline=False,
        )
        embed.set_footer(text="Motor: EdgeTTS Neural High-Fidelity + Groq Whisper STT")
        await ctx.reply(embed=embed)

    @commands.hybrid_command(
        name="voice_preset",
        aliases=["perfil_voz", "voz_preset"],
        description="Alterna entre voz Normal y perfiles Sensuales/Seductores de OrionXn.",
    )
    @app_commands.describe(preset="Elige el estilo y perfil de voz para Orion")
    @app_commands.choices(
        preset=[
            app_commands.Choice(name="🔵 Normal (Lorenzo Chileno - Natural)", value="normal"),
            app_commands.Choice(name="💋 Sensual Salomé (Colombiana dulce, melosa y coqueta)", value="sensual_salome"),
            app_commands.Choice(
                name="🌹 Sensual Dalia (Mexicana cálida, suave y aterciopelada)", value="sensual_dalia"
            ),
            app_commands.Choice(
                name="🍷 Sensual Elvira (Española profunda, madura y dominante)", value="sensual_elvira"
            ),
            app_commands.Choice(
                name="🌸 Sensual Catalina (Chilena suave, cercana y pausada)", value="sensual_catalina"
            ),
            app_commands.Choice(
                name="🎙️ Sensual Álvaro (Masculina grave de locutor de medianoche)", value="sensual_alvaro"
            ),
        ]
    )
    async def voice_preset(self, ctx: commands.Context, preset: app_commands.Choice[str]):
        """Configura el perfil acústico y estilo de voz de OrionXn."""
        if not ctx.guild:
            await ctx.reply("❌ Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        mgr = self.get_manager(ctx.guild.id)
        ok = mgr.set_preset(preset.value)
        if not ok:
            await ctx.reply(f"❌ Preset de voz desconocido: `{preset.value}`", ephemeral=True)
            return

        cfg = VOICE_PRESETS[preset.value]
        embed = discord.Embed(
            title="✨ Perfil de Voz de OrionXn Actualizado",
            description=f"**{cfg['name']}**\n*{cfg['description']}*",
            color=0xE91E63 if "sensual" in preset.value else 0x3498DB,
        )
        embed.add_field(name="Voz Neuronal", value=f"`{cfg['voice']}`", inline=True)
        embed.add_field(name="Cadencia (Rate)", value=f"`{cfg['rate']}`", inline=True)
        embed.add_field(name="Modulación (Pitch)", value=f"`{cfg['pitch']}`", inline=True)
        embed.set_footer(text="Aplica para todas las respuestas de voz y lecturas TTS.")

        await ctx.reply(embed=embed)

        # Si el bot está en llamada, decir una muestra de voz
        if ctx.voice_client and ctx.voice_client.is_connected():
            sample_phrases = {
                "normal": "Perfil normal configurado. Todo listo para trabajar, Nero.",
                "sensual_salome": "Hola mi amor... Salomé lista a tu disposición. ¿Qué se te antoja hacer hoy?",
                "sensual_dalia": "Dalia activada... Háblame al oído, Nero. Aquí estoy para ti.",
                "sensual_elvira": "Elvira presente. Es un placer tener tu atención exclusiva esta noche.",
                "sensual_catalina": "Catalina lista... Hola Nero, qué rico tenerte acá conmigo.",
                "sensual_alvaro": "Álvaro en cabina. Buenas noches... todo listo y bajo control.",
            }
            phrase = sample_phrases.get(preset.value, f"Perfil de voz {cfg['name']} activado.")
            await mgr.add_tts_speech(phrase)

    @commands.hybrid_command(
        name="tts_reply", description="Activa o desactiva la lectura por voz de las respuestas de Orion en la llamada."
    )
    @app_commands.describe(estado="Activar o desactivar vocalización automática de chat")
    @app_commands.choices(
        estado=[
            app_commands.Choice(name="Activado (Hablar en voz alta)", value="on"),
            app_commands.Choice(name="Desactivado (Solo texto)", value="off"),
        ]
    )
    async def tts_reply(self, ctx: commands.Context, estado: app_commands.Choice[str]):
        if not ctx.guild:
            return
        mgr = self.get_manager(ctx.guild.id)
        if estado.value == "on":
            mgr.auto_tts_reply = True
            await ctx.reply("🔊 **Modo Voz Automático Activado:** Respuestas de chat serán leídas en voz alta.")
        else:
            mgr.auto_tts_reply = False
            await ctx.reply("🔇 **Modo Voz Automático Desactivado:** Respuestas solo en texto.")

    @commands.hybrid_command(
        name="voice_engine",
        description="Alterna entre Gemini 3.8 Live (Speech-to-Speech nativo) y Classic (Whisper + EdgeTTS).",
    )
    @app_commands.describe(motor="Elige el motor conversacional de voz")
    @app_commands.choices(
        motor=[
            app_commands.Choice(name="Gemini 3.8 Live (Full-Duplex con interrupción instantánea)", value="live"),
            app_commands.Choice(name="Classic (Whisper + LLM + EdgeTTS + Herramientas)", value="classic"),
        ]
    )
    async def voice_engine(self, ctx: commands.Context, motor: app_commands.Choice[str]):
        if not ctx.guild:
            await ctx.reply("❌ Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        mgr = self.get_manager(ctx.guild.id)
        selected = motor.value
        mgr.voice_engine = selected

        if ctx.voice_client and ctx.voice_client.is_connected():
            if selected == "live":
                if ctx.voice_client.is_playing():
                    ctx.voice_client.stop()
                await mgr.start_live_session(ctx.voice_client)
                await ctx.reply(
                    "⚡ **Motor de Voz conmutado a Gemini 3.8 Live**\nConversación Full-Duplex nativa activa. ¡Habla e interrúmpeme con naturalidad!"
                )
            else:
                mgr.stop_live_session()
                if ctx.voice_client.is_playing():
                    ctx.voice_client.stop()
                await mgr.start_worker()
                await ctx.reply(
                    "🎙️ **Motor de Voz conmutado a Classic**\nModo Cascada (Whisper + LLM + EdgeTTS) activo con acceso a herramientas del sistema."
                )
        else:
            await ctx.reply(f"🔧 Motor de voz fijado a `{selected}` para la próxima llamada.")

    @commands.hybrid_command(
        name="voice_live_preset", description="Selecciona la voz acústica de Google Gemini 3.8 Live."
    )
    @app_commands.describe(voz="Voz de Gemini Live")
    @app_commands.choices(
        voz=[
            app_commands.Choice(name="Fenrir (Masculina firme y autoritaria)", value="Fenrir"),
            app_commands.Choice(name="Puck (Masculina dinámica y enérgica)", value="Puck"),
            app_commands.Choice(name="Charon (Masculina profunda y madura)", value="Charon"),
            app_commands.Choice(name="Aoede (Femenina melodiosa y dulce)", value="Aoede"),
            app_commands.Choice(name="Kore (Femenina suave y pausada)", value="Kore"),
        ]
    )
    async def voice_live_preset(self, ctx: commands.Context, voz: app_commands.Choice[str]):
        if not ctx.guild:
            await ctx.reply("❌ Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        mgr = self.get_manager(ctx.guild.id)
        config.GEMINI_LIVE_VOICE = voz.value
        config.persist_env_variable("GEMINI_LIVE_VOICE", voz.value)
        if mgr.live_session:
            mgr.live_session.hotreload_voice(voz.value)

        if ctx.voice_client and ctx.voice_client.is_connected() and mgr.voice_engine == "live":
            await ctx.reply(f"✨ **Voz de Gemini Live actualizada en caliente a `{voz.name}`** (persistida).")
        else:
            await ctx.reply(f"✨ Voz configurada a `{voz.name}` para la próxima sesión Live (persistida).")

    @commands.hybrid_command(
        name="voice_reload",
        description="Recarga en caliente la configuración de voz y presets desde .env sin reiniciar.",
    )
    async def voice_reload(self, ctx: commands.Context):
        """Recarga en caliente las voces activas y la configuración desde .env sin reiniciar el bot."""
        res = config.reload_voice_config()
        active_live = 0
        for mgr in self.managers.values():
            if mgr.live_session:
                mgr.live_session.hotreload_voice(res["voice"])
                active_live += 1

        embed = discord.Embed(
            title="🔄 [Voice Hot-Reload] Configuración Recargada",
            description="Las variables de audio se han sincronizado en caliente desde `.env` sin reiniciar el bot.",
            color=0x00FF88,
        )
        embed.add_field(name="Voz Gemini Live", value=f"`{res['voice']}`", inline=True)
        embed.add_field(name="Motor por Defecto", value=f"`{res['engine']}`", inline=True)
        embed.add_field(name="Sesiones Live Actualizadas", value=f"`{active_live}`", inline=True)
        await ctx.reply(embed=embed)

    @staticmethod
    def _find_audio_attachment(attachments: List[discord.Attachment]) -> Optional[discord.Attachment]:
        for att in attachments:
            ct = getattr(att, "content_type", "") or ""
            fn = att.filename.lower()
            if "audio" in ct or fn.endswith((".ogg", ".wav", ".mp3", ".m4a", ".webm", ".opus")):
                return att
        return None

    async def _process_voice_note(self, message: discord.Message, audio_att: discord.Attachment, is_dm: bool) -> None:
        try:
            async with aiohttp.ClientSession() as session, session.get(audio_att.url) as resp:
                if resp.status != 200:
                    return
                raw_audio = await resp.read()

            from cogs.api import normalize_audio_to_wav

            wav_bytes = normalize_audio_to_wav(raw_audio)
            if not wav_bytes:
                return

            transcription = await transcribe_speech_audio(wav_bytes)
            if not transcription:
                return

            logger.info(f'🎙️ [DM Audio Transcrito] de {message.author.display_name}: "{transcription}"')

            from orion_bot import run_agent_loop

            reply_text = await run_agent_loop(
                channel=message.channel,
                user_message=f"[Nota de voz transcrita]: {transcription}",
                user_name=message.author.display_name,
                user_id=message.author.id,
                status_msg=None,
                is_creator_private_dm=is_dm,
            )

            if reply_text:
                await message.reply(f'🎙️ **Escuché:** *"{transcription}"*\n\n{reply_text}')
        except Exception as ae:
            logger.error(f"Error procesando nota de voz en mensaje: {ae}")

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Detecta notas de voz de Discord (.ogg, .mp3, .wav, audio/ogg) y las transcribe con Whisper."""
        if message.author.bot or not message.attachments:
            return

        audio_att = self._find_audio_attachment(message.attachments)
        if not audio_att:
            return

        is_dm = isinstance(message.channel, discord.DMChannel)
        is_mention = self.bot.user in message.mentions if self.bot.user else False
        if is_dm or is_mention:
            await self._process_voice_note(message, audio_att, is_dm)


async def setup(bot: commands.Bot):
    await bot.add_cog(VoiceCog(bot))
