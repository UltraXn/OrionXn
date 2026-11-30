import asyncio
import contextlib
import io
import logging
import re
import threading
import time
import unicodedata
import wave
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import aiohttp
import discord
import numpy as np
from discord import app_commands
from discord.ext import commands

import config
import telemetry
from voice_engine.audio_utils import (
    pcm_48k_stereo_to_16k_mono_float32,
    pcm_48k_stereo_to_16k_mono_int16,
)
from voice_engine.text_filters import clean_text_for_tts, is_meaningful_voice_transcript
from voice_engine.tts_stream import (
    QueueAudioItem,
    synthesize_tts_stream_source,
)
from voice_engine.vad_turn import (
    SileroVadOnnx,
    SmartTurnV3Onnx,
    VadTurnDetector,
    ensure_silero_vad_model,
    ensure_smart_turn_model,
)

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

    _LAST_DECODE_WARN_AT: Dict[int, float] = {}

    def _warn_decode_throttled(ssrc: int, msg: str) -> None:
        now = time.monotonic()
        if now - _LAST_DECODE_WARN_AT.get(ssrc, 0.0) >= 15.0:
            _LAST_DECODE_WARN_AT[ssrc] = now
            logger.warning(msg)

    class _OrionVoiceRecvClient(voice_recv.VoiceRecvClient):
        """VoiceRecvClient con hook tolerante a payloads Voice Gateway v8 sin audio_ssrc."""

        def create_connection_state(self):
            from discord.ext.voice_recv.gateway import hook as vr_hook
            from discord.voice_state import VoiceConnectionState

            async def _safe_hook(ws, msg):
                try:
                    await vr_hook(ws, msg)
                except KeyError as ke:
                    logger.debug(f"voice_recv hook ignoró campo ausente {ke} en op={msg.get('op')}")

            return VoiceConnectionState(self, hook=_safe_hook)

    _RAW_VOICE_RECV_CLS = voice_recv.VoiceRecvClient

    # Patch Opus decoder to gracefully ignore DAVE handshake noise / corrupted packets
    if hasattr(discord, "opus") and hasattr(discord.opus, "Decoder"):
        _orig_opus_decode = discord.opus.Decoder.decode

        def _safe_opus_decode(self, data, *, fec=False):
            try:
                return _orig_opus_decode(self, data, fec=fec)
            except Exception as oe:
                _warn_decode_throttled(
                    id(self), f"⚠️ [Voice Opus] Error decodificando frame ({len(data) if data else 0}B): {oe}"
                )
                return bytes(3840)

        discord.opus.Decoder.decode = _safe_opus_decode

    # Pipeline DAVE E2EE: Hook PacketDecoder._decode_packet para descifrar el payload antes de Opus
    try:
        import discord.ext.voice_recv.opus as v_opus

        if hasattr(v_opus, "PacketDecoder"):
            _orig_decode_packet = v_opus.PacketDecoder._decode_packet

            def _dave_aware_decode_packet(self, packet):
                payload = getattr(packet, "decrypted_data", None) if packet else None
                if payload and payload != b"\xf8\xff\xfe":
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
                                decrypted_payload = dave_session.decrypt(user_id, davey.MediaType.audio, payload)
                                if decrypted_payload:
                                    packet.decrypted_data = decrypted_payload
                            except Exception as de:
                                _warn_decode_throttled(
                                    self.ssrc,
                                    f"⚠️ [Voice DAVE] Fallo al descifrar audio (ssrc={self.ssrc}, user={user_id}): {de}",
                                )
                        else:
                            _warn_decode_throttled(
                                self.ssrc,
                                f"⚠️ [Voice DAVE] Paquete entrante sin user_id mapeado aún (ssrc={self.ssrc}).",
                            )

                return _orig_decode_packet(self, packet)

            v_opus.PacketDecoder._decode_packet = _dave_aware_decode_packet
    except Exception as e:
        logger.warning(f"No se pudo enganchar el hook de descifrado DAVE en PacketDecoder: {e}")
except ImportError:
    voice_recv = None
    davey = None
    _OrionVoiceRecvClient = None
    _RAW_VOICE_RECV_CLS = None


def _resolve_voice_recv_cls():
    """Retorna la clase VoiceRecvClient activa (respetando mocks en tests)."""
    if voice_recv is None:
        return None
    vr_cls = getattr(voice_recv, "VoiceRecvClient", None)
    if _OrionVoiceRecvClient is not None and vr_cls is _RAW_VOICE_RECV_CLS:
        return _OrionVoiceRecvClient
    return vr_cls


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
SILENCE_THRESHOLD_SECONDS = 0.35
SMART_TURN_MAX_WAIT_SECONDS = 1.5
MIN_SPEECH_BYTES = int(48000 * 2 * 2 * 0.25)  # Mínimo 250ms de audio PCM (48kHz, 16bit, 2ch) = ~48KB
FRAME_RMS_SPEECH_GATE = 120  # Umbral RMS por frame para fallback sincrono
BARGE_IN_RMS_FLOOR = 450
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


# clean_text_for_tts importado desde voice_engine.text_filters (fuente única compartida)


def pcm_to_wav(pcm_data: bytes, in_rate=48000, out_rate=48000, in_channels=2, sampwidth=2) -> Tuple[bytes, int]:
    """
    Convierte buffer PCM de Discord (48kHz stereo) a WAV mono de alta fidelidad (48kHz por defecto) para Whisper.
    Si se solicita explícitamente out_rate=16000, aplica el resampler 48k->16k mono.
    Calcula además la energía RMS del audio para descarte de silencio.
    """
    target_pcm = pcm_data
    target_rate = in_rate
    target_channels = in_channels
    rms = 0

    if not pcm_data:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav_file:
            wav_file.setnchannels(1 if (in_rate == 48000 and in_channels == 2 and sampwidth == 2) else in_channels)
            wav_file.setsampwidth(sampwidth)
            wav_file.setframerate(out_rate if (in_rate == 48000 and in_channels == 2 and sampwidth == 2) else in_rate)
            wav_file.writeframes(b"")
        buf.seek(0)
        return buf.read(), 0

    if in_rate == 48000 and out_rate == 48000 and in_channels == 2 and sampwidth == 2:
        usable = len(pcm_data) - (len(pcm_data) % 4)
        if usable > 0:
            stereo = np.frombuffer(pcm_data[:usable], dtype="<i2").astype(np.float32).reshape(-1, 2)
            mono_f32 = stereo.mean(axis=1)
            mono_i16 = np.clip(np.rint(mono_f32), -32768.0, 32767.0).astype("<i2")
            target_pcm = mono_i16.tobytes()
            rms = int(np.sqrt(np.mean(np.square(mono_f32))))
        else:
            target_pcm = b""
            rms = 0
        target_rate = 48000
        target_channels = 1
    elif in_rate == 48000 and out_rate == 16000 and in_channels == 2 and sampwidth == 2:
        mono_16k = pcm_48k_stereo_to_16k_mono_int16(pcm_data)
        target_pcm = mono_16k
        target_rate = out_rate
        target_channels = 1
        if mono_16k:
            samples = np.frombuffer(mono_16k, dtype="<i2").astype(np.float32)
            rms = int(np.sqrt(np.mean(np.square(samples))))
        else:
            rms = 0
    elif audioop:
        try:
            mono_pcm = audioop.tomono(pcm_data, sampwidth, 0.5, 0.5)
            resampled_pcm, _ = audioop.ratecv(mono_pcm, sampwidth, 1, in_rate, out_rate, None)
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
    default_prompt = prompt or "Orión, Nero."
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
        self._vad_executor: Optional[ThreadPoolExecutor] = None
        self._inflight_vad_futures: int = 0
        self._vad_submit_lock = threading.Lock()
        self._fallback_vad_detector: Optional[VadTurnDetector] = None
        self._smart_turn_cache: Dict[int, Tuple[int, bool]] = {}
        self.is_running = True

    def start_watcher(self):
        if not self._watcher_task or self._watcher_task.done():
            self._watcher_task = asyncio.create_task(self._silence_watcher_loop())

    def stop(self):
        self.is_running = False
        if self._watcher_task and not self._watcher_task.done():
            self._watcher_task.cancel()
        with self._vad_submit_lock:
            executor = self._vad_executor
            self._vad_executor = None
            self._inflight_vad_futures = 0
        if executor is not None:
            with contextlib.suppress(Exception):
                executor.shutdown(wait=False, cancel_futures=True)
        detector = getattr(self.manager, "vad_detector", None) or self._fallback_vad_detector
        if detector is not None:
            for uid in list(self.user_members.keys()):
                with contextlib.suppress(Exception):
                    detector.reset_user(uid)
        self.buffers.clear()
        self._smart_turn_cache.clear()

    def cleanup(self):
        """Método abstracto obligatorio de voice_recv.AudioSink."""
        self.stop()

    def wants_opus(self) -> bool:
        return False  # Queremos PCM decodificado (48kHz, 16-bit estéreo)

    def _get_vad_detector(self) -> VadTurnDetector:
        det = getattr(self.manager, "vad_detector", None)
        if det is not None:
            return det
        if self._fallback_vad_detector is None:
            self._fallback_vad_detector = VadTurnDetector(barge_in_rms_floor=BARGE_IN_RMS_FLOOR)
        return self._fallback_vad_detector

    def _touch_speaker_activity(self, uid: int) -> None:
        now_ts = time.time()
        self.last_audio_time[uid] = now_ts
        activity_map = getattr(self.manager, "_last_speaker_activity_ts", None)
        if isinstance(activity_map, dict):
            activity_map[uid] = now_ts

    def _write_sync_fallback(self, uid: int, user: Any, raw_pcm: bytes) -> None:
        if self.manager.is_actively_speaking:
            self.buffers.pop(uid, None)
            self._smart_turn_cache.pop(uid, None)
            return

        samples = np.frombuffer(raw_pcm[: len(raw_pcm) - (len(raw_pcm) % 2)], dtype="<i2").astype(np.float32)
        frame_rms = float(np.sqrt(np.mean(np.square(samples)))) if samples.size > 0 else 0.0
        if uid not in self.buffers and frame_rms < FRAME_RMS_SPEECH_GATE:
            return
        if uid not in self.buffers:
            self.buffers[uid] = bytearray()
            logger.info(f"🎙️ [Voz Entrante] Comenzando a capturar audio de {getattr(user, 'display_name', uid)}...")
        self.buffers[uid].extend(raw_pcm)
        self._smart_turn_cache.pop(uid, None)
        if frame_rms >= FRAME_RMS_SPEECH_GATE:
            self._touch_speaker_activity(uid)

    def _apply_vad_frame(
        self,
        uid: int,
        user: Any,
        raw_pcm: bytes,
        res: Any,
        was_speaking: bool,
    ) -> None:
        if not self.is_running:
            return
        self.user_members[uid] = user
        is_speaking_now = bool(self.manager.is_actively_speaking)
        if was_speaking or is_speaking_now:
            if res.should_barge_in:
                can_barge = getattr(self.manager, "_can_barge_in", None)
                if callable(can_barge) and not can_barge(uid):
                    self.buffers.pop(uid, None)
                    self._smart_turn_cache.pop(uid, None)
                    return
                interrupt_fn = getattr(self.manager, "interrupt_playback_for_barge_in", None)
                if callable(interrupt_fn):
                    interrupt_fn(uid, res.pre_roll_pcm)
                self._smart_turn_cache.pop(uid, None)
                return
            if res.keep_forwarding:
                buf = self.buffers.setdefault(uid, bytearray())
                buf.extend(raw_pcm)
                self._smart_turn_cache.pop(uid, None)
                self._touch_speaker_activity(uid)
                return
            self.buffers.pop(uid, None)
            self._smart_turn_cache.pop(uid, None)
            return

        if uid not in self.buffers and not res.is_speech and res.rms_int16 < FRAME_RMS_SPEECH_GATE:
            return
        if uid not in self.buffers:
            self.buffers[uid] = bytearray()
            logger.info(f"🎙️ [Voz Entrante] Comenzando a capturar audio de {getattr(user, 'display_name', uid)}...")
        self.buffers[uid].extend(raw_pcm)
        self._smart_turn_cache.pop(uid, None)
        if res.is_speech or res.rms_int16 >= FRAME_RMS_SPEECH_GATE:
            self._touch_speaker_activity(uid)

    def write(self, user: Optional[discord.User | discord.Member], data):
        if not self.is_running or not user or user.bot:
            return
        raw_pcm = getattr(data, "pcm", None) if data is not None else None
        if not raw_pcm:
            return

        uid = user.id
        self.user_members[uid] = user

        # Modo Gemini Live: Stream continuo directo sin esperar silencios ni VAD local ni TTS.
        if getattr(self.manager, "voice_engine", "classic") == "live":
            live = self.manager.live_session
            if live is not None:
                live.push_discord_audio(raw_pcm, uid)
                return

        bot_loop = getattr(getattr(self.manager, "bot", None), "loop", None)
        if not (isinstance(bot_loop, asyncio.AbstractEventLoop) and bot_loop.is_running()):
            self._write_sync_fallback(uid, user, raw_pcm)
            return

        is_speaking = bool(self.manager.is_actively_speaking)
        detector = self._get_vad_detector()
        with self._vad_submit_lock:
            if not self.is_running or self._inflight_vad_futures >= 25:
                return
            if self._vad_executor is None:
                self._vad_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="orion-vad")
            self._inflight_vad_futures += 1
            executor = self._vad_executor

        def _run_vad_job() -> None:
            try:
                if not self.is_running:
                    return
                res = detector.ingest_packet(uid, raw_pcm, is_bot_playing=is_speaking)
                if self.is_running and not bot_loop.is_closed():
                    bot_loop.call_soon_threadsafe(
                        self._apply_vad_frame,
                        uid,
                        user,
                        raw_pcm,
                        res,
                        is_speaking,
                    )
            finally:
                with self._vad_submit_lock:
                    self._inflight_vad_futures = max(0, self._inflight_vad_futures - 1)

        try:
            executor.submit(_run_vad_job)
        except RuntimeError:
            with self._vad_submit_lock:
                self._inflight_vad_futures = max(0, self._inflight_vad_futures - 1)

    async def _should_flush_speaker(self, uid: int, buf: bytearray, elapsed: float) -> Tuple[bool, int]:
        smart_turn = getattr(self.manager, "smart_turn", None)
        if elapsed >= SMART_TURN_MAX_WAIT_SECONDS or smart_turn is None or not smart_turn.is_onnx_loaded:
            return True, 0

        snap_len = len(buf)
        cached = self._smart_turn_cache.get(uid)
        if cached is not None and cached[0] == snap_len:
            return cached[1], 0

        audio_f32 = pcm_48k_stereo_to_16k_mono_float32(bytes(buf))
        t0 = time.perf_counter()
        is_complete, _prob = await asyncio.to_thread(smart_turn.predict_complete, audio_f32)
        smart_turn_ms = max(0, round((time.perf_counter() - t0) * 1000))

        cur_buf = self.buffers.get(uid)
        if cur_buf is None or len(cur_buf) != snap_len:
            return False, smart_turn_ms
        self._smart_turn_cache[uid] = (snap_len, is_complete)
        return is_complete, smart_turn_ms

    async def _poll_silence_once(self) -> None:
        now = time.time()
        users_to_process = []

        for uid, buf in list(self.buffers.items()):
            if len(buf) == 0:
                continue
            last_time = self.last_audio_time.get(uid, 0.0)
            elapsed = now - last_time
            if elapsed < SILENCE_THRESHOLD_SECONDS:
                continue
            if len(buf) < MIN_SPEECH_BYTES:
                logger.debug(f"Ruido muy corto descartado ({len(buf)} bytes)")
                self.buffers.pop(uid, None)
                self._smart_turn_cache.pop(uid, None)
                continue

            should_flush, smart_turn_ms = await self._should_flush_speaker(uid, buf, elapsed)
            if not should_flush:
                continue

            pcm_bytes = bytes(self.buffers.pop(uid))
            self._smart_turn_cache.pop(uid, None)
            st_map = getattr(self.manager, "_last_smart_turn_ms", None)
            if isinstance(st_map, dict):
                st_map[uid] = smart_turn_ms
            users_to_process.append((uid, pcm_bytes, self.user_members.get(uid)))

        for _uid, pcm_bytes, member in users_to_process:
            if member:
                task = asyncio.create_task(self.manager.handle_user_speech(member, pcm_bytes))
                self._speech_tasks.add(task)
                task.add_done_callback(self._speech_tasks.discard)

    async def _silence_watcher_loop(self):
        last_watchdog_ts = time.monotonic()
        while self.is_running:
            await asyncio.sleep(0.05)  # Sondeo ultrarrápido a 50ms para respuesta instantánea
            await self._poll_silence_once()
            now_mono = time.monotonic()
            if now_mono - last_watchdog_ts >= 2.0:
                last_watchdog_ts = now_mono
                ensure_fn = getattr(self.manager, "ensure_voice_listener_alive", None)
                if callable(ensure_fn):
                    with contextlib.suppress(Exception):
                        ensure_fn(reason="periodic_watchdog")


def _elapsed_ms(end: Optional[float], start: Optional[float]) -> int:
    if end is None or start is None:
        return 0
    return max(0, round((end - start) * 1000))


def record_voice_turn_metrics(
    t_start: float,
    t_stt_done: Optional[float] = None,
    t_batch_done: Optional[float] = None,
    t_llm_first_sentence: Optional[float] = None,
    t_tts_first_chunk: Optional[float] = None,
    t_playback_start: Optional[float] = None,
    smart_turn_ms: int = 0,
) -> Dict[str, Any]:
    """Calcula métricas en milisegundos y resumen logueable por etapa de un turno de voz."""
    safe_smart_turn_ms = max(0, int(smart_turn_ms or 0))
    stt_ms = _elapsed_ms(t_stt_done, t_start)
    batch_ms = _elapsed_ms(t_batch_done, t_stt_done)
    llm_anchor = t_batch_done if t_batch_done is not None else (t_stt_done if t_stt_done is not None else t_start)
    llm_ttfb_ms = _elapsed_ms(t_llm_first_sentence, llm_anchor)
    tts_init_ms = _elapsed_ms(t_tts_first_chunk, t_llm_first_sentence)
    total_to_audio_ms = _elapsed_ms(t_playback_start, t_start)
    summary = (
        f"[Voice Latency] stt={stt_ms}ms batch={batch_ms}ms smart_turn={safe_smart_turn_ms}ms "
        f"llm_ttfb={llm_ttfb_ms}ms tts_init={tts_init_ms}ms total_to_audio={total_to_audio_ms}ms"
    )
    return {
        "stt_ms": stt_ms,
        "batch_ms": batch_ms,
        "smart_turn_ms": safe_smart_turn_ms,
        "llm_ttfb_ms": llm_ttfb_ms,
        "tts_init_ms": tts_init_ms,
        "total_to_audio_ms": total_to_audio_ms,
        "summary": summary,
    }


class _VoiceTurnTracker:
    """Rastrea checkpoints de latencia y cierre único de span cross-task por turno de voz."""

    def __init__(
        self,
        voice_span: telemetry.Span,
        *,
        t_start: float,
        smart_turn_ms: int,
        vad_backend: str,
        turn_backend: str,
        on_close: Optional[Callable[[Any], None]] = None,
    ) -> None:
        self.voice_span = voice_span
        self.t_start = t_start
        self.smart_turn_ms = max(0, int(smart_turn_ms or 0))
        self.vad_backend = vad_backend
        self.turn_backend = turn_backend
        self.t_stt_done: Optional[float] = None
        self.t_batch_done: Optional[float] = None
        self.t_llm_first_sentence: Optional[float] = None
        self.t_tts_first_chunk: Optional[float] = None
        self.t_playback_start: Optional[float] = None
        self.provider: Optional[str] = None
        self.turn_id: Optional[int] = None
        self.handed_off_to_audio = False
        self._closed = False
        self._on_close = on_close

    def mark_stt_done(self) -> None:
        if self.t_stt_done is None:
            self.t_stt_done = time.perf_counter()

    def mark_batch_done(self) -> None:
        if self.t_batch_done is None:
            self.t_batch_done = time.perf_counter()

    def mark_llm_first_sentence(self) -> None:
        if self.t_llm_first_sentence is None:
            self.t_llm_first_sentence = time.perf_counter()

    def mark_tts_first_chunk(self) -> None:
        if self.t_tts_first_chunk is None:
            self.t_tts_first_chunk = time.perf_counter()

    def on_first_play(self) -> None:
        if not self._closed and self.t_playback_start is None:
            self.t_playback_start = time.perf_counter()
        self.finish(status="ok")

    def on_abort(self, reason: str = "aborted") -> None:
        if reason.startswith("error:"):
            self.finish(status="error")
        elif reason == "empty":
            self.finish(status="empty")
        else:
            self.finish(status="aborted")

    def finish(self, status: str = "ok", *, error: Optional[BaseException] = None) -> None:
        if self._closed:
            return
        self._closed = True
        if self._on_close is not None:
            with contextlib.suppress(Exception):
                self._on_close(self)
        metrics = record_voice_turn_metrics(
            self.t_start,
            t_stt_done=self.t_stt_done,
            t_batch_done=self.t_batch_done,
            t_llm_first_sentence=self.t_llm_first_sentence,
            t_tts_first_chunk=self.t_tts_first_chunk,
            t_playback_start=self.t_playback_start,
            smart_turn_ms=self.smart_turn_ms,
        )
        self.voice_span.set(
            stt_ms=metrics["stt_ms"],
            batch_ms=metrics["batch_ms"],
            smart_turn_ms=metrics["smart_turn_ms"],
            llm_ttfb_ms=metrics["llm_ttfb_ms"],
            tts_init_ms=metrics["tts_init_ms"],
            total_to_audio_ms=metrics["total_to_audio_ms"],
            provider=self.provider,
            vad_backend=self.vad_backend,
            turn_backend=self.turn_backend,
            status=status,
        )
        if status == "ok":
            logger.info(metrics["summary"])
        self.voice_span.end(status=status, error=error)


def compute_batch_wait_seconds(
    human_count: Optional[int],
    other_in_flight_count: int,
    last_other_speaker_ts: Optional[float],
    now: float,
) -> float:
    """Calcula la espera de consolidación multi-speaker sin penalizar al hablante en solitario."""
    if human_count is None or other_in_flight_count > 0:
        return 0.15
    if last_other_speaker_ts is not None and (now - last_other_speaker_ts) < 1.5:
        return 0.15
    return 0.0


def _stop_vc_playback_only(vc: Any) -> None:
    """Detiene solo la reproducción de audio sin cortar voice_recv.

    VoiceRecvClient.stop() llama a stop_playing() y stop_listening(), matando el
    AudioReader y el UserSpeechAudioSink.
    """
    if vc is None:
        return
    stop_playing = getattr(vc, "stop_playing", None)
    if callable(stop_playing):
        stop_playing()
        return
    stop_fn = getattr(vc, "stop", None)
    if callable(stop_fn):
        stop_fn()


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

LEAVE_TRIGGER_RE = re.compile(
    r"(?:/leave|!leave|"
    r"\b(?:puedes?\s+irte|descon[eé]ct[aá](?:te)?|descor+ect[aá](?:te)?|"
    r"sal(?:te)?\s+(?:del\s+canal|de\s+(?:la\s+llamada|aqu[ií]|voz))|"
    r"v[eé]te\s+(?:del\s+canal|de\s+la\s+llamada)|"
    r"(?:chao|adi[oó]s|bye)\s+(?:ori[oó]n|hermes)|"
    r"desconexi[oó]n|ret[ií]rate|ap[aá]gate)\b)",
    re.IGNORECASE,
)


def _matches_leave_trigger(text: str) -> bool:
    low = (text or "").lower()
    return bool(LEAVE_TRIGGER_RE.search(low) or any(trig in low for trig in LEAVE_TRIGGER_PHRASES))


SILENCE_OR_PAUSE_RE = re.compile(
    r"\b(?:c[aá]llate|sil[eé]nci[ae](?:te)?|guarda\s+silencio|haz\s+silencio|en\s+silencio|"
    r"esp[eé]ra(?:me|te)?|aguanta|aguarda|un\s+(?:momento|segundo|segundito|toque)|"
    r"pausa(?:\s+esto)?|detente|para\s+de\s+hablar|deja\s+de\s+hablar|no\s+hables|shh+)\b",
    re.IGNORECASE,
)

USER_CONVERSATION_TTL_SECONDS = 30.0
ROOM_FOLLOWUP_TTL_SECONDS = 12.0
_LEADING_GREETING_FILLER_RE = re.compile(
    r"^[¡¿\s]*(?:oye|hey|eh|che|we|wey|bro|ey|mira|bueno|ah|oiga)[\s,]+",
    re.IGNORECASE,
)
_WAKE_WORD_NAMES = frozenset({"orion", "orión", "hermes", "orionxn", "bot"})
_ROOM_FOLLOWUP_DIRECTIVE = (
    "[MODO SALA ACTIVA]: Este participante habló sin decir 'Orión' justo después de tu última respuesta. "
    "Si te está hablando a ti, continuando el tema o comentando lo que dijiste, respóndele naturalmente. "
    "Si le está hablando a otra persona del canal (charla paralela), responde EXACTAMENTE [SILENCE] sin nada más."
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
        self.listen_mode = "wake_word"  # 'wake_word' (solo cuando le dirigen la palabra) o 'continuous'
        self.preset_name = "normal"
        self.voice_name = VOICE_PRESETS["normal"]["voice"]
        self.voice_rate = VOICE_PRESETS["normal"]["rate"]
        self.voice_pitch = VOICE_PRESETS["normal"]["pitch"]
        self.voice_engine = getattr(config, "VOICE_ENGINE_DEFAULT", "classic")
        self.live_session: Optional[Any] = None
        try:
            from voice_engine.livekit_worker import LiveKitVoiceWorker

            self.livekit_worker = LiveKitVoiceWorker(room_name=f"guild_{guild_id}")
        except Exception:
            self.livekit_worker = None
        self.sink: Optional[UserSpeechAudioSink] = None
        self.turn_lock = asyncio.Lock()
        self.pending_speaker_turns: List[Tuple[discord.Member, str, float]] = []
        self._last_speaker_activity_ts: Dict[int, float] = {}
        self._in_flight_stt_tokens: Dict[int, int] = {}
        self._stt_token_seq: int = 0
        self.vad_detector = VadTurnDetector(barge_in_rms_floor=BARGE_IN_RMS_FLOOR)
        self.smart_turn = SmartTurnV3Onnx()
        self._last_smart_turn_ms: Dict[int, int] = {}
        self._vad_ready_lock = asyncio.Lock()
        self._active_turn_id: int = 0
        self._turn_next_seq: int = 0
        self._expected_enqueue_seq: int = 0
        self._queue_order_cond = asyncio.Condition()
        self._active_synth_tasks: set[asyncio.Task[Any]] = set()
        self._synth_inflight_count: int = 0
        self._active_turn_task: Optional[asyncio.Task[Any]] = None
        self._turn_abort_callbacks: Dict[int, Callable[[str], None]] = {}
        self._current_playback_done_event: Optional[asyncio.Event] = None
        self._tearing_down: bool = False
        self._user_conv_until: Dict[int, float] = {}
        self._room_followup_until: float = 0.0
        self._room_followup_candidates: set[int] = set()
        self.active_text_channel: Optional[discord.abc.Messageable] = None
        self.recent_image_messages: List[Tuple[float, discord.Message]] = []
        self.recent_call_chat: List[Tuple[float, str, str]] = []  # [(timestamp, author_label, text)]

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
        if self.is_synthesizing or self._synth_inflight_count > 0:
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

    def record_call_chat_message(self, message: discord.Message) -> None:
        """Registra mensajes de texto recientes escritos en el chat de la llamada (0ms latencia)."""
        clean_txt = (getattr(message, "clean_content", None) or getattr(message, "content", "") or "").strip()
        if not clean_txt:
            return
        author = getattr(message, "author", None)
        author_id = getattr(author, "id", 0)
        display_name = getattr(author, "display_name", "Usuario")
        author_label = display_name
        with contextlib.suppress(Exception):
            from orion_bot import load_known_user_identities

            ident = (load_known_user_identities() or {}).get(author_id)
            if isinstance(ident, dict):
                call_name = ident.get("primary_call_name") or ident.get("canonical_name")
                if call_name and call_name.lower() != display_name.lower():
                    author_label = f"{call_name} ({display_name})"
        now = time.time()
        self.recent_call_chat.append((now, author_label, clean_txt[:240]))
        self.recent_call_chat = [(t, a, c) for t, a, c in self.recent_call_chat if now - t < 600][-10:]

    def _build_recent_call_chat_context(self) -> str:
        now = time.time()
        fresh = [(a, c) for t, a, c in self.recent_call_chat if now - t < 1800][-8:]
        if not fresh:
            return "[💬 CHAT DE TEXTO DE LA LLAMADA]: (sin mensajes de texto recientes; si preguntan por el chat, dilo claramente y NO inventes mensajes)."
        lines = [f"- {a}: {c}" for a, c in fresh]
        return "[💬 CHAT DE TEXTO DE LA LLAMADA (mensajes reales recientes)]:\n" + "\n".join(lines)

    async def seed_recent_call_chat(self, channel: Any) -> None:
        """Precarga los últimos mensajes humanos del chat de texto de la llamada al conectar."""
        if not channel or not hasattr(channel, "history"):
            return
        try:
            fetched: List[discord.Message] = []
            async for msg in channel.history(limit=15):
                if getattr(getattr(msg, "author", None), "bot", False):
                    continue
                if (getattr(msg, "clean_content", None) or getattr(msg, "content", "") or "").strip():
                    fetched.append(msg)
                    if len(fetched) >= 8:
                        break
            for msg in reversed(fetched):
                self.record_call_chat_message(msg)
        except Exception as exc:
            logger.debug("Aviso precargando historial del chat de llamada: %s", exc)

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
        Busca imágenes recientes compartidas en caché local de voz y, si hace falta y hay
        intención visual explícita, consulta historial REST del canal de voz/texto.
        """
        strict_visual_keywords = (
            "imagen",
            "imágenes",
            "imagenes",
            "foto",
            "fotos",
            "captura",
            "screenshot",
            "pantalla",
            "ves",
            "dibujo",
            "diseño",
            "diseños",
            "outfit",
            "avatar",
            "mira",
            "mirá",
        )
        p_lower = speech_prompt.lower()
        has_visual_keyword = any(re.search(rf"\b{k}\b", p_lower) for k in strict_visual_keywords)
        lookback_sec = 600.0 if has_visual_keyword else 240.0

        now = time.time()
        collected_images: List[Dict[str, Any]] = []
        if self.recent_image_messages:
            collected_images = self._collect_images_from_buffer(self.recent_image_messages, now, lookback_sec)

        if not collected_images and has_visual_keyword:
            candidate_channels: List[discord.abc.Messageable] = []
            member_voice = getattr(member, "voice", None)
            if member_voice and getattr(member_voice, "channel", None):
                candidate_channels.append(member_voice.channel)
            if self.active_text_channel and self.active_text_channel not in candidate_channels:
                candidate_channels.append(self.active_text_channel)
            collected_images = await self._collect_images_from_channels(candidate_channels, now, lookback_sec)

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
                if not leave_state["triggered"] and _matches_leave_trigger(user_full):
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

    async def _fallback_to_classic(self, reason: str) -> None:
        """Cambia el motor de voz a Classic (Whisper + EdgeTTS) si Gemini Live falla de forma fatal."""
        self.stop_live_session()
        if self.voice_engine == "classic":
            return
        self.voice_engine = "classic"
        await self.start_worker()
        _track_voice_task(asyncio.create_task(self.ensure_vad_ready()))
        logger.warning(
            f"🔄 [Voice Fallback] Gemini Live detenido ({reason}). Cambiado automáticamente a Classic (Whisper + EdgeTTS)."
        )
        if self.active_text_channel:
            with contextlib.suppress(Exception):
                await self.active_text_channel.send(
                    "⚠️ **Gemini Live no disponible** (créditos/sesión agotados). "
                    "Cambié automáticamente al modo **Classic (Whisper STT + EdgeTTS)** para seguir escuchando en la llamada."
                )

    def _on_live_fatal_error(self, exc: Exception) -> None:
        _track_voice_task(asyncio.create_task(self._fallback_to_classic(str(exc))))

    async def start_live_session(self, vc: discord.VoiceClient):
        if not GeminiLiveSession or not getattr(config, "GEMINI_LIVE_API_KEY", ""):
            logger.warning("⚠️ Gemini Live sin API key o SDK: cambiando a modo Classic (Whisper + EdgeTTS).")
            await self._fallback_to_classic("Falta GEMINI_LIVE_API_KEY o SDK")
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
            on_fatal_error=self._on_live_fatal_error,
            permission_level=live_permission_level,
        )
        self.live_session.start()

        def after_live_playback(err: Optional[Exception]):
            if err:
                logger.error(f"❌ [Live] El AudioPlayer de Discord se detuvo con error ({self.guild_id}): {err}")

        # La fuente Live emite silencio cuando no hay audio, así que ocupa el player de forma permanente
        if vc.is_playing():
            _stop_vc_playback_only(vc)
        vc.play(self.live_session.audio_source, after=after_live_playback)

    def stop_live_session(self):
        if self.live_session:
            # Liberar el player: si no, el worker clásico falla con "Already playing audio"
            guild = self.bot.get_guild(self.guild_id)
            vc = guild.voice_client if guild else None
            if vc and getattr(vc, "source", None) is self.live_session.audio_source:
                _stop_vc_playback_only(vc)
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

    def ensure_voice_listener_alive(self, *, reason: str = "watchdog") -> bool:
        """Recupera automáticamente voice_recv si el listener/PacketRouter cayó mientras la escucha sigue activa."""
        if not self.is_listening or self._tearing_down or not voice_recv:
            return False
        guild = self.bot.get_guild(self.guild_id)
        vc = getattr(guild, "voice_client", None) if guild else None
        if vc is None or not vc.is_connected() or not hasattr(vc, "listen"):
            return False

        vc_listening = bool(hasattr(vc, "is_listening") and vc.is_listening())
        reader = getattr(vc, "_reader", None)
        router = getattr(reader, "packet_router", None) if reader is not None else None
        router_dead = router is not None and hasattr(router, "is_alive") and not router.is_alive()
        sink_dead = self.sink is None or not self.sink.is_running

        if vc_listening and not router_dead and not sink_dead:
            return False

        logger.warning(
            f"🩹 [Voice Watchdog] Listener voice_recv inactivo en guild {self.guild_id} "
            f"(reason={reason}, vc_listening={vc_listening}, router_dead={router_dead}, sink_dead={sink_dead}). "
            "Re-adjuntando escucha..."
        )
        if (vc_listening or router_dead) and hasattr(vc, "stop_listening"):
            with contextlib.suppress(Exception):
                vc.stop_listening()

        if self.sink is None or not self.sink.is_running:
            self.sink = UserSpeechAudioSink(self)
        vc.listen(self.sink)
        self.sink.start_watcher()
        return True

    async def start_worker(self):
        if self.current_task and not self.current_task.done():
            return
        self.current_task = asyncio.create_task(self._worker_loop())

    async def _cleanup_queue_item_resources(
        self,
        item: QueueAudioItem,
        audio_source: Any = None,
        abort_reason: Optional[str] = None,
    ) -> None:
        if abort_reason and item.on_abort is not None:
            with contextlib.suppress(Exception):
                item.on_abort(abort_reason)
        if audio_source is not None and hasattr(audio_source, "cleanup"):
            with contextlib.suppress(Exception):
                audio_source.cleanup()
        if hasattr(item.payload, "close"):
            with contextlib.suppress(Exception):
                item.payload.close()
        elif item.cleanup:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(Path(item.payload).unlink, missing_ok=True)

    def _prepare_vc_for_playback(self, vc: Any) -> None:
        if vc.is_playing():
            if self.live_session and getattr(vc, "source", None) is self.live_session.audio_source:
                self.stop_live_session()
                self.voice_engine = "classic"
            else:
                _stop_vc_playback_only(vc)

    async def _worker_loop(self):
        while True:
            raw_item = await self.queue.get()
            item = (
                raw_item
                if isinstance(raw_item, QueueAudioItem)
                else QueueAudioItem(payload=raw_item[0], turn_id=self._active_turn_id, cleanup=bool(raw_item[1]))
            )
            audio_source = None
            aborted_reason: Optional[str] = None
            try:
                if item.turn_id != self._active_turn_id:
                    aborted_reason = "stale"
                    continue
                guild = self.bot.get_guild(self.guild_id)
                if not guild or not guild.voice_client or not guild.voice_client.is_connected():
                    aborted_reason = "disconnected"
                    continue

                vc = guild.voice_client
                done_event = asyncio.Event()
                self._current_playback_done_event = done_event
                worker_loop = asyncio.get_running_loop()

                def after_playback(
                    err,
                    ev: asyncio.Event = done_event,
                    loop: asyncio.AbstractEventLoop = worker_loop,
                ):
                    if err:
                        logger.error(f"Error en reproducción de audio ({self.guild_id}): {err}")
                    if not loop.is_closed():
                        loop.call_soon_threadsafe(ev.set)

                self.is_playing = True
                self._prepare_vc_for_playback(vc)

                if hasattr(item.payload, "build_source"):
                    audio_source = item.payload.build_source()
                else:
                    audio_source = discord.FFmpegPCMAudio(item.payload)

                vc.play(audio_source, after=after_playback)
                if item.on_first_play is not None:
                    with contextlib.suppress(Exception):
                        item.on_first_play()
                await done_event.wait()
            except asyncio.CancelledError:
                aborted_reason = "cancelled"
                raise
            except Exception as e:
                aborted_reason = f"error:{e.__class__.__name__}"
                logger.error(f"Excepción en Voice Worker ({self.guild_id}): {e}")
            finally:
                self._current_playback_done_event = None
                self.is_playing = False
                if item.turn_id == self._active_turn_id and aborted_reason is None:
                    self.last_playback_stop_time = time.time()
                    now_mono = time.monotonic()
                    if any(dl > now_mono for dl in self._user_conv_until.values()):
                        self._room_followup_until = max(self._room_followup_until, now_mono + ROOM_FOLLOWUP_TTL_SECONDS)
                await self._cleanup_queue_item_resources(item, audio_source=audio_source, abort_reason=aborted_reason)
                if aborted_reason is None:
                    with contextlib.suppress(Exception):
                        self.ensure_voice_listener_alive(reason="post_playback")
                self.queue.task_done()

    def _resolve_tts_voice_params(
        self, voice: Optional[str], rate: Optional[str], pitch: Optional[str]
    ) -> Tuple[str, str, str]:
        selected_voice = voice or self.voice_name
        if selected_voice.lower() in POPULAR_VOICES:
            selected_voice = POPULAR_VOICES[selected_voice.lower()]
        return selected_voice, (rate or self.voice_rate), (pitch or self.voice_pitch)

    async def add_tts_speech(
        self,
        text: str,
        voice: Optional[str] = None,
        rate: Optional[str] = None,
        pitch: Optional[str] = None,
        *,
        turn_id: Optional[int] = None,
        on_tts_first_chunk: Optional[Callable[[], None]] = None,
        on_first_play: Optional[Callable[[], None]] = None,
        on_abort: Optional[Callable[[str], None]] = None,
    ):
        clean = clean_text_for_tts(text)
        if not clean:
            return False

        eff_turn_id = self._active_turn_id if turn_id is None else turn_id
        if eff_turn_id != self._active_turn_id:
            return False

        selected_voice, selected_rate, selected_pitch = self._resolve_tts_voice_params(voice, rate, pitch)
        spec = None
        enqueued = False
        self._synth_inflight_count += 1
        self.is_synthesizing = True
        try:
            spec = await synthesize_tts_stream_source(
                clean,
                selected_voice,
                rate=selected_rate,
                pitch=selected_pitch,
            )
            if spec is not None and on_tts_first_chunk is not None:
                with contextlib.suppress(Exception):
                    on_tts_first_chunk()
            if spec is None or eff_turn_id != self._active_turn_id:
                return False

            self.record_spoken_phrase(clean)
            await self.start_worker()
            await self.queue.put(
                QueueAudioItem(
                    payload=spec,
                    turn_id=eff_turn_id,
                    on_first_play=on_first_play,
                    on_abort=on_abort,
                )
            )
            enqueued = True
            return True
        except Exception as e:
            logger.error(f"Error sintetizando voz: {e}")
            return False
        finally:
            if spec is not None and not enqueued:
                with contextlib.suppress(Exception):
                    spec.close()
            if eff_turn_id == self._active_turn_id:
                self._synth_inflight_count = max(0, self._synth_inflight_count - 1)
                self.is_synthesizing = self._synth_inflight_count > 0

    async def _enqueue_streaming_sentence(
        self,
        captured_turn_id: int,
        sentence_text: str,
        *,
        seq: Optional[int] = None,
        already_counted: bool = False,
        on_tts_first_chunk: Optional[Callable[[], None]] = None,
        on_first_play: Optional[Callable[[], None]] = None,
        on_abort: Optional[Callable[[str], None]] = None,
    ) -> bool:
        if captured_turn_id != self._active_turn_id:
            return False

        clean_s = clean_text_for_tts(sentence_text)
        if not clean_s:
            if already_counted and captured_turn_id == self._active_turn_id:
                self._synth_inflight_count = max(0, self._synth_inflight_count - 1)
            return False

        if seq is None:
            seq = self._turn_next_seq
            self._turn_next_seq += 1
        if not already_counted:
            self._synth_inflight_count += 1

        cur_task: Optional[asyncio.Task[Any]] = None
        with contextlib.suppress(RuntimeError):
            cur_task = asyncio.current_task()
        if cur_task is not None:
            self._active_synth_tasks.add(cur_task)

        selected_voice, selected_rate, selected_pitch = self._resolve_tts_voice_params(None, None, None)
        spec = None
        enqueued = False
        try:
            try:
                spec = await synthesize_tts_stream_source(
                    clean_s,
                    selected_voice,
                    rate=selected_rate,
                    pitch=selected_pitch,
                )
            except Exception as exc:
                logger.error(f"Error sintetizando sentencia streaming: {exc}")
                spec = None

            if spec is not None and on_tts_first_chunk is not None:
                with contextlib.suppress(Exception):
                    on_tts_first_chunk()

            async with self._queue_order_cond:
                while seq != self._expected_enqueue_seq and captured_turn_id == self._active_turn_id:
                    await self._queue_order_cond.wait()

                if captured_turn_id == self._active_turn_id:
                    self._expected_enqueue_seq += 1
                    if spec is not None:
                        self.record_spoken_phrase(clean_s)
                        await self.start_worker()
                        await self.queue.put(
                            QueueAudioItem(
                                payload=spec,
                                turn_id=captured_turn_id,
                                on_first_play=on_first_play,
                                on_abort=on_abort,
                            )
                        )
                        enqueued = True
                    self._queue_order_cond.notify_all()
            return enqueued
        finally:
            if cur_task is not None:
                self._active_synth_tasks.discard(cur_task)
            if spec is not None and not enqueued:
                with contextlib.suppress(Exception):
                    spec.close()
            if captured_turn_id == self._active_turn_id:
                self._synth_inflight_count = max(0, self._synth_inflight_count - 1)

    def _schedule_streaming_sentence(
        self,
        captured_turn_id: int,
        sentence_text: str,
        *,
        on_tts_first_chunk: Optional[Callable[[], None]] = None,
        on_first_play: Optional[Callable[[], None]] = None,
        on_abort: Optional[Callable[[str], None]] = None,
    ) -> Optional[asyncio.Task[bool]]:
        if captured_turn_id != self._active_turn_id:
            return None
        clean_s = clean_text_for_tts(sentence_text)
        if not clean_s:
            return None
        seq = self._turn_next_seq
        self._turn_next_seq += 1
        self._synth_inflight_count += 1
        task = asyncio.create_task(
            self._enqueue_streaming_sentence(
                captured_turn_id,
                clean_s,
                seq=seq,
                already_counted=True,
                on_tts_first_chunk=on_tts_first_chunk,
                on_first_play=on_first_play,
                on_abort=on_abort,
            )
        )
        self._active_synth_tasks.add(task)
        task.add_done_callback(self._active_synth_tasks.discard)
        return task

    def _dispatch_subsequent_speech(
        self,
        sentences: List[str],
        voice: Optional[str],
        *,
        captured_turn_id: Optional[int] = None,
        on_tts_first_chunk: Optional[Callable[[], None]] = None,
        on_first_play: Optional[Callable[[], None]] = None,
        on_abort: Optional[Callable[[str], None]] = None,
        fallback_needed: bool = False,
    ) -> None:
        target_turn = self._active_turn_id if captured_turn_id is None else captured_turn_id

        async def _synthesize_subsequent():
            any_enqueued = not fallback_needed
            for s in sentences:
                if target_turn != self._active_turn_id:
                    break
                ok = await self.add_tts_speech(
                    s,
                    voice,
                    turn_id=target_turn,
                    on_tts_first_chunk=on_tts_first_chunk,
                    on_first_play=on_first_play,
                    on_abort=on_abort,
                )
                if ok:
                    any_enqueued = True
            if not any_enqueued and on_abort is not None:
                with contextlib.suppress(Exception):
                    on_abort("aborted" if target_turn != self._active_turn_id else "empty")

        task = asyncio.create_task(_synthesize_subsequent())
        self._active_synth_tasks.add(task)
        task.add_done_callback(self._active_synth_tasks.discard)
        if self.sink:
            self.sink._speech_tasks.add(task)
            task.add_done_callback(self.sink._speech_tasks.discard)

    async def enqueue_sentences(
        self,
        text: str,
        voice: Optional[str] = None,
        *,
        turn_id: Optional[int] = None,
        on_tts_first_chunk: Optional[Callable[[], None]] = None,
        on_first_play: Optional[Callable[[], None]] = None,
        on_abort: Optional[Callable[[str], None]] = None,
    ) -> bool:
        """
        Sintetiza texto dividiéndolo en oraciones para reproducción anticipada (Early Audio Playback).
        La primera oración arranca el reproductor de inmediato, mientras las restantes se sintetizan en paralelo.
        """
        clean = clean_text_for_tts(text)
        if not clean:
            return False

        captured_turn_id = self._active_turn_id if turn_id is None else turn_id
        self.record_spoken_phrase(clean)
        sentences = _group_into_sentences(clean)
        if not sentences or len(sentences) == 1:
            target = sentences[0] if sentences else clean
            return await self.add_tts_speech(
                target,
                voice,
                turn_id=captured_turn_id,
                on_tts_first_chunk=on_tts_first_chunk,
                on_first_play=on_first_play,
                on_abort=on_abort,
            )

        first_ok = await self.add_tts_speech(
            sentences[0],
            voice,
            turn_id=captured_turn_id,
            on_tts_first_chunk=on_tts_first_chunk,
            on_first_play=on_first_play,
            on_abort=on_abort,
        )
        if captured_turn_id == self._active_turn_id:
            self._dispatch_subsequent_speech(
                sentences[1:],
                voice,
                captured_turn_id=captured_turn_id,
                on_tts_first_chunk=None if first_ok else on_tts_first_chunk,
                on_first_play=None if first_ok else on_first_play,
                on_abort=None if first_ok else on_abort,
                fallback_needed=not first_ok,
            )
            return True

        return first_ok

    def _touch_user_conversation(self, uid: int, *, open_room_window: bool = False) -> None:
        now_mono = time.monotonic()
        self._user_conv_until[uid] = now_mono + USER_CONVERSATION_TTL_SECONDS
        if open_room_window:
            self._room_followup_until = max(self._room_followup_until, now_mono + ROOM_FOLLOWUP_TTL_SECONDS)

    def _expire_user_conversation(self, uid: int) -> None:
        self._user_conv_until.pop(uid, None)
        self._room_followup_candidates.discard(uid)
        now_mono = time.monotonic()
        if not any(dl > now_mono for dl in self._user_conv_until.values()):
            self._room_followup_until = 0.0

    def _has_active_user_conversation(self, uid: int) -> bool:
        return time.monotonic() < self._user_conv_until.get(uid, 0.0)

    def _can_barge_in(self, uid: int) -> bool:
        """En llamadas grupales (>1 humano) en modo wake_word, solo usuarios con sesión activa interrumpen."""
        if self.listen_mode != "wake_word":
            return True
        guild = self.bot.get_guild(self.guild_id)
        vc = guild.voice_client if guild else None
        members = getattr(getattr(vc, "channel", None), "members", None)
        if not isinstance(members, list | tuple | set):
            return True
        human_count = sum(1 for m in members if not getattr(m, "bot", False))
        if human_count <= 1:
            return True
        return self._has_active_user_conversation(uid)

    def _collect_other_human_names(self, speaker_id: int) -> set[str]:
        guild = self.bot.get_guild(self.guild_id)
        vc = guild.voice_client if guild else None
        members = getattr(getattr(vc, "channel", None), "members", None)
        if not isinstance(members, list | tuple | set):
            return set()
        known_ids: Dict[int, Any] = {}
        with contextlib.suppress(Exception):
            from orion_bot import load_known_user_identities

            known_ids = load_known_user_identities() or {}
        names: set[str] = set()
        for m in members:
            if getattr(m, "bot", False) or getattr(m, "id", None) == speaker_id:
                continue
            for raw_n in (getattr(m, "display_name", ""), getattr(m, "name", "")):
                for tok in re.findall(r"[^\W_]+", str(raw_n).lower()):
                    if len(tok) >= 3 and tok not in _WAKE_WORD_NAMES:
                        names.add(tok)
                        break
            ident = known_ids.get(getattr(m, "id", None))
            if isinstance(ident, dict):
                candidates = [ident.get("canonical_name", ""), ident.get("primary_call_name", "")]
                candidates.extend(ident.get("aliases", []) or [])
                for raw_n in candidates:
                    tok = str(raw_n).strip().lower()
                    if len(tok) >= 3 and tok not in _WAKE_WORD_NAMES:
                        names.add(tok)
        return names

    def _is_addressed_to_other_human(self, speaker_id: int, text: str) -> bool:
        other_names = self._collect_other_human_names(speaker_id)
        if not other_names:
            return False
        trimmed = _LEADING_GREETING_FILLER_RE.sub("", text.strip())
        first_match = re.match(r"^[¡¿\s]*([^\W_]+)", trimmed)
        if not first_match:
            return False
        return first_match.group(1).lower() in other_names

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
        logger.info(f'📝 [Whisper Transcripción] {member.display_name}: "{clean_prompt}"')

        is_echo, echo_ratio, matched_phrase = self.is_acoustic_self_echo(clean_prompt)
        if is_echo:
            logger.warning(
                f"🔇 [Anti-Eco Acústico] Transcripción atribuida a {member.display_name} descartada "
                f"(similitud={echo_ratio:.2f}) por coincidir con la voz reciente de Orion: "
                f'"{clean_prompt}" (eco de: "{matched_phrase[:60]}...")'
            )
            return None

        if not is_meaningful_voice_transcript(clean_prompt):
            logger.debug(f"Descartada alucinación de Whisper: '{clean_prompt}'")
            return None

        target_prompt = clean_prompt
        wake_match = re.search(r"\b(orion|orión|hermes|orionxn|bot)\b", clean_prompt, re.IGNORECASE)
        is_pause_cmd = False
        if wake_match:
            stripped = re.sub(
                r"^[¡¿\s]*(?:orion|orión|hermes|orionxn|bot)[,\s:.\-!?¡¿]*",
                "",
                clean_prompt,
                flags=re.IGNORECASE,
            ).strip()
            if stripped and re.search(r"[^\W_]", stripped):
                target_prompt = stripped
            is_pause_cmd = bool(
                SILENCE_OR_PAUSE_RE.search(target_prompt)
                and len(target_prompt.split()) <= 6
                and "?" not in target_prompt
            )
            if not is_pause_cmd:
                self._room_followup_candidates.discard(member.id)
                self._touch_user_conversation(member.id)
        elif self.listen_mode == "wake_word":
            if self._has_active_user_conversation(member.id):
                is_pause_cmd = bool(
                    SILENCE_OR_PAUSE_RE.search(target_prompt)
                    and len(target_prompt.split()) <= 6
                    and "?" not in target_prompt
                )
                if not is_pause_cmd:
                    if self._is_addressed_to_other_human(member.id, clean_prompt):
                        logger.info(f"🟡 [Dirigido a otro humano] '{clean_prompt}' de {member.display_name}; omitido.")
                        return None
                    self._room_followup_candidates.discard(member.id)
                    self._touch_user_conversation(member.id)
            elif time.monotonic() < self._room_followup_until:
                if self._is_addressed_to_other_human(member.id, clean_prompt):
                    logger.info(f"🟡 [Sala Activa -> otro humano] '{clean_prompt}' de {member.display_name}; omitido.")
                    return None
                self._room_followup_candidates.add(member.id)
            else:
                logger.info(
                    f"🟡 [Wake Word No Detectado] '{clean_prompt}' de {member.display_name}. (Usa /listen_mode continuo si quieres que escuche todo)."
                )
                return None
        else:
            is_pause_cmd = bool(
                SILENCE_OR_PAUSE_RE.search(target_prompt)
                and len(target_prompt.split()) <= 6
                and "?" not in target_prompt
            )

        if is_pause_cmd:
            logger.info(f"🤫 [Voice Pause] Silencio/espera solicitado por {member.display_name}: '{clean_prompt}'")
            self._expire_user_conversation(member.id)
            self._abort_audio_pipeline(abort_reason="user_pause")
            return None

        return clean_prompt, target_prompt

    async def ensure_vad_ready(self) -> None:
        """Verifica o descarga modelos ONNX de Silero VAD v5.1.2 y SmartTurn v3.2 sin bloquear el loop."""
        async with self._vad_ready_lock:
            if not self.vad_detector.vad.is_onnx_loaded:
                vad_path = await asyncio.to_thread(ensure_silero_vad_model, auto_download=True)
                if vad_path is not None:
                    loaded_vad = await asyncio.to_thread(SileroVadOnnx, vad_path)
                    if loaded_vad.is_onnx_loaded:
                        self.vad_detector.upgrade_vad(loaded_vad)
            if not self.smart_turn.is_onnx_loaded:
                turn_path = await asyncio.to_thread(ensure_smart_turn_model, auto_download=True)
                if turn_path is not None:
                    loaded_turn = await asyncio.to_thread(SmartTurnV3Onnx, turn_path)
                    if loaded_turn.is_onnx_loaded:
                        self.smart_turn = loaded_turn

    async def _wake_queue_order_cond(self) -> None:
        async with self._queue_order_cond:
            self._queue_order_cond.notify_all()

    def _abort_audio_pipeline(self, *, abort_reason: str = "aborted") -> None:
        self._active_turn_id += 1
        self._turn_next_seq = 0
        self._expected_enqueue_seq = 0

        running_task = None
        with contextlib.suppress(RuntimeError):
            running_task = asyncio.current_task()

        if self._active_turn_task is not None and not self._active_turn_task.done():
            if self._active_turn_task is not running_task:
                self._active_turn_task.cancel()
        self._active_turn_task = None

        for stask in list(self._active_synth_tasks):
            if not stask.done() and stask is not running_task:
                stask.cancel()
        self._active_synth_tasks.clear()

        with contextlib.suppress(RuntimeError):
            loop = asyncio.get_running_loop()
            if not loop.is_closed():
                _track_voice_task(loop.create_task(self._wake_queue_order_cond()))

        while not self.queue.empty():
            try:
                queued = self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            try:
                payload = queued.payload if isinstance(queued, QueueAudioItem) else queued[0]
                if isinstance(queued, QueueAudioItem) and queued.on_abort is not None:
                    with contextlib.suppress(Exception):
                        queued.on_abort(abort_reason)
                if hasattr(payload, "close"):
                    with contextlib.suppress(Exception):
                        payload.close()
            finally:
                self.queue.task_done()

        done_ev = self._current_playback_done_event
        if done_ev is not None:
            done_ev.set()

        guild = self.bot.get_guild(self.guild_id)
        vc = guild.voice_client if guild else None
        if vc:
            with contextlib.suppress(Exception):
                _stop_vc_playback_only(vc)

        self.is_playing = False
        self.is_synthesizing = False
        self._synth_inflight_count = 0
        self.last_playback_stop_time = 0.0

        pending_cbs = getattr(self, "_turn_abort_callbacks", None)
        if isinstance(pending_cbs, dict) and pending_cbs:
            for cb in list(pending_cbs.values()):
                with contextlib.suppress(Exception):
                    cb(abort_reason)
            pending_cbs.clear()

    def interrupt_playback_for_barge_in(self, uid: int, pre_roll_pcm: bytes) -> None:
        """Interrumpe audio activo del bot al detectar habla sostenida del usuario e inyecta pre-roll."""
        self._abort_audio_pipeline(abort_reason="barge_in")
        if self.sink and self.sink.is_running:
            self.sink.buffers[uid] = bytearray(pre_roll_pcm)
            now_ts = time.time()
            self.sink.last_audio_time[uid] = now_ts
            self._last_speaker_activity_ts[uid] = now_ts

    async def _teardown_voice_session(
        self,
        *,
        disconnect: bool = True,
        stop_sink: bool = True,
        cancel_worker: bool = True,
        vc_override: Any = None,
    ) -> None:
        self._tearing_down = True
        try:
            self._user_conv_until.clear()
            self._room_followup_until = 0.0
            self._room_followup_candidates.clear()
            self.stop_live_session()
            self.pending_speaker_turns.clear()
            self._abort_audio_pipeline(abort_reason="teardown")

            running_task = None
            with contextlib.suppress(RuntimeError):
                running_task = asyncio.current_task()

            if stop_sink and self.sink:
                for st in list(getattr(self.sink, "_speech_tasks", ())):
                    if not st.done() and st is not running_task:
                        st.cancel()
                self.sink.stop()

            if cancel_worker and self.current_task and not self.current_task.done():
                if self.current_task is not running_task:
                    self.current_task.cancel()

            guild = self.bot.get_guild(self.guild_id)
            vc = vc_override or (guild.voice_client if guild else None)
            if vc:
                with contextlib.suppress(Exception):
                    vc.stop()
                if disconnect:
                    with contextlib.suppress(Exception):
                        await vc.disconnect(force=True)
        finally:
            self._tearing_down = False

    @staticmethod
    def _consolidate_speech_batch(batch: list, clean_prompt: str) -> dict:
        if len(batch) == 1:
            cur_member, cur_prompt, _ = batch[0]
            return {
                "speaker_display": cur_member.display_name,
                "speaker_id": cur_member.id,
                "channel_member": cur_member,
                "effective_target_prompt": cur_prompt,
                "raw_transcript": clean_prompt,
                "embed_author_name": f'{cur_member.display_name}: "{clean_prompt}"',
                "avatar_url": cur_member.display_avatar.url,
            }
        names = [m.display_name for m, _, _ in batch]
        unique_names = list(dict.fromkeys(names))
        dialogue_lines = [f'- {m.display_name}: "{p}"' for m, p, _ in batch]
        raw_joined = " ".join(p for _, p, _ in batch)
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
            "raw_transcript": raw_joined,
            "embed_author_name": f"{', '.join(unique_names)} (intervenciones simultáneas)",
            "avatar_url": batch[0][0].display_avatar.url,
        }

    def _resolve_shared_call_permission(self, speaker_id: int, get_user_permission_level) -> int:
        base_perm = get_user_permission_level(speaker_id)
        guild = self.bot.get_guild(self.guild_id)
        vc = guild.voice_client if guild else None
        members = getattr(getattr(vc, "channel", None), "members", None)
        if isinstance(members, list | tuple | set) and members:
            return _strictest_permission_level(members, get_user_permission_level, fallback=base_perm)
        return base_perm

    def _register_turn_abort(self, turn_id: int, cb: Callable[[str], None]) -> None:
        callbacks = getattr(self, "_turn_abort_callbacks", None)
        if isinstance(callbacks, dict):
            callbacks[turn_id] = cb

    def _unregister_turn_abort(self, turn_id: Optional[int], cb: Optional[Callable[[str], None]] = None) -> None:
        if turn_id is None:
            return
        callbacks = getattr(self, "_turn_abort_callbacks", None)
        if isinstance(callbacks, dict) and (cb is None or callbacks.get(turn_id) is cb):
            callbacks.pop(turn_id, None)

    async def _send_voice_transcript_embed(self, response: str, turn_info: dict) -> None:
        if not response or not self.active_text_channel:
            return
        try:
            embed = discord.Embed(description=response[:1200] + ("..." if len(response) > 1200 else ""), color=0x3498DB)
            embed.set_author(name=turn_info["embed_author_name"], icon_url=turn_info["avatar_url"])
            embed.set_footer(
                text=f"Voz: {self.voice_name.split('-')[2] if '-' in self.voice_name else self.voice_name}"
            )
            await self.active_text_channel.send(embed=embed)
        except Exception as te:
            logger.warning(f"No se pudo enviar embed de voz a texto: {te}")

    async def _pop_coalesced_voice_batch(
        self,
        member: discord.Member,
        target_prompt: str,
        clean_prompt: str,
        other_in_flight_count: int,
    ) -> Optional[dict]:
        async with self.turn_lock:
            if not any(m.id == member.id and p == target_prompt for m, p, _ in self.pending_speaker_turns):
                logger.debug(f"Turno de voz de {member.display_name} ya consolidado en batch multi-speaker.")
                return None

            guild = self.bot.get_guild(self.guild_id)
            vc = guild.voice_client if guild else None
            members = getattr(getattr(vc, "channel", None), "members", None)
            human_count = (
                sum(1 for m in members if not getattr(m, "bot", False))
                if isinstance(members, list | tuple | set)
                else None
            )
            now = time.time()
            last_other_ts = max(
                (ts for u, ts in self._last_speaker_activity_ts.items() if u != member.id), default=None
            )
            wait_sec = compute_batch_wait_seconds(human_count, other_in_flight_count, last_other_ts, now)
            if wait_sec > 0:
                await asyncio.sleep(wait_sec)
            batch = list(self.pending_speaker_turns)
            self.pending_speaker_turns.clear()
            if not batch:
                return None
            return self._consolidate_speech_batch(batch, clean_prompt)

    async def _run_voice_agent_turn(self, turn_info: dict, *, tracker: Optional[_VoiceTurnTracker] = None) -> str:
        captured_turn_id = self._active_turn_id
        turn_synth_tasks: List[asyncio.Task[bool]] = []
        streamed_sentence_count = 0
        response = ""
        try:
            from orion_bot import get_user_permission_level, router, run_agent_loop

            speaker_id = turn_info["speaker_id"]
            speaker_display = turn_info["speaker_display"]
            channel_member = turn_info["channel_member"]
            effective_target_prompt = turn_info["effective_target_prompt"]
            raw_lower = turn_info.get("raw_transcript", effective_target_prompt).lower()

            if _matches_leave_trigger(raw_lower):
                logger.info(f"🚪 [Classic Voice Intent Watcher] Trigger de salida detectado: '{raw_lower[:80]}'")
                await self._teardown_voice_session(disconnect=True, stop_sink=True, cancel_worker=True)
                return "aborted"

            shared_perm = self._resolve_shared_call_permission(speaker_id, get_user_permission_level)
            channel_for_agent = self.active_text_channel or (
                member_voice.channel if (member_voice := getattr(channel_member, "voice", None)) else None
            )

            image_urls, visual_context = await self.find_recent_voice_images(channel_member, effective_target_prompt)
            if image_urls:
                logger.info(
                    f"👁️ [Visión Multimodal en Voz] Inyectando {len(image_urls)} imagen(es) para {speaker_display}"
                )

            with contextlib.suppress(Exception):
                route_info = router.route(
                    effective_target_prompt,
                    perm_level=shared_perm,
                    voice_mode=True,
                    has_images=bool(image_urls),
                )
                if tracker is not None:
                    tracker.provider = (
                        "omniroute"
                        if (image_urls and getattr(config, "OMNIROUTE_API_KEY", ""))
                        else route_info.get("provider")
                    )

            is_heavy_or_action = (
                bool(image_urls)
                or bool(router.deep_regex.search(effective_target_prompt))
                or bool(router.voice_action_regex.search(effective_target_prompt))
            )

            captured_turn_id = self._active_turn_id
            if tracker is not None:
                tracker.turn_id = captured_turn_id
            with contextlib.suppress(RuntimeError):
                self._active_turn_task = asyncio.current_task()

            async def _on_voice_sentence(sentence: str):
                nonlocal streamed_sentence_count
                if captured_turn_id != self._active_turn_id:
                    return
                clean_s = clean_text_for_tts(sentence)
                if clean_s:
                    if tracker is not None:
                        tracker.mark_llm_first_sentence()
                    streamed_sentence_count += 1
                    logger.info(f'🔊 [Early TTS Sentence #{streamed_sentence_count}] "{clean_s}"')
                    task = self._schedule_streaming_sentence(
                        captured_turn_id,
                        clean_s,
                        on_tts_first_chunk=tracker.mark_tts_first_chunk if tracker else None,
                        on_first_play=tracker.on_first_play if tracker else None,
                        on_abort=tracker.on_abort if tracker else None,
                    )
                    if task is not None:
                        turn_synth_tasks.append(task)
                        if tracker is not None:
                            tracker.handed_off_to_audio = True
                            self._register_turn_abort(captured_turn_id, tracker.on_abort)

            self.is_synthesizing = True
            try:
                async with contextlib.AsyncExitStack() as stack:
                    if (
                        is_heavy_or_action
                        and self.active_text_channel
                        and callable(getattr(self.active_text_channel, "typing", None))
                    ):
                        try:
                            cm = self.active_text_channel.typing()
                            if hasattr(cm, "__aenter__"):
                                await stack.enter_async_context(cm)
                        except Exception as typing_err:
                            logger.debug("Aviso al entrar a typing() en canal de voz: %s", typing_err)

                    is_room_candidate = speaker_id in self._room_followup_candidates
                    self._room_followup_candidates.discard(speaker_id)
                    call_chat_ctx = self._build_recent_call_chat_context()
                    ctx_parts = [p for p in (visual_context, call_chat_ctx) if p]
                    if is_room_candidate:
                        ctx_parts.append(_ROOM_FOLLOWUP_DIRECTIVE)
                    agent_context = "\n".join(ctx_parts)
                    response = await run_agent_loop(
                        channel=channel_for_agent,
                        user_message=effective_target_prompt,
                        user_name=speaker_display,
                        user_id=speaker_id,
                        status_msg=None,
                        is_creator_private_dm=False,
                        image_urls=image_urls if image_urls else None,
                        forced_provider=None,
                        recent_channel_context=agent_context,
                        on_sentence=None if is_room_candidate else _on_voice_sentence,
                        voice_mode=True,
                        stream_timeout=10.0,
                        permission_level=shared_perm,
                        voice_preset=self.preset_name,
                    )
            finally:
                self.is_synthesizing = False
                self._active_turn_task = None

            if is_room_candidate and (not response or "[SILENCE]" in response.upper()):
                logger.info(f"🤫 [Sala Activa -> SILENCE] {speaker_display} no se dirigía a Orion; turno descartado.")
                return "filtered"

            if response and captured_turn_id == self._active_turn_id:
                self._touch_user_conversation(speaker_id, open_room_window=True)

            synth_results = await asyncio.gather(*turn_synth_tasks, return_exceptions=True) if turn_synth_tasks else []
            synth_enqueued = sum(1 for res in synth_results if res is True)

            fallback_enqueued = False
            if response and streamed_sentence_count == 0 and captured_turn_id == self._active_turn_id:
                if tracker is not None:
                    tracker.mark_llm_first_sentence()
                    self._register_turn_abort(captured_turn_id, tracker.on_abort)
                fallback_enqueued = await self.enqueue_sentences(
                    response,
                    turn_id=captured_turn_id,
                    on_tts_first_chunk=tracker.mark_tts_first_chunk if tracker else None,
                    on_first_play=tracker.on_first_play if tracker else None,
                    on_abort=tracker.on_abort if tracker else None,
                )

            await self._send_voice_transcript_embed(response, turn_info)

            if (synth_enqueued > 0 or fallback_enqueued) and captured_turn_id == self._active_turn_id:
                if tracker is not None:
                    tracker.handed_off_to_audio = True
                return "handed_off"
            return "aborted" if captured_turn_id != self._active_turn_id else "empty"
        except asyncio.CancelledError:
            if turn_synth_tasks:
                await asyncio.gather(*turn_synth_tasks, return_exceptions=True)
            return "aborted"
        except Exception as e:
            logger.error(f"Error procesando voz en el agente: {e}", exc_info=True)
            if turn_synth_tasks:
                synth_results = await asyncio.gather(*turn_synth_tasks, return_exceptions=True)
                if any(res is True for res in synth_results) and captured_turn_id == self._active_turn_id:
                    return "handed_off"
            return "aborted" if captured_turn_id != self._active_turn_id else "error"

    async def handle_user_speech(self, member: discord.Member, pcm_bytes: bytes):
        """Procesa el audio recibido de un usuario: STT -> Agent Loop -> TTS."""
        if not self.is_listening:
            return
        if getattr(self, "voice_engine", "classic") == "live" and self.live_session is not None:
            return

        t_start = time.perf_counter()
        smart_turn_ms = max(0, int(self._last_smart_turn_ms.pop(member.id, 0) or 0))
        vad_backend = self.vad_detector.vad.backend_name
        turn_backend = self.smart_turn.backend_name
        voice_span = telemetry.start_span(
            "voice",
            "voice_turn",
            caller=telemetry.hash_id(member.id),
            vad_backend=vad_backend,
            turn_backend=turn_backend,
        )
        tracker = _VoiceTurnTracker(
            voice_span,
            t_start=t_start,
            smart_turn_ms=smart_turn_ms,
            vad_backend=vad_backend,
            turn_backend=turn_backend,
            on_close=lambda tr: self._unregister_turn_abort(tr.turn_id, tr.on_abort),
        )
        close_status = "filtered"
        close_error: Optional[BaseException] = None

        self._last_speaker_activity_ts[member.id] = time.time()
        self._stt_token_seq += 1
        my_token = self._stt_token_seq
        self._in_flight_stt_tokens[my_token] = member.id
        other_in_flight_count = 0
        try:
            try:
                speech_data = await self._validate_user_speech(member, pcm_bytes)
                other_in_flight_count = sum(1 for tok in self._in_flight_stt_tokens if tok != my_token)
            finally:
                self._in_flight_stt_tokens.pop(my_token, None)

            if not speech_data:
                return
            tracker.mark_stt_done()

            clean_prompt, target_prompt = speech_data
            logger.info(f'🚀 [Encolando Turno de Voz] {member.display_name} -> "{target_prompt}"')
            self.pending_speaker_turns.append((member, target_prompt, time.time()))

            turn_info = await self._pop_coalesced_voice_batch(
                member, target_prompt, clean_prompt, other_in_flight_count
            )
            if not turn_info:
                return

            tracker.mark_batch_done()
            logger.info(f"🚀 [Ejecutando Agente por Voz] Hablante(s): {turn_info['speaker_display']}")
            span_token = telemetry._current_span.set(voice_span)
            try:
                close_status = await self._run_voice_agent_turn(turn_info, tracker=tracker)
            finally:
                with contextlib.suppress(ValueError):
                    telemetry._current_span.reset(span_token)

            if close_status != "handed_off":
                tracker.handed_off_to_audio = False
        except asyncio.CancelledError:
            close_status = "aborted"
            tracker.handed_off_to_audio = False
            raise
        except Exception as exc:
            close_status = "error"
            close_error = exc
            tracker.handed_off_to_audio = False
            raise
        finally:
            if not tracker.handed_off_to_audio:
                tracker.finish(status=close_status, error=close_error)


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
        """Captura imágenes y mensajes de texto del chat de la llamada mientras Orion está conectado a voz."""
        if not message.guild or message.author.bot:
            return
        vc = message.guild.voice_client
        if not vc:
            return
        mgr = self.managers.get(message.guild.id)
        if not mgr:
            return
        if message.attachments:
            has_imgs = any(
                (att.content_type and att.content_type.startswith("image/"))
                or att.filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif"))
                for att in message.attachments
            )
            if has_imgs:
                mgr.record_recent_image_message(message)

        vc_channel_id = getattr(getattr(vc, "channel", None), "id", None)
        active_text_id = getattr(mgr.active_text_channel, "id", None)
        msg_channel_id = getattr(getattr(message, "channel", None), "id", None)
        if msg_channel_id is not None and msg_channel_id in {vc_channel_id, active_text_id}:
            mgr.record_call_chat_message(message)

    @commands.Cog.listener("on_voice_state_update")
    async def _cleanup_on_bot_disconnect(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        """Limpia sesión Live y receptor de audio si desconectan a Orion del canal de voz."""
        if not self.bot.user or member.id != self.bot.user.id:
            return
        if before.channel is not None and after.channel is None:
            vc = getattr(member.guild, "voice_client", None)
            if vc and vc.is_connected():
                return
            mgr = self.managers.get(member.guild.id)
            if mgr:
                await mgr._teardown_voice_session(disconnect=False, stop_sink=True, cancel_worker=True)

    async def ensure_connected_and_listening(
        self,
        guild: discord.Guild,
        target_channel: discord.VoiceChannel,
        active_text_channel: Optional[discord.abc.Messageable] = None,
    ) -> Tuple[Any, GuildVoiceManager, str]:
        """Conecta o actualiza el VoiceClient garantizando VoiceRecvClient + UserSpeechAudioSink activos."""
        mgr = self.get_manager(guild.id)
        if active_text_channel is not None:
            mgr.active_text_channel = active_text_channel
        elif mgr.active_text_channel is None:
            mgr.active_text_channel = target_channel

        connect_cls = _resolve_voice_recv_cls()
        vc = getattr(guild, "voice_client", None)
        status = "connected"

        if vc is not None and vc.is_connected():
            if connect_cls is not None and not hasattr(vc, "listen"):
                mgr.stop_live_session()
                if mgr.sink:
                    mgr.sink.stop()
                await vc.disconnect(force=True)
                vc = None
                status = "upgraded"
            elif getattr(getattr(vc, "channel", None), "id", None) != target_channel.id:
                await vc.move_to(target_channel)
                status = "moved"
            else:
                status = "already"

        if vc is None or not vc.is_connected():
            vc = await target_channel.connect(cls=connect_cls) if connect_cls else await target_channel.connect()

        await mgr.start_worker()

        if voice_recv and hasattr(vc, "listen"):
            already_listening = bool(hasattr(vc, "is_listening") and vc.is_listening())
            if not already_listening:
                if mgr.sink:
                    mgr.sink.stop()
                mgr.sink = UserSpeechAudioSink(mgr)
                vc.listen(mgr.sink)
                mgr.sink.start_watcher()
                if status == "already":
                    status = "listening_reattached"
            elif mgr.sink:
                mgr.sink.start_watcher()

        if mgr.voice_engine == "live" and mgr.live_session is None:
            await mgr.start_live_session(vc)
        elif mgr.voice_engine == "classic":
            _track_voice_task(asyncio.create_task(mgr.ensure_vad_ready()))

        if not mgr.recent_call_chat:
            _track_voice_task(asyncio.create_task(mgr.seed_recent_call_chat(getattr(vc, "channel", target_channel))))

        return vc, mgr, status

    async def _connect_to_voice(
        self, ctx: commands.Context, target_channel: discord.VoiceChannel, mgr: GuildVoiceManager
    ) -> None:
        _, mgr, status = await self.ensure_connected_and_listening(
            ctx.guild,
            target_channel,
            active_text_channel=mgr.active_text_channel,
        )
        if status == "moved":
            await ctx.reply(
                f"🔊 Me moví al canal de voz **{target_channel.name}** (escucha activa, motor `{mgr.voice_engine}`)."
            )
            return
        if status == "already":
            await ctx.reply(
                f"🔊 Ya estoy conectado a **{target_channel.name}** con escucha activa (Modo: `{mgr.listen_mode}`, motor: `{mgr.voice_engine}`)."
            )
            return

        await ctx.reply(
            f'🎙️ **Conectado a {target_channel.name}**\n🟢 Escucha de micrófono **Activa** (Modo: `{mgr.listen_mode}`, Motor: `{mgr.voice_engine}`).\n💡 Di *"Orion, [tu pregunta]"* para hablar conmigo directamente.'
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
                await mgr._teardown_voice_session(
                    disconnect=True,
                    stop_sink=True,
                    cancel_worker=True,
                    vc_override=ctx.voice_client,
                )
            else:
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
                active_ch = ctx.channel if hasattr(ctx.channel, "history") else ctx.author.voice.channel
                await self.ensure_connected_and_listening(
                    ctx.guild, ctx.author.voice.channel, active_text_channel=active_ch
                )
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
                    _stop_vc_playback_only(ctx.voice_client)
                await mgr.start_live_session(ctx.voice_client)
                await ctx.reply(
                    "⚡ **Motor de Voz conmutado a Gemini 3.8 Live**\nConversación Full-Duplex nativa activa. ¡Habla e interrúmpeme con naturalidad!"
                )
            else:
                mgr.stop_live_session()
                if ctx.voice_client.is_playing():
                    _stop_vc_playback_only(ctx.voice_client)
                await mgr.start_worker()
                await mgr.ensure_vad_ready()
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
