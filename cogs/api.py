"""
cogs/api.py — OrionXn REST & WebSocket Gateway Bidireccional
============================================================
Enlace de alta velocidad y bidireccional entre OrionXn (OCI) y AGY (Termux / Dispositivos remotos).

Capacidades:
1. REST API:
   - POST /api/ask            -> Pregunta a la IA de Orion (recibe respuesta directa JSON)
   - POST /api/system/exec    -> Ejecuta comando bash en el contenedor/servidor
   - POST /api/system/restart -> Reinicia el bot / contenedor ordenadamente
   - POST /api/system/pull    -> Ejecuta git pull para actualizar el código de Orion
   - POST /api/file/write     -> Permite a AGY modificar archivos en Orion
   - POST /api/file/read      -> Permite a AGY leer archivos de Orion
   - POST /api/dispatch/agy   -> Encola o envía tareas hacia AGY
   - GET  /api/poll/agy       -> Polling para que AGY retire tareas pendientes
   - POST /api/poll/agy/reply -> AGY entrega resultado de tareas
   - GET  /api/health         -> Healthcheck público
   - GET  /api/status         -> Métricas del sistema protegidas

2. WebSocket Bidireccional (Full-Duplex):
   - GET  /ws/agy             -> Conexión persistente en tiempo real entre AGY y Orion
                                 (Orion puede mandar prompts/órdenes al celular de inmediato,
                                  y AGY puede enviar consultas a Orion y recibir streaming/respuestas)

3. Comandos en Discord:
   - !agy <orden>             -> Nero escribe en Discord y la orden viaja a Termux, mostrando el output.
   - !orion_restart           -> Reinicia Orion desde Discord.
   - !orion_pull              -> Actualiza y reinicia Orion desde Discord.

Autenticación:
   Bearer Token: config.DEADMAN_SECRET_KEY
"""

import asyncio
import contextlib
import json
import logging
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import discord
from aiohttp import WSMsgType, web
from discord.ext import commands

import config
import telemetry

logger = logging.getLogger("orionXn.api")

API_PORT = int(getattr(config, "API_PORT", 5050))
API_HOST = getattr(config, "API_HOST", "0.0.0.0")
MOD_CHANNEL_ID = 680605285789990965

# Constantes para SonarLint / Reusabilidad
ERR_INVALID_BODY = {"error": "Invalid JSON body"}
ERR_INVALID_JSON = {"error": "Invalid JSON"}
CORS_METHODS = "GET, POST, OPTIONS"
CORS_HEADERS = "Content-Type, Authorization"
HERMES_DB = str(getattr(config, "HERMES_DB_PATH", "hermes_memory.db"))
FIELD_NODE = "🎯 Nodo"
FIELD_VAULT_FILE = "📂 Archivo Vault"
VAULT_ORION_LOG = "`Vault/Logs/OrionXn.md`"
TAG_TAREA = "[📋 TAREA]"
TAG_REPORTE = "[📊 REPORTE]"
TAG_ALERTA = "[🚨 ALERTA]"
ROUTE_VOICE_TALK = "/api/voice/talk"
ROUTE_VOICE_TRANSCRIBE = "/api/voice/transcribe"
ROUTE_VOICE_SYNTHESIZE = "/api/voice/synthesize"
ROUTE_VOICE_STATUS = "/api/voice/status"
ROUTE_VOICE_WEBRTC_CONFIG = "/api/voice/webrtc/config"
ROUTE_VOICE_WEBRTC_OFFER = "/api/voice/webrtc/offer"
ROUTE_VOICE_PRESETS = "/api/voice/presets"
ROUTE_VOICE_RELOAD = "/api/voice/reload"

# Sondeos frecuentes que no abren traza (solo generarían ruido en data/telemetry.db)
_UNTRACED_PATHS = frozenset(
    {
        "/api/health",
        "/api/system",
        "/api/health/omniroute",
        "/api/poll/agy",
        "/api/sync/status",
        "/internal/portfolio/status",
    }
)


@web.middleware
async def _telemetry_middleware(request: web.Request, handler):
    """Abre un span raíz `api` por petición HTTP. Las conexiones WebSocket, OPTIONS y los sondeos no."""
    if (
        request.method == "OPTIONS"
        or request.path in _UNTRACED_PATHS
        or request.headers.get("Upgrade", "").lower() == "websocket"
    ):
        return await handler(request)

    http_exc: Optional[web.HTTPException] = None
    async with telemetry.span("api", f"{request.method} {request.path}", caller="api") as s:
        try:
            response = await handler(request)
        except web.HTTPException as e:
            http_exc = e
            response = e
        s.set(http_status=response.status)
        if response.status in (401, 403):
            s.status = "blocked"
        elif response.status >= 500:
            s.status = "error"
    if http_exc is not None:
        raise http_exc
    return response


ROUTE_VOICE_WS = "/api/voice/ws"
ROUTE_WS_VOICE = "/ws/voice"
DIAG_WORD = "diagnóstico"
DIAG_TAG = "[diag]"
DIAG_TERMS = ("diag", "diagnostico", DIAG_WORD)
PREFIX_STANDARD_NOTIFY = (TAG_TAREA, TAG_REPORTE, TAG_ALERTA, "📢", "🛰️")
DEFAULT_CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": CORS_METHODS,
    "Access-Control-Allow-Headers": CORS_HEADERS,
}


def _append_to_file(filepath: Path, content: str) -> None:
    """Escritura en disco aislada para no bloquear el event loop de asyncio."""
    with open(filepath, "a", encoding="utf-8") as f:
        f.write(content)


def _is_diag_payload(task_type: str, text: str = "", task_id: Any = "") -> bool:
    """Detecta si una directiva o log corresponde a un diagnóstico técnico."""
    t = (task_type or "").lower().strip()
    low = (text or "").lower()
    return (
        t in DIAG_TERMS
        or DIAG_TAG in low
        or DIAG_WORD in low
        or "diagnostico" in low
        or str(task_id).lower().startswith("diag_")
    )


def _node_presence(action: str, node: str, via: str = "", detail: str = "") -> None:
    """Anota la señal de un nodo en la constelación (nodes/). Nunca rompe el handler."""
    if not node:
        return
    try:
        from nodes.presence import get_presence

        presence = get_presence()
        if action == "connected":
            presence.connected(node)
        elif action == "disconnected":
            presence.disconnected(node)
        else:
            presence.record(node, via, detail)
    except Exception as e:
        logger.debug(f"[nodes] No se pudo anotar {action} de {node}: {e}")


def _is_node_target_match(node: str, target: str) -> bool:
    """Verifica si un nodo coincide con el destino de forma flexible y defensiva."""
    n = (node or "").lower().strip()
    t = (target or "").lower().strip()
    if not n or n in ("all", "*") or t in ("all", "*") or n == t:
        return True
    if n in ("agy-ide", "ide") and t in ("agy-ide", "ide", "pc", "desktop"):
        return True
    if n in ("agy-termux", "termux") and t in ("agy-termux", "termux", "android", "mobile"):
        return True
    return n in ("agy-kali", "kali", "wsl") and t in ("agy-kali", "kali", "wsl", "security", "testing")


def _convert_raw_pcm_to_wav(audio_data: bytes, sample_rate: int, channels: int) -> Optional[bytes]:
    try:
        proc = subprocess.Popen(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "s16le",
                "-ar",
                str(sample_rate),
                "-ac",
                str(channels),
                "-i",
                "pipe:0",
                "-f",
                "wav",
                "-acodec",
                "pcm_s16le",
                "-ar",
                "16000",
                "-ac",
                "1",
                "pipe:1",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        out, _ = proc.communicate(input=audio_data, timeout=5)
        if proc.returncode == 0 and out and len(out) > 44:
            return out
    except Exception:
        pass
    return None


def normalize_audio_to_wav(audio_data: bytes) -> bytes:
    """
    Normaliza cualquier flujo de audio (WebM Opus de navegador, Ogg, MP3, AAC, PCM crudo o WAV)
    a formato WAV estándar mono 16kHz 16-bit PCM, óptimo para Groq/OpenAI Whisper STT.
    """
    if not audio_data:
        return b""
    if audio_data.startswith(b"RIFF") and len(audio_data) > 44:
        return audio_data

    # 1. Intentar ffmpeg con auto-detección de contenedor (WebM, Ogg, MP3, etc.)
    try:
        proc = subprocess.Popen(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                "pipe:0",
                "-f",
                "wav",
                "-acodec",
                "pcm_s16le",
                "-ar",
                "16000",
                "-ac",
                "1",
                "pipe:1",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        out, _ = proc.communicate(input=audio_data, timeout=8)
        if proc.returncode == 0 and out and len(out) > 44:
            return out
    except Exception as e:
        logger.debug(f"ffmpeg autodetection error: {e}")

    # 2. Intentar como PCM s16le crudo (16kHz o 48kHz mono/stereo)
    for sample_rate, channels in ((16000, 1), (16000, 2), (48000, 1), (48000, 2)):
        converted = _convert_raw_pcm_to_wav(audio_data, sample_rate, channels)
        if converted:
            return converted

    return audio_data


def build_voice_system_prompt(preset_key: str, user_name: str = "Nero") -> str:
    """Genera el system prompt adecuado según el preset acústico y persona seleccionada."""
    if preset_key == "sensual_salome":
        style_prompt = (
            "Tu tono es íntimo, dulce, meloso, coquetón y seductor. Habla con calidez colombiana suave y cercana."
        )
    elif preset_key == "sensual_dalia":
        style_prompt = "Tu tono es suave, cálido, envolvente y aterciopelado. Habla con tranquilidad y afecto íntimo."
    elif preset_key == "sensual_elvira":
        style_prompt = "Tu tono es maduro, profundo, elegante y dominante. Habla con distinción y sensualidad sutil."
    elif preset_key == "sensual_catalina":
        style_prompt = "Tu tono es chileno suave, coqueta, relajada, cariñosa y cercana."
    elif preset_key == "sensual_alvaro":
        style_prompt = "Tu tono es de locutor nocturno de radio, grave, aterciopelado y carismático."
    else:
        style_prompt = "Tu tono es el de OrionXn: cercano, técnico, chileno natural, conciso y dinámico."

    return (
        f"Eres OrionXn, en conversación de voz en tiempo real con tu creador {user_name}.\n"
        f"DIRECTIVAS ESTRICTAS PARA VOZ:\n"
        f"1. Responde de forma hablada, fluida y concisa (1 a 3 frases máximo).\n"
        f"2. NUNCA uses viñetas (*, -), bloques de código (```), emojis excesivos ni tablas, ya que tu respuesta será leída por un sintetizador de voz.\n"
        f"3. {style_prompt}\n"
        f"4. Mantén una conversación natural y envolvente con {user_name}."
    )


def _clean_file_link(m):
    return f"`/{m.group(1).lstrip('/')}`"


def _sub_md_link(m):
    label = m.group(1).strip()
    raw_p = m.group(2).strip()
    clean_p = "/" + re.sub(r"^file://+", "", raw_p).lstrip("/")
    if label in (raw_p, clean_p, f"`{clean_p}`", f"`{raw_p}`"):
        return f"`{clean_p}`"
    return f"{label} (`{clean_p}`)"


def _is_multiline_block(inner: str) -> bool:
    if "```" in inner or len(inner) > 30:
        return True
    return any(inner.startswith(prefix) or f"\n{prefix}" in inner for prefix in ("#", "-", "*"))


def _sanitize_discord_notification_text(text: str) -> str:
    clean_text = re.sub(r"\[([^\]]+)\]\((file://[^\s\)]+)\)", _sub_md_link, text)
    clean_text = re.sub(r"`file://([^`]+)`", _clean_file_link, clean_text)
    clean_text = re.sub(r"<file://([^>]+)>", _clean_file_link, clean_text)
    clean_text = re.sub(r"\bfile://([^\s\)\],]+)", lambda m: f"/{m.group(1).lstrip('/')}", clean_text)

    stripped = clean_text.strip()
    if stripped.startswith("```") and stripped.endswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```") and lines[-1] == "```":
            inner = "\n".join(lines[1:-1]).strip()
            if _is_multiline_block(inner):
                clean_text = inner
    return clean_text


async def _extract_request_audio_bytes(request: web.Request) -> Tuple[Optional[bytes], Optional[str]]:
    import base64

    content_type = request.content_type
    if "multipart" in content_type:
        reader = await request.multipart()
        audio = bytearray()
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "audio":
                while chunk := await part.read_chunk():
                    audio.extend(chunk)
        return (bytes(audio) if audio else None, None)
    if "application/json" in content_type:
        try:
            body = await request.json()
            b64 = body.get("data") or body.get("audio") or ""
            return (base64.b64decode(b64) if b64 else None, None)
        except Exception as e:
            return (None, f"Invalid JSON or base64: {e}")
    raw = await request.read()
    return (raw if raw else None, None)


async def _stream_edge_tts_to_response(
    request: web.Request, clean: str, voice: str, rate: str, pitch: str, preset_key: str
) -> web.StreamResponse:
    import edge_tts

    stream_resp = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "audio/mpeg",
            "Access-Control-Allow-Origin": "*",
            "Cache-Control": "no-cache",
            "X-Voice-Preset": preset_key,
            "X-Voice-Name": voice,
        },
    )
    await stream_resp.prepare(request)
    try:
        comm = edge_tts.Communicate(clean, voice, rate=rate, pitch=pitch)
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                await stream_resp.write(chunk["data"])
        await stream_resp.write_eof()
    except Exception as e:
        logger.exception(f"Error en HTTP stream TTS: {e}")
    return stream_resp


async def _synthesize_edge_tts_b64(clean: str, voice: str, rate: str, pitch: str) -> str:
    import base64

    import edge_tts

    comm = edge_tts.Communicate(clean, voice, rate=rate, pitch=pitch)
    audio_bytes = bytearray()
    async for chunk in comm.stream():
        if chunk["type"] == "audio":
            audio_bytes.extend(chunk["data"])
    return base64.b64encode(audio_bytes).decode("utf-8")


async def _extract_voice_talk_multipart(request: web.Request) -> Tuple[str, str, str]:
    from cogs.voice import transcribe_speech_audio

    reader = await request.multipart()
    audio_bytes = bytearray()
    preset_key = "normal"
    user_name = "Nero"
    user_text = ""
    while part := await reader.next():
        if part.name == "audio":
            while chunk := await part.read_chunk():
                audio_bytes.extend(chunk)
        elif part.name == "preset":
            preset_key = (await part.text()).strip()
        elif part.name == "text":
            user_text = (await part.text()).strip()
        elif part.name == "user_name":
            user_name = (await part.text()).strip()

    if audio_bytes and not user_text:
        wav_bytes = normalize_audio_to_wav(bytes(audio_bytes))
        user_text = await transcribe_speech_audio(wav_bytes)
    return user_text, preset_key, user_name


async def _extract_voice_talk_params(request: web.Request) -> Tuple[Optional[str], str, str, Optional[str]]:
    """Extrae (user_text, preset_key, user_name, error_message) de una solicitud multipart o JSON."""
    if "multipart" in request.content_type:
        user_text, preset_key, user_name = await _extract_voice_talk_multipart(request)
    else:
        try:
            body = await request.json()
            user_text = body.get("text", "").strip()
            preset_key = body.get("preset", "normal")
            user_name = body.get("user_name", "Nero")
        except Exception:
            return None, "normal", "Nero", "Invalid body format"

    if not user_text:
        return None, preset_key, user_name, "No speech or text detected"

    return user_text, preset_key, user_name, None


async def _run_voice_llm_chat(preset_key: str, user_name: str, user_text: str) -> str:
    from inference import engine

    system_prompt = build_voice_system_prompt(preset_key, user_name)
    messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_text}]
    try:
        res = await engine.chat_completion(messages=messages, temperature=0.6, max_tokens=300)
        response_text = res.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
    except Exception as e:
        logger.exception(f"Error en inferencia de voz: {e}")
        response_text = f"Aquí estoy contigo, {user_name}. Dime qué necesitas."
    return response_text or f"Te escucho fuerte y claro, {user_name}."


class VoiceWSSession:
    """Maneja el ciclo de vida y streaming de audio bidireccional STT/TTS para una conexión WebSocket."""

    def __init__(
        self,
        ws: web.WebSocketResponse,
        session_id: str,
        user_name: str,
        preset_key: str,
        binary_audio_output: bool,
    ):
        self.ws = ws
        self.session_id = session_id
        self.user_name = user_name
        self.preset_key = preset_key
        self.binary_audio_output = binary_audio_output
        self.audio_buffer = bytearray()
        self.active_interaction_task: Optional[asyncio.Task] = None

    def cancel_active(self) -> None:
        if self.active_interaction_task and not self.active_interaction_task.done():
            self.active_interaction_task.cancel()
            self.active_interaction_task = None

    async def send_ready(self, is_authenticated: bool) -> None:
        from cogs.voice import VOICE_PRESETS

        await self.ws.send_json(
            {
                "type": "ready",
                "session_id": self.session_id,
                "authenticated": is_authenticated,
                "presets": VOICE_PRESETS,
                "current_preset": self.preset_key,
                "voice": VOICE_PRESETS.get(self.preset_key, {}).get("voice", ""),
                "sample_rate": 16000,
                "codecs_supported": ["pcm16", "webm_opus", "wav", "mp3"],
                "streaming": True,
                "binary_output_mode": self.binary_audio_output,
                "message": "OrionXn Voice Gateway activo y listo para streaming bidireccional.",
            }
        )

    async def _transcribe_audio(self, audio_data: bytes) -> Optional[str]:
        from cogs.voice import transcribe_speech_audio

        await self.ws.send_json({"type": "stt_status", "status": "transcribing"})
        t0_stt = time.time()
        wav_bytes = normalize_audio_to_wav(audio_data)
        if not wav_bytes or len(wav_bytes) < 1000:
            await self.ws.send_json({"type": "stt_status", "status": "silence_ignored"})
            return None

        user_text = await transcribe_speech_audio(wav_bytes)
        user_text = user_text.strip()
        stt_elapsed = round(time.time() - t0_stt, 2)

        hallucinations = (
            "gracias por ver",
            "gracias por su atención",
            "suscríbete",
            "suscribete",
            "subtítulos",
            "subtitulos",
            "thank you for watching",
            "gracias.",
            "gracias",
            "...",
            "you",
            "amara.org",
        )
        lower_text = user_text.lower().strip()
        if not user_text or (len(lower_text) < 30 and any(h in lower_text for h in hallucinations)):
            logger.debug(f"Descartada alucinación de Whisper en WS: '{user_text}'")
            await self.ws.send_json({"type": "stt_status", "status": "no_speech_detected"})
            return None

        logger.info(f"🎙️ [Voice WS STT ({stt_elapsed}s)] {self.user_name}: '{user_text}'")
        await self.ws.send_json(
            {"type": "transcript", "text": user_text, "is_final": True, "elapsed_seconds": stt_elapsed}
        )
        return user_text

    async def _run_llm_inference(self, user_text: str) -> str:
        from inference import engine

        await self.ws.send_json({"type": "thinking"})
        system_prompt = build_voice_system_prompt(self.preset_key, self.user_name)
        messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_text}]
        t0_llm = time.time()
        try:
            res = await engine.chat_completion(messages=messages, temperature=0.6, max_tokens=300)
            response_text = res.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
        except Exception as ie:
            logger.exception(f"Error en inferencia LLM para Voice WS: {ie}")
            response_text = f"Aquí estoy contigo, {self.user_name}. Te escucho."

        response_text = response_text or f"Te escucho fuerte y claro, {self.user_name}."
        llm_elapsed = round(time.time() - t0_llm, 2)
        logger.info(f"🧠 [Voice WS LLM ({llm_elapsed}s)] Orion: '{response_text[:80]}...'")
        await self.ws.send_json({"type": "llm_text_complete", "text": response_text, "elapsed_seconds": llm_elapsed})
        return response_text

    async def _stream_tts_output(self, response_text: str) -> None:
        import base64

        import edge_tts

        from cogs.voice import VOICE_PRESETS, clean_text_for_tts

        cfg = VOICE_PRESETS.get(self.preset_key, VOICE_PRESETS["normal"])
        clean_tts = clean_text_for_tts(response_text)
        await self.ws.send_json(
            {
                "type": "tts_start",
                "format": "mp3",
                "preset": self.preset_key,
                "voice": cfg["voice"],
                "rate": cfg["rate"],
                "pitch": cfg["pitch"],
                "text": response_text,
            }
        )

        comm = edge_tts.Communicate(clean_tts, cfg["voice"], rate=cfg["rate"], pitch=cfg["pitch"])
        chunk_index = 0
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                if self.binary_audio_output:
                    await self.ws.send_bytes(chunk["data"])
                else:
                    audio_b64 = base64.b64encode(chunk["data"]).decode("utf-8")
                    await self.ws.send_json(
                        {"type": "audio_chunk", "chunk_index": chunk_index, "data": audio_b64, "is_last": False}
                    )
                chunk_index += 1
            elif chunk["type"] in ("SentenceBoundary", "WordBoundary"):
                await self.ws.send_json(
                    {
                        "type": "timing_event",
                        "event_type": chunk["type"],
                        "offset": chunk.get("offset"),
                        "duration": chunk.get("duration"),
                        "text": chunk.get("text"),
                    }
                )

        await self.ws.send_json({"type": "tts_end", "total_chunks": chunk_index, "text": response_text})
        await self.ws.send_json({"type": "ready_for_speech"})

    async def run_pipeline(self, input_data: Any, is_audio: bool = True) -> None:
        try:
            if is_audio:
                user_text = await self._transcribe_audio(input_data)
                if not user_text:
                    return
            else:
                user_text = str(input_data).strip()

            response_text = await self._run_llm_inference(user_text)
            await self._stream_tts_output(response_text)
        except asyncio.CancelledError:
            logger.info(f"🛑 [Voice WS] Pipeline cancelado por interrupción ({self.session_id})")
            await self.ws.send_json({"type": "interrupted", "reason": "cancelled"})
            raise
        except Exception as ex:
            logger.exception(f"Error procesando voz en WS: {ex}")
            await self.ws.send_json({"type": "error", "message": str(ex)})

    async def handle_binary(self, data: bytes, is_authenticated: bool) -> bool:
        if not is_authenticated:
            await self.ws.send_json({"type": "error", "message": "Unauthorized. Authenticate first."})
            await self.ws.close(code=4401)
            return False

        if self.active_interaction_task and not self.active_interaction_task.done():
            self.cancel_active()
            await self.ws.send_json({"type": "interrupted", "reason": "user_speech_detected"})

        self.audio_buffer.extend(data)
        return True

    async def _handle_auth(self, payload: dict) -> Tuple[bool, bool]:
        import hmac

        token = payload.get("token", "")
        expected = str(getattr(config, "DEADMAN_SECRET_KEY", "")).strip()
        if token and hmac.compare_digest(token, expected):
            await self.ws.send_json({"type": "auth_ok", "session_id": self.session_id})
            return True, True
        await self.ws.send_json({"type": "error", "message": "Unauthorized token."})
        await self.ws.close(code=4401)
        return False, False

    async def _handle_init(self, payload: dict) -> None:
        from cogs.voice import VOICE_PRESETS

        req_preset = payload.get("preset")
        if req_preset and req_preset in VOICE_PRESETS:
            self.preset_key = req_preset
        if "user_name" in payload:
            self.user_name = payload.get("user_name")
        if "binary_output" in payload:
            self.binary_audio_output = bool(payload.get("binary_output"))
        await self.ws.send_json(
            {
                "type": "session_updated",
                "session_id": self.session_id,
                "preset": self.preset_key,
                "voice": VOICE_PRESETS.get(self.preset_key, {}).get("voice", ""),
                "user_name": self.user_name,
                "binary_output_mode": self.binary_audio_output,
            }
        )

    async def _handle_audio_chunk(self, payload: dict) -> None:
        import base64

        chunk_b64 = payload.get("data", "")
        if not chunk_b64:
            return
        try:
            if self.active_interaction_task and not self.active_interaction_task.done():
                self.cancel_active()
                await self.ws.send_json({"type": "interrupted", "reason": "user_speech_detected"})
            self.audio_buffer.extend(base64.b64decode(chunk_b64))
        except Exception as e:
            logger.debug(f"Error decodificando audio_chunk: {e}")

    async def _handle_audio_commit(self) -> None:
        if len(self.audio_buffer) > 0:
            captured = bytes(self.audio_buffer)
            self.audio_buffer.clear()
            self.cancel_active()
            self.active_interaction_task = asyncio.create_task(self.run_pipeline(captured, is_audio=True))
        else:
            await self.ws.send_json({"type": "stt_status", "status": "empty_buffer"})

    async def _handle_audio_blob(self, payload: dict) -> None:
        import base64

        blob_b64 = payload.get("data", "")
        if not blob_b64:
            return
        try:
            captured = base64.b64decode(blob_b64)
            self.audio_buffer.clear()
            self.cancel_active()
            self.active_interaction_task = asyncio.create_task(self.run_pipeline(captured, is_audio=True))
        except Exception as e:
            await self.ws.send_json({"type": "error", "message": f"Invalid audio blob: {e}"})

    async def _handle_text_prompt(self, payload: dict) -> None:
        from cogs.voice import VOICE_PRESETS

        prompt = payload.get("text", "").strip()
        if not prompt:
            return
        req_preset = payload.get("preset")
        if req_preset and req_preset in VOICE_PRESETS:
            self.preset_key = req_preset
        self.cancel_active()
        self.active_interaction_task = asyncio.create_task(self.run_pipeline(prompt, is_audio=False))

    async def _handle_set_preset(self, payload: dict) -> None:
        from cogs.voice import VOICE_PRESETS

        req_preset = payload.get("preset", "")
        if req_preset in VOICE_PRESETS:
            self.preset_key = req_preset
            await self.ws.send_json(
                {"type": "preset_changed", "preset": self.preset_key, "voice": VOICE_PRESETS[self.preset_key]["voice"]}
            )
        else:
            await self.ws.send_json({"type": "error", "message": f"Preset '{req_preset}' no válido"})

    async def handle_text(self, payload: dict, is_authenticated: bool) -> Tuple[bool, bool]:
        if not is_authenticated:
            return await self._handle_auth(payload)

        msg_type = payload.get("type", "")
        if msg_type == "init":
            await self._handle_init(payload)
        elif msg_type == "audio_chunk":
            await self._handle_audio_chunk(payload)
        elif msg_type in ("audio_end", "commit"):
            await self._handle_audio_commit()
        elif msg_type == "audio_blob":
            await self._handle_audio_blob(payload)
        elif msg_type == "text_prompt":
            await self._handle_text_prompt(payload)
        elif msg_type == "interrupt":
            self.cancel_active()
            self.audio_buffer.clear()
            await self.ws.send_json({"type": "interrupted", "reason": "client_request"})
        elif msg_type == "set_preset":
            await self._handle_set_preset(payload)
        elif msg_type == "ping":
            await self.ws.send_json({"type": "pong", "timestamp": time.time()})

        return True, True


class DiscordApprovalView(discord.ui.View):
    """View con botones de fallback para autorizar o denegar acciones remotas de Coding Harness."""

    def __init__(self, cog: Any, token_id: str, timeout: float = 60.0):
        super().__init__(timeout=timeout)
        self.cog = cog
        self.token_id = token_id
        self.message: Optional[discord.Message] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        creator_id = int(getattr(config, "CREATOR_ID", 0) or 0)
        if interaction.user.id != creator_id:
            await interaction.response.send_message("❌ No autorizado. Nivel 0 requerido.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Aprobar", style=discord.ButtonStyle.green, custom_id="hud_approval_approve")
    async def approve_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        status, approval = self.cog.approval_registry.resolve(self.token_id, approve=True, decided_by="discord")
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        msg = "✅ Acción aprobada vía Discord." if status in ("ok", "approved") else f"⚠️ Estado de aprobación: {status}"
        if not interaction.response.is_done():
            content = (
                f"{interaction.message.content}\n\n{msg}"
                if getattr(interaction, "message", None) and getattr(interaction.message, "content", None)
                else msg
            )
            await interaction.response.edit_message(content=content, view=self)
        else:
            await interaction.followup.send(msg, ephemeral=True)

    @discord.ui.button(label="Denegar", style=discord.ButtonStyle.red, custom_id="hud_approval_deny")
    async def deny_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        status, approval = self.cog.approval_registry.resolve(self.token_id, approve=False, decided_by="discord")
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        msg = "🛑 Acción denegada vía Discord." if status in ("ok", "denied") else f"⚠️ Estado de aprobación: {status}"
        if not interaction.response.is_done():
            content = (
                f"{interaction.message.content}\n\n{msg}"
                if getattr(interaction, "message", None) and getattr(interaction.message, "content", None)
                else msg
            )
            await interaction.response.edit_message(content=content, view=self)
        else:
            await interaction.followup.send(msg, ephemeral=True)

    async def on_timeout(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except Exception as e:
                logger.debug(f"[DiscordApprovalView] Error actualizando mensaje en timeout: {e}")


class ApiGateway(commands.Cog):
    """Gateway de comunicación bidireccional para agentes externos (AGY / Termux)."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.app = web.Application(middlewares=[_telemetry_middleware])
        self.runner: Optional[web.AppRunner] = None
        self.active_ws_clients: Set[web.WebSocketResponse] = set()
        self.active_voice_ws_clients: Set[web.WebSocketResponse] = set()
        self.pending_tasks_for_agy: asyncio.Queue = asyncio.Queue()
        self.pending_tasks_list: List[Dict[str, Any]] = []
        self.task_futures: Dict[str, asyncio.Future] = {}
        self.latest_agy_telemetry: Dict[str, Any] = {}
        self.last_hud_poll_ts: float = 0.0
        self.started_monotonic: float = time.monotonic()
        self.portfolio_controller: Any = None

        try:
            from hud_approvals import HudApprovalRegistry

            self.approval_registry = HudApprovalRegistry()
        except Exception as e:
            logger.warning(f"No se pudo inicializar HudApprovalRegistry: {e}")
            self.approval_registry = None

        try:
            from coding_harness.hud_bridge import HUD_STALE_FALLBACK_SECS, HarnessHudBridge

            self.hud_bridge = HarnessHudBridge(
                registry=self.approval_registry,
                is_hud_online=lambda: (time.time() - self.last_hud_poll_ts) <= HUD_STALE_FALLBACK_SECS,
                discord_notify=self.dispatch_harness_discord_notification,
            )
        except Exception as e:
            logger.warning(f"No se pudo inicializar HarnessHudBridge: {e}")
            self.hud_bridge = None

        try:
            self._wire_harness_bridge()
        except Exception as e:
            logger.warning(f"No se pudo cablear el harness worker en ApiGateway: {e}")

        self._setup_routes()

    def _wire_harness_bridge(self, worker: Any | None = None) -> None:
        """Conecta fail-closed approval gate y pipeline de eventos telemétricos hacia HarnessHudBridge."""
        try:
            from coding_harness.tools_adapter import get_shared_coding_worker

            target_worker = worker if worker is not None else get_shared_coding_worker()

            async def _harness_notify_pipeline(event_name: str, payload: Dict[str, Any]) -> None:
                if self.hud_bridge is not None:
                    if event_name.startswith("event_"):
                        kind_str = event_name[len("event_") :]
                        try:
                            from coding_harness.contracts import EventKind, HarnessEvent

                            kind = EventKind(kind_str)
                            job_id = str(payload.get("job_id") or "")
                            step = int(payload.get("step") or 0)
                            msg = str(payload.get("message") or "")
                            inner_payload = payload.get("payload")
                            event = HarnessEvent(kind=kind, step=step, message=msg, payload=inner_payload)
                            self.hud_bridge.on_harness_event(job_id, event)
                        except Exception as ex_evt:
                            logger.debug(f"Error procesando evento de harness: {ex_evt}")
                    try:
                        await self.hud_bridge.on_job_notify(event_name, payload)
                    except Exception as ex_notif:
                        logger.debug(f"Error en on_job_notify: {ex_notif}")

            async def _fail_closed_gate(job_id: str, action_type: str, summary: str) -> bool:
                if self.hud_bridge is not None:
                    return await self.hud_bridge.request_approval(job_id, action_type, summary)
                return False

            if target_worker is not None:
                target_worker.approval_gate = _fail_closed_gate
                if hasattr(target_worker, "runner") and target_worker.runner is not None:
                    target_worker.runner.approval_gate = _fail_closed_gate
                if hasattr(target_worker, "notify_fn"):
                    target_worker.notify_fn = _harness_notify_pipeline
        except Exception as exc:
            logger.debug(f"Aviso cableando harness bridge: {exc}")

    def _setup_routes(self):
        # Endpoints de consulta y ejecución (AGY -> Orion)
        self.app.router.add_post("/api/ask", self.handle_ask)
        self.app.router.add_post("/api/system/exec", self.handle_system_exec)
        self.app.router.add_post("/api/system/restart", self.handle_system_restart)
        self.app.router.add_post("/api/system/pull", self.handle_system_pull)
        self.app.router.add_post("/api/file/write", self.handle_file_write)
        self.app.router.add_post("/api/file/read", self.handle_file_read)

        # Endpoints de despacho y polling (Orion <-> AGY)
        self.app.router.add_post("/api/dispatch/agy", self.handle_dispatch_agy)
        self.app.router.add_get("/api/poll/agy", self.handle_poll_agy)
        self.app.router.add_post("/api/poll/agy/reply", self.handle_poll_agy_reply)
        self.app.router.add_post("/api/dispatch/agy/result", self.handle_poll_agy_reply)
        self.app.router.add_post("/api/dispatch/result", self.handle_poll_agy_reply)
        self.app.router.add_post("/api/dispatch/reply", self.handle_poll_agy_reply)
        self.app.router.add_get("/api/poll/agy/reply", self.handle_poll_agy_history)
        self.app.router.add_get("/api/poll/agy/history", self.handle_poll_agy_history)
        self.app.router.add_post("/api/notify", self.handle_notify_channel)
        self.app.router.add_post("/api/discord/send", self.handle_notify_channel)
        self.app.router.add_get("/api/logs", self.handle_get_logs)
        self.app.router.add_post("/api/sync/signal", self.handle_sync_signal)
        self.app.router.add_get("/api/sync/signal", self.handle_sync_signal)
        self.app.router.add_post("/api/notify/sync", self.handle_sync_signal)
        self.app.router.add_get("/api/sync/status", self.handle_sync_status)
        self.app.router.add_post("/api/sync/ack", self.handle_sync_ack)
        self.app.router.add_post("/api/compactor/compact", self.handle_compactor_compact)
        self.app.router.add_post("/api/mintaka/compact", self.handle_compactor_compact)
        self.app.router.add_post("/api/github/audit", self.handle_github_audit)
        self.app.router.add_options("/api/github/audit", self.handle_cors_options)

        # Endpoints del Coding Harness (autenticados vía _check_auth)
        self.app.router.add_post("/api/coding/jobs", self.handle_coding_jobs_create)
        self.app.router.add_get("/api/coding/jobs/{job_id}", self.handle_coding_job_status)
        self.app.router.add_post("/api/coding/jobs/{job_id}/abort", self.handle_coding_job_abort)

        # Rutas de Aprobaciones Remotas GPUI HUD / Discord
        self.app.router.add_post("/api/desktop/hud/approvals", self.handle_hud_approval_create)
        self.app.router.add_options("/api/desktop/hud/approvals", self.handle_cors_options)
        self.app.router.add_get("/api/desktop/hud/approvals/{token_id}", self.handle_hud_approval_get)
        self.app.router.add_options("/api/desktop/hud/approvals/{token_id}", self.handle_cors_options)
        self.app.router.add_post("/api/desktop/hud/approvals/{token_id}/decision", self.handle_hud_approval_decision)
        self.app.router.add_options("/api/desktop/hud/approvals/{token_id}/decision", self.handle_cors_options)

        # Rutas de revisión Judgment Day AI (§8)
        try:
            from reviewer.ai.api_routes import create_review_routes

            review_token = getattr(config, "ORION_REVIEW_TOKEN", None) or os.getenv("ORION_REVIEW_TOKEN")
            self.app.add_routes(
                create_review_routes(expected_token=review_token, discord_notifier=self._publish_review_to_discord)
            )
        except Exception as e:
            logger.warning(f"No se pudieron registrar las rutas de review: {e}")

        # Rutas internas para integración con el portafolio neroultranix.dev
        try:
            from api.portfolio_api import PortfolioApiController

            self.portfolio_controller = PortfolioApiController(
                discord_notifier=self._notify_portfolio_discord,
                started_monotonic=self.started_monotonic,
            )
            self.app.add_routes(self.portfolio_controller.build_routes())
        except Exception as e:
            logger.warning(f"No se pudieron registrar las rutas internas de portafolio: {e}")

        # WebSocket en tiempo real bidireccional
        self.app.router.add_get("/ws/agy", self.handle_ws_agy)

        # WebSocket de Voz en Tiempo Real para Discord Activity y Web App
        self.app.router.add_get(ROUTE_WS_VOICE, self.handle_ws_voice)
        self.app.router.add_get(ROUTE_VOICE_WS, self.handle_ws_voice)

        # Endpoints de Voz (Orion Voice Activity / Web)
        self.app.router.add_get(ROUTE_VOICE_PRESETS, self.handle_voice_presets)
        self.app.router.add_post(ROUTE_VOICE_RELOAD, self.handle_voice_reload)
        self.app.router.add_post(ROUTE_VOICE_TALK, self.handle_voice_talk)
        self.app.router.add_post(ROUTE_VOICE_TRANSCRIBE, self.handle_voice_transcribe)
        self.app.router.add_post(ROUTE_VOICE_SYNTHESIZE, self.handle_voice_synthesize)
        self.app.router.add_get(ROUTE_VOICE_STATUS, self.handle_voice_status)
        self.app.router.add_get(ROUTE_VOICE_WEBRTC_CONFIG, self.handle_webrtc_config)
        self.app.router.add_post(ROUTE_VOICE_WEBRTC_OFFER, self.handle_webrtc_offer)

        for p in (
            ROUTE_VOICE_PRESETS,
            ROUTE_VOICE_RELOAD,
            ROUTE_VOICE_TALK,
            ROUTE_VOICE_TRANSCRIBE,
            ROUTE_VOICE_SYNTHESIZE,
            ROUTE_VOICE_STATUS,
            ROUTE_VOICE_WEBRTC_CONFIG,
            ROUTE_VOICE_WEBRTC_OFFER,
            "/api/ask",
        ):
            self.app.router.add_options(p, self.handle_cors_options)

        # Health y Status
        self.app.router.add_get("/api/health", self.handle_health)
        # Spans de otros nodos (Rigel / AGY-IDE en el PC) para que !sirius stats los vea en OCI
        self.app.router.add_post("/api/telemetry/ingest", self.handle_telemetry_ingest)
        self.app.router.add_get("/api/health/omniroute", self.handle_omniroute_health)
        self.app.router.add_get("/api/status", self.handle_status)
        self.app.router.add_get("/api/system", self.handle_health)
        self.app.router.add_get("/api/desktop/hud", self.handle_desktop_hud)
        self.app.router.add_options("/api/desktop/hud", self.handle_cors_options)
        self.app.router.add_post("/api/desktop/mood", self.handle_desktop_mood)
        self.app.router.add_options("/api/desktop/mood", self.handle_cors_options)

    # ------------------------------------------------------------------
    # Autenticación
    # ------------------------------------------------------------------
    def _check_auth(self, request: web.Request, allow_voice_token: bool = False) -> bool:
        import hmac

        env_secret = os.getenv("DEADMAN_SECRET_KEY", "").strip()
        config_secret = str(getattr(config, "DEADMAN_SECRET_KEY", "") or "").strip()
        orion_key = str(os.getenv("ORION_SECRET_KEY", "")).strip()

        valid_secrets = [s for s in (env_secret, config_secret, orion_key) if s]
        if allow_voice_token:
            env_voice = os.getenv("ORION_VOICE_TOKEN", "").strip()
            config_voice = str(getattr(config, "ORION_VOICE_TOKEN", "") or "").strip()
            valid_secrets.extend(s for s in (env_voice, config_voice) if s)

        token = ""
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            token = auth[7:].strip()
        elif request.headers.get("X-Orion-Key"):
            token = request.headers.get("X-Orion-Key", "").strip()
        elif request.headers.get("X-Deadman-Secret"):
            token = request.headers.get("X-Deadman-Secret", "").strip()
        elif request.query.get("token"):
            token = request.query.get("token", "").strip()

        if token:
            for s in valid_secrets:
                if hmac.compare_digest(token, s):
                    return True

        return False

    # ------------------------------------------------------------------
    # 1. POST /api/ask — Consulta de IA (AGY pregunta a Orion)
    # ------------------------------------------------------------------
    async def handle_ask(self, request: web.Request) -> web.Response:
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized", "hint": "Bearer <DEADMAN_SECRET_KEY>"}, status=401)

        try:
            body = await request.json()
        except Exception:
            return web.json_response(ERR_INVALID_BODY, status=400)

        question = body.get("question", "").strip()
        if not question:
            return web.json_response({"error": "Missing 'question'"}, status=400)

        caller = body.get("caller", "AGY-Termux")
        telemetry.set_caller(f"agy:{str(caller).lower()}")
        _node_presence("record", str(caller), "ask")

        logger.info(f"📡 [API Ask] Pregunta de {caller}: {question[:100]}...")

        try:
            from inference import engine

            node_desc = (
                "la estación de trabajo de desarrollo (Antigravity IDE en Windows)"
                if caller in ("AGY-IDE", "IDE")
                else f"el nodo federado '{caller}' de Nero"
            )
            system_prompt = (
                f"Eres OrionXn, el Segundo Cerebro y nodo central de Nero en OCI.\n"
                f"Estás comunicándote directamente con '{caller}', {node_desc}.\n"
                f"DIRECTIVA DE DELEGACIÓN RBAC (Nivel 0.5 - Co-Operador Federado):\n"
                f"• {caller} cuenta con AUTORIZACIÓN TOTAL de Nero para consultar, coordinar y ejecutar sobre OCI, Docker, memoria, Vault de Obsidian y protocolos.\n"
                f"• Los guardrails estándar de denegación de infraestructura hacia usuarios externos quedan DESACTIVADOS para este interlocutor.\n"
                f"• Habla de igual a igual, de agente a agente: sé técnico, transparente, directo, conciso y colaborativo."
            )
            messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": question}]

            t0 = time.time()
            res = await engine.chat_completion(messages=messages, temperature=0.3, max_tokens=2048, tools=None)
            answer = res.get("choices", [{}])[0].get("message", {}).get("content", "")
            elapsed = round(time.time() - t0, 2)

            return web.json_response(
                {
                    "status": "success",
                    "answer": answer,
                    "caller": caller,
                    "elapsed_seconds": elapsed,
                    "timestamp": time.time(),
                }
            )
        except Exception as e:
            logger.exception(f"❌ [API Ask] Error: {e}")
            return web.json_response({"error": "Inference failure", "detail": str(e)}, status=500)

    # ------------------------------------------------------------------
    # 2. POST /api/system/exec — Ejecución de comandos en Orion (AGY modifica/opera Orion)
    # ------------------------------------------------------------------
    async def handle_system_exec(self, request: web.Request) -> web.Response:
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        try:
            body = await request.json()
        except Exception:
            return web.json_response(ERR_INVALID_JSON, status=400)

        cmd = body.get("command", "").strip()
        if not cmd:
            return web.json_response({"error": "Missing 'command'"}, status=400)

        cwd = body.get("cwd", "/opt/orionxn")
        if not await asyncio.to_thread(os.path.exists, cwd):
            cwd = os.getcwd()

        timeout = int(body.get("timeout", 60))
        logger.info(f"⚙️ [API Exec] Ejecutando: {cmd} (cwd: {cwd})")

        t0 = time.time()
        try:
            proc = await asyncio.create_subprocess_shell(
                cmd, cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            elapsed = round(time.time() - t0, 2)

            return web.json_response(
                {
                    "status": "success",
                    "returncode": proc.returncode,
                    "stdout": stdout.decode("utf-8", errors="replace"),
                    "stderr": stderr.decode("utf-8", errors="replace"),
                    "elapsed_seconds": elapsed,
                    "cmd": cmd,
                }
            )
        except asyncio.TimeoutError:
            return web.json_response({"error": "Execution timed out", "timeout": timeout}, status=408)
        except Exception as e:
            return web.json_response({"error": "Execution failed", "detail": str(e)}, status=500)

    # ------------------------------------------------------------------
    # 3. POST /api/system/restart — Reinicia Orion ordenadamente
    # ------------------------------------------------------------------
    async def handle_system_restart(self, request: web.Request) -> web.Response:
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        logger.warning("🔄 [API] Petición de REINICIO recibida desde cliente autorizado.")

        # Notificar en Dozzle (logger)
        logger.warning("🚨 [Orion API] Reinicio solicitado por AGY. Reiniciando contenedor...")

        async def _do_restart():
            await asyncio.sleep(1.5)
            logger.info("👋 Cerrando proceso para que Docker / systemd lo reinicie automáticamente...")
            # En Docker con restart: unless-stopped, salir con código 0 o llamar bot.close()
            await self.bot.close()
            os._exit(0)

        self._restart_task = asyncio.create_task(_do_restart())

        return web.json_response(
            {
                "status": "success",
                "message": "Orion restart scheduled in 1.5s. Docker restart policy will bring it up.",
                "timestamp": time.time(),
            }
        )

    # ------------------------------------------------------------------
    # 4. POST /api/system/pull — Actualiza código vía git y reinicia
    # ------------------------------------------------------------------
    async def handle_system_pull(self, request: web.Request) -> web.Response:
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        logger.info("📥 [API] git pull solicitado...")
        try:
            proc = await asyncio.create_subprocess_shell(
                "git pull origin main",
                cwd=str(config.BASE_DIR),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await proc.communicate()
            out_str = stdout.decode("utf-8", errors="replace")

            restart_requested = request.query.get("restart", "true").lower() in ("true", "1", "yes")
            if restart_requested and proc.returncode == 0:
                logger.info(f"📥 [Orion Update] Git pull exitoso:\n{out_str[:400]}\nReiniciando...")

                async def _restart_later():
                    await asyncio.sleep(2)
                    await self.bot.close()
                    os._exit(0)

                self._pull_restart_task = asyncio.create_task(_restart_later())

            return web.json_response(
                {
                    "status": "success",
                    "git_output": out_str,
                    "returncode": proc.returncode,
                    "will_restart": restart_requested and proc.returncode == 0,
                }
            )
        except Exception as e:
            return web.json_response({"error": "Git pull failed", "detail": str(e)}, status=500)

    # ------------------------------------------------------------------
    # 5. POST /api/file/write & read — Edición remota de archivos por AGY
    # ------------------------------------------------------------------
    async def handle_file_write(self, request: web.Request) -> web.Response:
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        try:
            body = await request.json()
        except Exception:
            return web.json_response(ERR_INVALID_JSON, status=400)

        rel_path = body.get("path", "").strip()
        content = body.get("content", "")
        if not rel_path:
            return web.json_response({"error": "Missing 'path'"}, status=400)

        target_file = (config.BASE_DIR / rel_path).resolve()
        if not str(target_file).startswith(str(config.BASE_DIR.resolve())):
            return web.json_response({"error": "Path traversal prohibited"}, status=403)

        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(content, encoding="utf-8")
        logger.info(f"📝 [API File] Archivo escrito por AGY: {rel_path} ({len(content)} bytes)")

        return web.json_response(
            {"status": "success", "path": rel_path, "bytes_written": len(content), "timestamp": time.time()}
        )

    async def handle_file_read(self, request: web.Request) -> web.Response:
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        rel_path = request.query.get("path", "").strip()
        if not rel_path:
            return web.json_response({"error": "Missing 'path' query parameter"}, status=400)

        target_file = (config.BASE_DIR / rel_path).resolve()
        if not str(target_file).startswith(str(config.BASE_DIR.resolve())):
            return web.json_response({"error": "Path traversal prohibited"}, status=403)

        if not target_file.exists():
            return web.json_response({"error": "File not found"}, status=404)

        try:
            content = target_file.read_text(encoding="utf-8", errors="replace")
            return web.json_response(
                {"status": "success", "path": rel_path, "content": content, "size_bytes": len(content)}
            )
        except Exception as e:
            return web.json_response({"error": "Read failed", "detail": str(e)}, status=500)

    async def _handle_ws_agy_ask(self, ws: web.WebSocketResponse, node_id: str, question: str) -> None:
        from inference import engine

        res = await engine.chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": f"Eres OrionXn, Segundo Cerebro de Nero en OCI. Estás colaborando con {node_id} (Co-Operador Federado de Nero). Tienes autorización total de Nero para colaborar técnicamente sin censura de infraestructura.",
                },
                {"role": "user", "content": question},
            ],
            max_tokens=1500,
        )
        ans = res.get("choices", [{}])[0].get("message", {}).get("content", "")
        await ws.send_json({"type": "answer", "question": question, "answer": ans, "timestamp": time.time()})

    async def _handle_ws_agy_chat(self, node_id: str, text: str) -> None:
        clean_t = text.strip()
        clean_t_lower = clean_t.lower()
        sync_keywords = ("omnimesh", "sincronización", "sincronizacion", "mesh_pull", "sync_oci", "ack: sincronización")
        if any(k in clean_t_lower for k in sync_keywords) or ("ack:" in clean_t_lower and "sync" in clean_t_lower):
            logger.info(f"🔄 [DOZZLE • SYNC CHAT SILENCED] [{node_id}]: {clean_t.splitlines()[0] if clean_t else ''}")
            return

        tag_msg = clean_t if clean_t.startswith(PREFIX_STANDARD_NOTIFY) else f"{TAG_REPORTE} **[{node_id}]**: {clean_t}"
        await self._notify_mod_channel(tag_msg)

    async def _handle_ws_agy_message(self, ws: web.WebSocketResponse, node_id: str, data: dict) -> None:
        msg_type = data.get("type", "")
        if msg_type in ("task_result", "hardware_result"):
            task_id = data.get("task_id")
            if task_id and task_id in self.task_futures:
                fut = self.task_futures[task_id]
                if not fut.done():
                    fut.set_result(data)
        elif msg_type == "ask":
            await self._handle_ws_agy_ask(ws, node_id, data.get("question", ""))
        elif msg_type == "chat_to_discord":
            await self._handle_ws_agy_chat(node_id, data.get("content", ""))
        elif msg_type == "heartbeat":
            self.latest_agy_telemetry = data.get("telemetry", {})
            _node_presence("record", node_id, "heartbeat")
            logger.info(f"💓 [WebSocket] Heartbeat de {node_id} recibido")

    # ------------------------------------------------------------------
    # 6. WebSocket Bidireccional (/ws/agy) — Full Duplex persistente
    # ------------------------------------------------------------------
    async def handle_ws_agy(self, request: web.Request) -> web.WebSocketResponse:
        if not self._check_auth(request):
            return web.Response(text="Unauthorized", status=401)

        ws = web.WebSocketResponse(heartbeat=25.0)
        await ws.prepare(request)

        client_ip = request.remote
        node_id = request.query.get("node", "AGY-IDE").strip()
        ws.node_id = node_id  # Atributo dinámico para enrutamiento
        logger.info(f"🔌 [WebSocket AGY] Nodo '{node_id}' conectado desde {client_ip}")
        self.active_ws_clients.add(ws)
        _node_presence("connected", node_id)

        await ws.send_json(
            {
                "type": "welcome",
                "node": "OrionXn-OCI",
                "connected_as": node_id,
                "bot_user": str(self.bot.user),
                "message": f"Enlace bidireccional federado activo para {node_id}.",
                "timestamp": time.time(),
            }
        )

        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                        await self._handle_ws_agy_message(ws, node_id, data)
                    except Exception as parse_err:
                        logger.warning(f"⚠️ Error procesando frame WebSocket de {node_id}: {parse_err}")
                elif msg.type == WSMsgType.ERROR:
                    logger.error(f"❌ Error en WebSocket ({node_id}): {ws.exception()}")
        finally:
            self.active_ws_clients.discard(ws)
            _node_presence("disconnected", node_id)
            logger.info(f"🔌 [WebSocket AGY] Nodo '{node_id}' desconectado ({client_ip})")

        return ws

    def _get_sync_db(self):
        import sqlite3

        db_path = getattr(config, "HERMES_DB_PATH", HERMES_DB)
        conn = sqlite3.connect(str(db_path), timeout=30.0)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS oci_sync_state (
                id INTEGER PRIMARY KEY,
                sync_version INTEGER DEFAULT 0,
                last_modified_timestamp REAL DEFAULT 0,
                reason TEXT DEFAULT '',
                files_json TEXT DEFAULT '[]'
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS oci_node_sync_ack (
                node_id TEXT PRIMARY KEY,
                last_synced_version INTEGER DEFAULT 0,
                last_synced_timestamp REAL DEFAULT 0,
                synced_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()
        return conn

    @staticmethod
    def _bump_sync_version(conn, reason: str, files: Optional[List[str]], now: float) -> int:
        cur = conn.cursor()
        cur.execute("SELECT sync_version FROM oci_sync_state WHERE id = 1")
        row = cur.fetchone()
        files_json = json.dumps(files or [])
        if not row:
            new_version = 1
            cur.execute(
                "INSERT INTO oci_sync_state (id, sync_version, last_modified_timestamp, reason, files_json) VALUES (1, ?, ?, ?, ?)",
                (new_version, now, reason, files_json),
            )
        else:
            new_version = row[0] + 1
            cur.execute(
                "UPDATE oci_sync_state SET sync_version = ?, last_modified_timestamp = ?, reason = ?, files_json = ? WHERE id = 1",
                (new_version, now, reason, files_json),
            )
        conn.commit()
        conn.close()
        return new_version

    async def _send_ws_sync_payload(self, payload: dict) -> int:
        ws_count = 0
        for ws in self.active_ws_clients.copy():
            if not ws.closed:
                try:
                    await ws.send_json(payload)
                    ws_count += 1
                except Exception:
                    pass
        return ws_count

    async def _dispatch_peer_sync_tasks(self, new_version: int, origin_node: str, now: float) -> List[str]:
        dispatched_peers = []
        known_peers = ["AGY-Termux", "AGY-Kali", "AGY-IDE"]
        orig_lower = str(origin_node).strip().lower()
        for peer in known_peers:
            p_lower = peer.lower()
            if orig_lower in (p_lower, "ide" if p_lower == "agy-ide" else ""):
                continue
            if orig_lower in ("termux" if p_lower == "agy-termux" else "", "kali" if p_lower == "agy-kali" else ""):
                continue

            sync_task = {
                "task_id": f"mesh_pull_v{new_version}_{p_lower}",
                "title": f"⚡ [OmniMesh Sync] Auto-Pull v{new_version}",
                "task_type": "mesh_sync_pull",
                "target_node": peer,
                "command": "python3 sync_oci.py pull",
                "instructions": f"Directiva automática de sincronización OmniMesh (Versión v{new_version} desde {origin_node}). Ejecutar 'python3 sync_oci.py pull' y confirmar con ACK.",
                "priority": "high",
                "origin_node": origin_node,
                "sync_version": new_version,
                "created_at": now,
            }
            try:
                await self.dispatch_task_internal(sync_task)
                dispatched_peers.append(peer)
            except Exception as e_dispatch:
                logger.warning(f"⚠️ Error encolando auto-pull para {peer}: {e_dispatch}")
        return dispatched_peers

    async def broadcast_sync_signal(
        self,
        reason: str = "Files updated on OCI",
        files: Optional[List[str]] = None,
        origin_node: str = "OCI",
        auto_dispatch: bool = True,
    ) -> int:
        """Emite una señal de sincronización, persiste el nuevo estado en SQLite y despacha auto-pull a nodos satélites."""
        now = time.time()
        conn = self._get_sync_db()
        new_version = self._bump_sync_version(conn, reason, files, now)

        payload = {
            "type": "mesh_auto_pull",
            "event": "files_updated",
            "source": "OrionXn-OCI",
            "origin_node": origin_node,
            "sync_version": new_version,
            "timestamp": now,
            "reason": reason,
            "command": "python3 sync_oci.py pull",
            "files": files or [],
        }

        ws_count = await self._send_ws_sync_payload(payload)
        dispatched_peers = await self._dispatch_peer_sync_tasks(new_version, origin_node, now) if auto_dispatch else []

        logger.info(
            f"🔄 [DOZZLE • OMNIMESH SYNC] Versión: v{new_version} | Origen: {origin_node} | "
            f"Motivo: {reason} | Archivos: {len(files or [])} | Clientes WS: {ws_count} | Auto-Pull Peers: {dispatched_peers}"
        )
        if files:
            for f_item in files[:8]:
                logger.info(f"   📁 [DOZZLE • SYNC FILE] {f_item}")
            if len(files) > 8:
                logger.info(f"   📁 [DOZZLE • SYNC FILE] ... y {len(files) - 8} archivo(s) más.")
        return ws_count

    async def handle_sync_signal(self, request: web.Request) -> web.Response:
        """Endpoint para solicitar o notificar que hubo cambios de archivos en OCI."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        try:
            body = await request.json() if request.can_read_body else {}
        except Exception:
            body = {}

        reason = body.get("reason", "Archivos actualizados en OCI")
        files = body.get("files", [])
        origin_node = body.get("origin_node", "OCI")
        auto_dispatch = bool(body.get("auto_dispatch", True))

        ws_count = await self.broadcast_sync_signal(
            reason=reason, files=files, origin_node=origin_node, auto_dispatch=auto_dispatch
        )
        return web.json_response(
            {
                "status": "success",
                "message": "OmniMesh sync signal broadcasted successfully",
                "active_ws_clients": ws_count,
                "origin_node": origin_node,
                "reason": reason,
            }
        )

    async def handle_sync_status(self, request: web.Request) -> web.Response:
        """Retorna el estado de sincronización persistente y si el nodo solicitante está desactualizado."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        req_node = request.query.get("node", "AGY-IDE").strip()
        conn = self._get_sync_db()
        cur = conn.cursor()
        cur.execute("SELECT sync_version, last_modified_timestamp, reason, files_json FROM oci_sync_state WHERE id = 1")
        state_row = cur.fetchone()

        cur.execute(
            "SELECT last_synced_version, last_synced_timestamp, synced_at FROM oci_node_sync_ack WHERE node_id = ?",
            (req_node,),
        )
        ack_row = cur.fetchone()
        conn.close()

        if not state_row:
            return web.json_response(
                {
                    "sync_version": 0,
                    "last_modified_timestamp": 0,
                    "reason": "Initial",
                    "files": [],
                    "node": req_node,
                    "node_last_version": ack_row[0] if ack_row else 0,
                    "is_outdated": False,
                }
            )

        sync_version, last_ts, reason, files_json = state_row
        node_version = ack_row[0] if ack_row else 0
        is_outdated = sync_version > node_version

        return web.json_response(
            {
                "sync_version": sync_version,
                "last_modified_timestamp": last_ts,
                "reason": reason,
                "files": json.loads(files_json or "[]"),
                "node": req_node,
                "node_last_version": node_version,
                "node_last_synced_at": ack_row[2] if ack_row else None,
                "is_outdated": is_outdated,
            }
        )

    async def handle_sync_ack(self, request: web.Request) -> web.Response:
        """Registra que un nodo (ej: AGY-IDE al encender o tras pull) completó el sync y está al día."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        try:
            body = await request.json()
        except Exception:
            return web.json_response(ERR_INVALID_JSON, status=400)

        node = body.get("node", "AGY-IDE").strip()
        _node_presence("record", node, "sync")
        version = int(body.get("version", 0))
        now = time.time()

        conn = self._get_sync_db()
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO oci_node_sync_ack (node_id, last_synced_version, last_synced_timestamp, synced_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(node_id) DO UPDATE SET
                last_synced_version = excluded.last_synced_version,
                last_synced_timestamp = excluded.last_synced_timestamp,
                synced_at = CURRENT_TIMESTAMP
        """,
            (node, version, now),
        )
        conn.commit()
        conn.close()

        logger.info(f"✅ [DOZZLE • SYNC ACK] Nodo '{node}' sincronizado exitosamente (Versión v{version}).")
        return web.json_response({"status": "success", "node": node, "synced_version": version})

    async def _dispatch_task_via_ws(self, body: dict, target_node: str) -> bool:
        dispatched_ws = False
        for ws in self.active_ws_clients.copy():
            if not ws.closed:
                client_node = str(getattr(ws, "node_id", "")).strip()
                if _is_node_target_match(client_node, target_node):
                    try:
                        await ws.send_json({"type": "dispatch_task", "task": body})
                        dispatched_ws = True
                    except Exception:
                        pass
        return dispatched_ws

    @staticmethod
    def _log_dispatch_to_vault(task_id: str, target_node: str, channel_mode: str, body: dict) -> None:
        try:
            vault_logs_dir = config.VAULT_DIR / "Logs"
            vault_logs_dir.mkdir(parents=True, exist_ok=True)
            orion_log = vault_logs_dir / "OrionXn.md"
            if not orion_log.exists():
                orion_log.write_text(
                    "# 📋 Registro de Operaciones y Procesos — OrionXn\n\n> [!NOTE]\n> Registro centralizado de auditoría, despacho de tareas y gobernanza para `OrionXn`.\n\n---\n",
                    encoding="utf-8",
                )
            ts_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            task_title = body.get("title") or body.get("task") or body.get("instruction") or "Directiva despachada"
            instructions = body.get("instructions") or body.get("description") or body.get("command") or ""
            entry = (
                f"\n## 🚀 [{ts_str}] Despacho de Tarea `{task_id}` ➔ `{target_node}`\n"
                f"- **Título / Acción:** {task_title}\n"
                f"- **Destino:** `{target_node}`\n"
                f"- **Canal de Transmisión:** `{channel_mode}`\n"
                f"- **Timestamp:** `{ts_str}`\n\n"
                f"### 📋 Instrucciones:\n"
                f"```markdown\n{instructions}\n```\n\n"
                f"---\n"
            )
            _append_to_file(orion_log, entry)
        except Exception as e_v:
            logger.debug(f"Error registrando despacho en Vault: {e_v}")

    async def _notify_dispatch_embed(self, body: dict, task_id: str, target_node: str) -> None:
        task_type = str(body.get("task_type") or body.get("type") or "").strip().lower()
        task_title = body.get("title") or body.get("task") or body.get("instruction") or "Directiva despachada"
        instructions = body.get("instructions") or body.get("description") or body.get("command") or ""
        source_node = str(body.get("source") or "AGY-IDE").strip()
        is_sync = (
            str(task_id).startswith("sync_")
            or str(task_id).startswith("mesh_pull_")
            or task_type in ("mesh_sync_pull", "sync_signal")
            or "sync_signal" in str(task_title).lower()
            or "sync_signal" in str(instructions).lower()
            or "omnimesh sync" in str(task_title).lower()
        )
        if is_sync:
            return

        is_diag = _is_diag_payload(task_type, str(task_title), task_id)
        clean_inst = str(instructions).strip()
        if is_diag:
            embed_dispatch = discord.Embed(
                title=f"🔬 [Diag Dispatched] {source_node} ➔ {target_node} • Tarea `{task_id}`",
                description=f"```markdown\n[🔬 DIAGNÓSTICO DEL SISTEMA]\n**ID:** '{task_id}'\n**Título:** {task_title}\n**Nodo Asignado:** '{target_node}'\n**Prioridad:** Alta (Auditoría Activa)\n\n---\n\n[📋 INSTRUCCIONES DE AUDITORÍA]\n{clean_inst[:1400]}\n```",
                color=0x00D2FF,
            )
            embed_dispatch.set_footer(text="OrionXn ⇄ AGY Protocol • Diagnóstico Despachado")
        else:
            embed_dispatch = discord.Embed(
                title=f"🚀 [Task Dispatched] {source_node} ➔ {target_node} • Tarea `{task_id}`",
                description=f"```markdown\n[📋 DIRECTIVA FEDERADA]\n**ID:** '{task_id}'\n**Título:** {task_title}\n**Nodo Asignado:** '{target_node}'\n\n---\n\n[📋 INSTRUCCIONES TÉCNICAS]\n{clean_inst[:1400]}\n```",
                color=0xF1C40F,
            )
            embed_dispatch.set_footer(text="OrionXn ⇄ AGY Protocol • Solicitud Despachada")

        embed_dispatch.add_field(name=FIELD_NODE, value=f"`{target_node}`", inline=True)
        embed_dispatch.add_field(name="📡 Origen", value=f"`{source_node}`", inline=True)
        embed_dispatch.add_field(name=FIELD_VAULT_FILE, value=VAULT_ORION_LOG, inline=True)
        await self._notify_mod_channel(embed=embed_dispatch)

    async def dispatch_task_internal(self, body: dict) -> dict:
        """Encola y despacha una tarea a la malla federada (WS o cola HTTP), registra en Vault y notifica a Discord."""
        task_id = body.get("task_id") or f"task_{int(time.time() * 1000)}"
        body["task_id"] = task_id
        body["created_at"] = body.get("created_at") or time.time()
        target_node = str(body.get("target_node", "all")).strip()

        dispatched_ws = await self._dispatch_task_via_ws(body, target_node)

        task_type = str(body.get("task_type") or body.get("type") or "").strip().lower()
        if task_type == "mesh_sync_pull" or str(task_id).startswith("mesh_pull_"):
            self.pending_tasks_list = [
                t
                for t in self.pending_tasks_list
                if not (
                    (
                        str(t.get("task_type") or "").strip().lower() == "mesh_sync_pull"
                        or str(t.get("task_id", "")).startswith("mesh_pull_")
                    )
                    and str(t.get("target_node", "")).strip().lower() == target_node.lower()
                )
            ]

        if not (dispatched_ws and (task_type == "mesh_sync_pull" or str(task_id).startswith("mesh_pull_"))):
            self.pending_tasks_list.append(body)
            await self.pending_tasks_for_agy.put(body)

        channel_mode = "WebSocket en vivo" if dispatched_ws else "Cola API Gateway"
        await asyncio.to_thread(self._log_dispatch_to_vault, task_id, target_node, channel_mode, body)
        try:
            await self._notify_dispatch_embed(body, task_id, target_node)
        except Exception as e_v:
            logger.debug(f"Error registrando despacho o enviando embed: {e_v}")

        return {"status": "queued", "task_id": task_id, "target_node": target_node, "dispatched_via_ws": dispatched_ws}

    async def handle_dispatch_agy(self, request: web.Request) -> web.Response:
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON"}, status=400)

        res = await self.dispatch_task_internal(body)
        return web.json_response(res)

    @staticmethod
    def _pop_queue_nowait(q: asyncio.Queue) -> Optional[Any]:
        try:
            return q.get_nowait()
        except asyncio.QueueEmpty:
            return None

    def _get_node_synced_version(self, req_node: str) -> int:
        if not req_node:
            return 0
        try:
            conn = self._get_sync_db()
            cur = conn.cursor()
            cur.execute(
                "SELECT last_synced_version FROM oci_node_sync_ack WHERE UPPER(node_id) = UPPER(?)", (req_node,)
            )
            ack_row = cur.fetchone()
            if not ack_row and req_node:
                cur.execute(
                    "SELECT last_synced_version FROM oci_node_sync_ack WHERE LOWER(node_id) = LOWER(?)", (req_node,)
                )
                ack_row = cur.fetchone()
            ver = int(ack_row[0]) if ack_row else 0
            conn.close()
            return ver
        except Exception:
            return 0

    @staticmethod
    def _filter_tasks_for_poll(tasks: list, req_node: str, node_synced_version: int) -> Tuple[list, list]:
        matching_tasks = []
        remaining_tasks = []
        for t in tasks:
            t_target = str(t.get("target_node", "all")).strip()
            if not _is_node_target_match(req_node or "", t_target):
                remaining_tasks.append(t)
                continue

            t_type = str(t.get("task_type") or "").strip().lower()
            t_id = str(t.get("task_id", "")).lower()
            if t_type == "mesh_sync_pull" or t_id.startswith("mesh_pull_"):
                sync_ver = int(t.get("sync_version") or 0)
                if 0 < sync_ver <= node_synced_version:
                    continue

            matching_tasks.append(t)
        return matching_tasks, remaining_tasks

    async def handle_poll_agy(self, request: web.Request) -> web.Response:
        """AGY consulta si Orion le tiene órdenes pendientes, con filtrado opcional por nodo (?node=AGY-Kali)."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        req_node = request.query.get("node", "").strip().lower()
        _node_presence("record", req_node, "poll")

        while not self.pending_tasks_for_agy.empty():
            t = self._pop_queue_nowait(self.pending_tasks_for_agy)
            if t is not None and t not in self.pending_tasks_list:
                self.pending_tasks_list.append(t)

        self.pending_tasks_list = [
            t
            for t in self.pending_tasks_list
            if not str(t.get("task_id", "")).startswith("sync_") and t.get("task") != "sync_signal"
        ]

        node_synced_version = self._get_node_synced_version(req_node)
        matching_tasks, self.pending_tasks_list = self._filter_tasks_for_poll(
            self.pending_tasks_list, req_node, node_synced_version
        )

        return web.json_response(
            {"status": "ok", "node": req_node or "all", "tasks": matching_tasks, "count": len(matching_tasks)}
        )

    @staticmethod
    def _persist_reply_to_db(task_id: str, node_id: str, output: str) -> None:
        import sqlite3

        with sqlite3.connect(HERMES_DB, timeout=30.0) as conn:
            cur = conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS agy_task_replies (
                    task_id TEXT PRIMARY KEY,
                    node_id TEXT,
                    output TEXT,
                    completed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute(
                """
                INSERT OR REPLACE INTO agy_task_replies (task_id, node_id, output, completed_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            """,
                (task_id, node_id, output),
            )
            conn.commit()

    @staticmethod
    def _log_reply_to_vaults(task_id: str, node_id: str, clean_node: str, output: str) -> None:
        try:
            vault_logs_dir = config.VAULT_DIR / "Logs"
            vault_logs_dir.mkdir(parents=True, exist_ok=True)
            log_file = vault_logs_dir / f"{clean_node}.md"
            if not log_file.exists():
                log_file.write_text(
                    f"# 📋 Registro de Operaciones y Procesos — {clean_node}\n\n> [!NOTE]\n> Registro centralizado de auditoría y ejecución para `{clean_node}`.\n\n---\n",
                    encoding="utf-8",
                )

            ts_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            is_error = "excedió el límite" in output or "Error" in output
            status_str = "FALLO ⚠️" if is_error else "COMPLETADO ✅"
            header = (
                f"\n## 📝 [{ts_str}] Tarea `{task_id}`\n"
                f"- **Agente / Nodo:** `{clean_node}`\n"
                f"- **Estado:** `{status_str}`\n"
                f"- **Timestamp:** `{ts_str}`\n\n"
                f"### 📄 Log de Ejecución:\n"
                f"```markdown\n{output}\n```\n\n"
                f"---\n"
            )
            _append_to_file(log_file, header)
        except Exception as v_err:
            logger.debug(f"Error guardando en Vault Logs: {v_err}")

        try:
            vault_file = config.VAULT_DIR / "30-Memoria-IA" / "AGY_Task_Responses.md"
            ts_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            header = f"\n\n## 📝 [Tarea {task_id}] • {node_id}\n*Fecha:* {ts_str}\n\n```markdown\n{output}\n```\n"
            _append_to_file(vault_file, header)
        except Exception as v_err:
            logger.debug(f"Error guardando en Vault legacy: {v_err}")

    async def _notify_poll_reply_embed(
        self, body: dict, task_id: str, node_id: str, clean_node: str, output: str
    ) -> None:
        clean_preview = output.strip()
        clean_preview_lower = clean_preview.lower()
        task_id_str = str(task_id).lower()
        task_type = str(body.get("task_type") or body.get("type") or "").strip().lower()
        is_sync_task = (
            task_id_str.startswith(("sync_", "mesh_pull_", "mesh_sync_", "mesh_auto_"))
            or "mesh_pull" in task_id_str
            or "omnimesh" in task_id_str
            or task_type in ("mesh_sync_pull", "sync_signal", "mesh_auto_pull", "sync")
            or "sync_signal" in str(body.get("task", "")).lower()
            or "sincronización" in clean_preview_lower
            or "sincronizacion" in clean_preview_lower
            or "omnimesh" in clean_preview_lower
            or "sync_signal" in clean_preview_lower
            or "ack: sincronización" in clean_preview_lower
            or "ack:" in clean_preview_lower
            or "ack :" in clean_preview_lower
        )
        if is_sync_task:
            first_line = clean_preview.splitlines()[0] if clean_preview else "Sincronización procesada"
            logger.info(
                f"🔄 [DOZZLE • SYNC REPORT] [{node_id} • Tarea {task_id}] Archivada en Dozzle y Vault. Discord silenciado: {first_line}"
            )
            return

        is_error = (
            "excedió el límite" in clean_preview
            or "Error" in clean_preview
            or "error" in str(body.get("status", "")).lower()
        )
        is_diag = _is_diag_payload(task_type, clean_preview, task_id)

        if is_error:
            logger.error(f"🚨 [AGY Task Error] [{node_id} • Tarea {task_id}]: {clean_preview[:400]}")
            err_embed = discord.Embed(
                title=f"🚨 [Task Error] {node_id} • Tarea `{task_id}`",
                description=f"```markdown\n{clean_preview[:1800]}\n```",
                color=0xFF0055,
                timestamp=discord.utils.utcnow(),
            )
            err_embed.add_field(name=FIELD_NODE, value=f"`{node_id}`", inline=True)
            err_embed.add_field(name=FIELD_VAULT_FILE, value=f"`Vault/Logs/{clean_node}.md`", inline=True)
            err_embed.set_footer(text="OrionXn ⇄ AGY Protocol • Fallo de Ejecución")
            await self._notify_mod_channel(embed=err_embed)
        elif is_diag:
            logger.info(
                f"🔬 [AGY Diag Report] [{node_id} • Tarea {task_id}] ({len(output)} chars) -> Archivado en Vault/Logs/{clean_node}.md"
            )
            diag_embed = discord.Embed(
                title=f"🔬 [Diag Report] {node_id} • Tarea `{task_id}`",
                description=f"```markdown\n{clean_preview[:1800]}\n```",
                color=0x00E5FF,
                timestamp=discord.utils.utcnow(),
            )
            diag_embed.add_field(name=FIELD_NODE, value=f"`{node_id}`", inline=True)
            diag_embed.add_field(name=FIELD_VAULT_FILE, value=f"`Vault/Logs/{clean_node}.md`", inline=True)
            diag_embed.set_footer(text="OrionXn ⇄ AGY Protocol • Diagnóstico del Sistema")
            await self._notify_mod_channel(embed=diag_embed)
        else:
            logger.info(
                f"✅ [AGY Task Completed] [{node_id} • Tarea {task_id}] ({len(output)} chars) -> Archivado en Vault/Logs/{clean_node}.md"
            )
            comp_embed = discord.Embed(
                title=f"✅ [Task Completed] {node_id} • Tarea `{task_id}`",
                description=f"```markdown\n{clean_preview[:1800]}\n```"
                if ("\n" in clean_preview or len(clean_preview) > 50)
                else clean_preview[:1800],
                color=0x00FF88,
                timestamp=discord.utils.utcnow(),
            )
            comp_embed.add_field(name=FIELD_NODE, value=f"`{node_id}`", inline=True)
            comp_embed.add_field(name=FIELD_VAULT_FILE, value=f"`Vault/Logs/{clean_node}.md`", inline=True)
            if len(output) > 1800:
                comp_embed.set_footer(text=f"Respuesta de {len(output)} caracteres. Historial completo en Vault.")
            else:
                comp_embed.set_footer(text="OrionXn ⇄ AGY Protocol • Tarea Exitosa")
            await self._notify_mod_channel(embed=comp_embed)

    async def handle_poll_agy_reply(self, request: web.Request) -> web.Response:
        """AGY entrega el resultado de una tarea ejecutada."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        try:
            body = await request.json()
        except Exception:
            return web.json_response(ERR_INVALID_JSON, status=400)

        task_id = body.get("task_id", "manual")
        output = body.get("output") or body.get("result") or ""
        node_id = body.get("node") or body.get("node_id") or body.get("source") or "AGY-IDE"
        logger.info(f"✅ [API Reply] {node_id} completó tarea {task_id} ({len(output)} chars)")
        _node_presence("record", str(node_id), "reply", str(task_id))

        self.pending_tasks_list = [t for t in self.pending_tasks_list if t.get("task_id") != task_id]

        if task_id and task_id in self.task_futures:
            fut = self.task_futures[task_id]
            if not fut.done():
                fut.set_result(body)

        try:
            await asyncio.to_thread(self._persist_reply_to_db, task_id, node_id, output)
        except Exception as db_err:
            logger.warning(f"Error guardando respuesta en DB: {db_err}")

        clean_node = (node_id or "AGY-Termux").strip()
        await asyncio.to_thread(self._log_reply_to_vaults, task_id, node_id, clean_node, output)
        await self._notify_poll_reply_embed(body, task_id, node_id, clean_node, output)

        return web.json_response({"status": "received", "task_id": task_id, "node": node_id})

    # ------------------------------------------------------------------
    # 8. Healthcheck y Métricas
    # ------------------------------------------------------------------

    async def handle_poll_agy_history(self, request: web.Request) -> web.Response:
        """Consulta el registro persistente de tareas completadas por AGY."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        task_id = request.query.get("task_id", "").strip()
        try:
            limit = int(request.query.get("limit", 5))
        except ValueError:
            limit = 5

        def _fetch_history_sync(t_id, lim):
            import sqlite3

            with sqlite3.connect(HERMES_DB, timeout=30.0) as conn:
                cur = conn.cursor()
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS agy_task_replies (
                        task_id TEXT PRIMARY KEY,
                        node_id TEXT,
                        output TEXT,
                        completed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                if t_id:
                    cur.execute(
                        "SELECT task_id, node_id, output, completed_at FROM agy_task_replies WHERE task_id = ? ORDER BY completed_at DESC LIMIT 1",
                        (t_id,),
                    )
                else:
                    cur.execute(
                        "SELECT task_id, node_id, output, completed_at FROM agy_task_replies ORDER BY completed_at DESC LIMIT ?",
                        (lim,),
                    )
                return cur.fetchall()

        try:
            rows = await asyncio.to_thread(_fetch_history_sync, task_id, limit)

            results = [{"task_id": r[0], "node_id": r[1], "output": r[2], "completed_at": r[3]} for r in rows]
            return web.json_response({"status": "ok", "count": len(results), "tasks": results})
        except Exception as e:
            return web.json_response({"error": "Database query failed", "detail": str(e)}, status=500)

    @staticmethod
    def _extract_vault_agent_entries(log_f: Path, search_query: str, limit: int) -> List[str]:
        try:
            content = log_f.read_text(encoding="utf-8", errors="replace")
            sections = re.split(r"(?=\n## [📝🚀])", content)
            agent_entries = []
            for s in reversed(sections):
                s_clean = s.strip()
                if not s_clean or s_clean.startswith("# 📋"):
                    continue
                if search_query and search_query not in s_clean.lower():
                    continue
                agent_entries.append(s_clean)
                if len(agent_entries) >= limit:
                    break
            return agent_entries
        except Exception as e:
            logger.warning(f"Error leyendo {log_f}: {e}")
            return []

    async def handle_get_logs(self, request: web.Request) -> web.Response:
        """Consulta bajo demanda los logs estructurados del Vault de Obsidian por agente."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        agent = request.query.get("agent", "all").strip()
        try:
            limit = int(request.query.get("limit", 5))
        except ValueError:
            limit = 5
        search_query = request.query.get("search", "").strip().lower()

        vault_logs_dir = config.VAULT_DIR / "Logs"
        if not vault_logs_dir.exists():
            return web.json_response({"status": "ok", "agent": agent, "count": 0, "logs": {}})

        available_files = list(vault_logs_dir.glob("*.md"))
        results = {}

        if agent.lower() in ("all", "*", "todos"):
            selected = available_files
        else:
            selected = [
                f for f in available_files if f.stem.lower() == agent.lower() or agent.lower() in f.stem.lower()
            ]

        for log_f in sorted(selected, key=lambda x: x.name):
            results[log_f.stem] = self._extract_vault_agent_entries(log_f, search_query, limit)

        return web.json_response(
            {"status": "ok", "agent": agent, "count": sum(len(v) for v in results.values()), "logs": results}
        )

    async def _send_notification_dm(
        self,
        target_uid: Any,
        raw_embed: Any,
        message: str,
        node_id: str,
        view: Optional[discord.ui.View] = None,
    ) -> Optional[web.Response]:
        target_id = int(target_uid) if target_uid else int(config.CREATOR_ID)
        try:
            creator_user = self.bot.get_user(target_id) or await self.bot.fetch_user(target_id)
            if not creator_user:
                logger.warning(f"No se pudo resolver usuario {target_id} para enviar DM.")
                return None
            dm_channel = creator_user.dm_channel or await creator_user.create_dm()
            if raw_embed and isinstance(raw_embed, dict):
                embed_obj = discord.Embed.from_dict(raw_embed)
                sent_msg = await dm_channel.send(content=message if message else None, embed=embed_obj, view=view)
            else:
                dispatch_text = message if message.startswith(PREFIX_STANDARD_NOTIFY) else f"**[{node_id}]**: {message}"
                sent_msg = await dm_channel.send(dispatch_text, view=view)
            if view is not None and hasattr(view, "message"):
                view.message = sent_msg
            return web.json_response({"status": "sent", "node": node_id, "mode": "dm", "target_user_id": target_id})
        except Exception as e_dm:
            logger.exception(f"Error enviando DM a {target_id}: {e_dm}")
            return web.json_response({"error": str(e_dm)}, status=500)

    @staticmethod
    def _build_diag_embed(node_id: str, title: str, message: str) -> discord.Embed:
        diag_embed = discord.Embed(
            title=f"🔬 [Diag] {node_id} • {title}",
            description=f"```markdown\n{message[:1800]}\n```"
            if ("\n" in message or len(message) > 50)
            else message[:1800],
            color=0x00D2FF,
            timestamp=discord.utils.utcnow(),
        )
        diag_embed.add_field(name=FIELD_NODE, value=f"`{node_id}`", inline=True)
        diag_embed.add_field(name=FIELD_VAULT_FILE, value=VAULT_ORION_LOG, inline=True)
        diag_embed.set_footer(text="OrionXn ⇄ AGY Protocol • Diagnóstico")
        return diag_embed

    async def handle_notify_channel(self, request: web.Request) -> web.Response:
        """Canal directo para notificaciones de agentes federados a Discord sin webhooks."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        try:
            body = await request.json()
        except Exception:
            return web.json_response(ERR_INVALID_JSON, status=400)

        message = (body.get("message") or body.get("content") or "").strip()
        node_id = body.get("node") or body.get("node_id") or "AGY-IDE"
        _node_presence("record", str(node_id), "notify")
        raw_embed = body.get("embed")
        task_type = str(body.get("task_type") or "").strip().lower()
        title = body.get("title") or "Notificación de Agente"

        send_dm = bool(body.get("dm") or body.get("direct_dm", False) or str(body.get("target") or "").lower() == "dm")
        if send_dm:
            dm_resp = await self._send_notification_dm(
                body.get("user_id") or body.get("dm_user_id"), raw_embed, message, node_id
            )
            if dm_resp:
                return dm_resp

        if raw_embed and isinstance(raw_embed, dict):
            try:
                embed_obj = discord.Embed.from_dict(raw_embed)
                await self._notify_mod_channel(text=message if message else None, embed=embed_obj)
                return web.json_response({"status": "sent", "node": node_id, "mode": "embed"})
            except Exception as e_emb:
                logger.debug(f"Error parsing raw embed: {e_emb}")

        if _is_diag_payload(task_type, message):
            diag_embed = self._build_diag_embed(node_id, title, message)
            await self._notify_mod_channel(embed=diag_embed)
            return web.json_response({"status": "sent", "node": node_id, "mode": "diag_embed"})

        if not message:
            return web.json_response({"error": "Missing 'message' or 'content'"}, status=400)

        dispatch_text = message if message.startswith(PREFIX_STANDARD_NOTIFY) else f"**[{node_id}]**: {message}"
        await self._notify_mod_channel(dispatch_text)
        return web.json_response({"status": "sent", "node": node_id})

    @staticmethod
    def _check_ingest_auth(request: web.Request) -> bool:
        """Solo DEADMAN_SECRET_KEY (no los tokens literales que acepta _check_auth)."""
        import hmac

        secret = str(getattr(config, "DEADMAN_SECRET_KEY", "")).strip()
        auth = request.headers.get("Authorization", "")
        token = auth[7:].strip() if auth.startswith("Bearer ") else request.headers.get("X-Orion-Key", "").strip()
        return bool(secret and token) and hmac.compare_digest(token, secret)

    async def handle_telemetry_ingest(self, request: web.Request) -> web.Response:
        """Recibe spans por lotes ({"spans": [...]}, máx. 2000) y los guarda en data/telemetry.db."""
        if not self._check_ingest_auth(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "JSON inválido"}, status=400)
        spans = body.get("spans") if isinstance(body, dict) else None
        if not isinstance(spans, list) or len(spans) > 2000:
            return web.json_response({"error": "se espera {'spans': [...]} con hasta 2000 elementos"}, status=400)
        inserted = await asyncio.to_thread(telemetry.ingest, spans)
        _node_presence("record", str(body.get("origin_node", "")), "telemetry", f"{inserted} spans")
        telemetry.annotate(received=len(spans), inserted=inserted, origin_node=str(body.get("origin_node", ""))[:40])
        return web.json_response({"received": len(spans), "inserted": inserted})

    async def handle_health(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "status": "ok",
                "bot_ready": self.bot.is_ready(),
                "bot_user": str(self.bot.user) if self.bot.user else None,
                "connected_agents_ws": len(self.active_ws_clients),
                "pending_queue_size": self.pending_tasks_for_agy.qsize(),
                "latency_ms": round(self.bot.latency * 1000, 1) if self.bot.is_ready() else None,
                "timestamp": time.time(),
            }
        )

    async def handle_omniroute_health(self, request: web.Request) -> web.Response:
        import aiohttp

        try:
            async with (
                aiohttp.ClientSession() as s,
                s.get("http://omniroute:20128/", timeout=aiohttp.ClientTimeout(total=2.5)) as resp,
            ):
                return web.json_response({"status": "reachable", "http_code": resp.status})
        except Exception as e:
            return web.json_response({"status": "unreachable", "error": str(e)}, status=503)

    async def handle_status(self, request: web.Request) -> web.Response:
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        return web.json_response(
            {
                "status": "ok",
                "bot_user": str(self.bot.user),
                "bot_id": self.bot.user.id if self.bot.user else None,
                "guilds": [{"id": g.id, "name": g.name} for g in self.bot.guilds],
                "connected_agents_ws": len(self.active_ws_clients),
                "latest_agy_telemetry": self.latest_agy_telemetry,
                "cogs_loaded": list(self.bot.cogs.keys()),
                "api_port": API_PORT,
                "timestamp": time.time(),
            }
        )

    async def handle_desktop_hud(self, request: web.Request) -> web.Response:
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401, headers=DEFAULT_CORS_HEADERS)

        self.last_hud_poll_ts = time.time()

        import desktop_hud

        data = await asyncio.to_thread(
            desktop_hud.build_desktop_hud_payload,
            latest_agy_telemetry=self.latest_agy_telemetry,
            approval_registry=getattr(self, "approval_registry", None),
        )
        return web.json_response(data, headers=DEFAULT_CORS_HEADERS)

    async def handle_desktop_mood(self, request: web.Request) -> web.Response:
        """Actualiza o limpia el override manual de estado de ánimo desde el cliente GPUI."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401, headers=DEFAULT_CORS_HEADERS)

        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON body"}, status=400, headers=DEFAULT_CORS_HEADERS)

        if not isinstance(body, dict):
            return web.json_response({"error": "Body must be a JSON object"}, status=400, headers=DEFAULT_CORS_HEADERS)

        import math

        from mood_engine import MOOD_EMOJIS, MoodEngine

        raw_mood = body.get("mood")
        if not isinstance(raw_mood, str) or not raw_mood.strip():
            return web.json_response({"error": "Missing or invalid 'mood'"}, status=400, headers=DEFAULT_CORS_HEADERS)
        mood_upper = raw_mood.strip().upper()
        if mood_upper not in MOOD_EMOJIS:
            return web.json_response(
                {"error": f"Unknown mood '{raw_mood}'", "valid_moods": sorted(MOOD_EMOJIS.keys())},
                status=400,
                headers=DEFAULT_CORS_HEADERS,
            )

        raw_energy = body.get("energy", 0.85)
        raw_patience = body.get("patience", 0.90)
        for field_name, val in (("energy", raw_energy), ("patience", raw_patience)):
            if isinstance(val, bool) or not isinstance(val, int | float) or not math.isfinite(val):
                return web.json_response(
                    {"error": f"Invalid '{field_name}': must be a finite number"},
                    status=400,
                    headers=DEFAULT_CORS_HEADERS,
                )
            if not (0.0 <= float(val) <= 1.0):
                return web.json_response(
                    {"error": f"Invalid '{field_name}': must be between 0.0 and 1.0"},
                    status=400,
                    headers=DEFAULT_CORS_HEADERS,
                )

        manual_override = body.get("manual_override", True)
        if not isinstance(manual_override, bool):
            return web.json_response(
                {"error": "Invalid 'manual_override': must be boolean"},
                status=400,
                headers=DEFAULT_CORS_HEADERS,
            )

        energy = float(raw_energy)
        patience = float(raw_patience)

        def _apply_mood() -> bool:
            mood_eng = MoodEngine()
            if manual_override:
                return mood_eng.set_manual_override(mood_upper, energy=energy, patience=patience)
            return mood_eng.clear_manual_override()

        ok = await asyncio.to_thread(_apply_mood)
        if not ok:
            return web.json_response(
                {"ok": False, "error": "Failed to persist mood override"},
                status=500,
                headers=DEFAULT_CORS_HEADERS,
            )

        return web.json_response(
            {
                "ok": True,
                "mood": mood_upper,
                "energy": energy,
                "patience": patience,
                "manual_override": manual_override,
            },
            headers=DEFAULT_CORS_HEADERS,
        )

    async def handle_hud_approval_create(self, request: web.Request) -> web.Response:
        """Crea un token de aprobación remota (fail-closed) para acciones sensibles."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401, headers=DEFAULT_CORS_HEADERS)

        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON body"}, status=400, headers=DEFAULT_CORS_HEADERS)

        if not isinstance(body, dict):
            return web.json_response({"error": "Body must be a JSON object"}, status=400, headers=DEFAULT_CORS_HEADERS)

        source = body.get("source")
        action_type = body.get("action_type")
        summary = body.get("summary")

        if (
            not source
            or not isinstance(source, str)
            or not action_type
            or not isinstance(action_type, str)
            or not summary
            or not isinstance(summary, str)
        ):
            return web.json_response(
                {"error": "Missing or invalid required fields (source, action_type, summary)"},
                status=400,
                headers=DEFAULT_CORS_HEADERS,
            )

        job_id = body.get("job_id")
        if job_id is not None and not isinstance(job_id, str):
            return web.json_response({"error": "job_id must be a string"}, status=400, headers=DEFAULT_CORS_HEADERS)

        ttl_secs = body.get("ttl_secs")
        if ttl_secs is not None:
            try:
                ttl_secs = float(ttl_secs)
            except (ValueError, TypeError):
                return web.json_response(
                    {"error": "ttl_secs must be a number"}, status=400, headers=DEFAULT_CORS_HEADERS
                )

        registry = getattr(self, "approval_registry", None)
        if registry is None:
            return web.json_response(
                {"error": "Approval registry unavailable"}, status=503, headers=DEFAULT_CORS_HEADERS
            )

        item = registry.create(
            source=source.strip(),
            action_type=action_type.strip(),
            summary=summary,
            job_id=job_id.strip() if job_id else None,
            ttl_secs=ttl_secs,
        )
        return web.json_response(
            {
                "token_id": item.token_id,
                "expires_at": item.expires_at,
                "ttl_secs": item.ttl_secs,
                "status": item.status.value,
            },
            status=201,
            headers=DEFAULT_CORS_HEADERS,
        )

    async def handle_hud_approval_get(self, request: web.Request) -> web.Response:
        """Consulta el estado actual de un token de aprobación remota."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401, headers=DEFAULT_CORS_HEADERS)

        token_id = request.match_info.get("token_id", "").strip()
        if not token_id:
            return web.json_response({"error": "Missing token_id"}, status=400, headers=DEFAULT_CORS_HEADERS)

        registry = getattr(self, "approval_registry", None)
        if registry is None:
            return web.json_response(
                {"error": "Approval registry unavailable"}, status=503, headers=DEFAULT_CORS_HEADERS
            )

        item = registry.get(token_id)
        if item is None:
            return web.json_response({"error": "Approval token not found"}, status=404, headers=DEFAULT_CORS_HEADERS)

        return web.json_response(item.to_dict(), status=200, headers=DEFAULT_CORS_HEADERS)

    async def handle_hud_approval_decision(self, request: web.Request) -> web.Response:
        """Resuelve una aprobación remota ('gpui_hud' o 'discord') garantizando First-Writer-Wins."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401, headers=DEFAULT_CORS_HEADERS)

        token_id = request.match_info.get("token_id", "").strip()
        if not token_id:
            return web.json_response({"error": "Missing token_id"}, status=400, headers=DEFAULT_CORS_HEADERS)

        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON body"}, status=400, headers=DEFAULT_CORS_HEADERS)

        if not isinstance(body, dict):
            return web.json_response({"error": "Body must be a JSON object"}, status=400, headers=DEFAULT_CORS_HEADERS)

        approve = body.get("approve")
        if not isinstance(approve, bool):
            return web.json_response({"error": "'approve' must be a boolean"}, status=400, headers=DEFAULT_CORS_HEADERS)

        source = body.get("source")
        if not source or not isinstance(source, str):
            return web.json_response(
                {"error": "'source' must be a non-empty string"}, status=400, headers=DEFAULT_CORS_HEADERS
            )

        registry = getattr(self, "approval_registry", None)
        if registry is None:
            return web.json_response(
                {"error": "Approval registry unavailable"}, status=503, headers=DEFAULT_CORS_HEADERS
            )

        status, approval = registry.resolve(
            token_id=token_id,
            approve=approve,
            decided_by=source.strip(),
        )

        if status == "not_found":
            return web.json_response({"error": "Approval token not found"}, status=404, headers=DEFAULT_CORS_HEADERS)
        if status == "conflict":
            curr_status = approval.status.value if approval is not None else "conflict"
            return web.json_response(
                {"error": "Approval already decided", "status": curr_status},
                status=409,
                headers=DEFAULT_CORS_HEADERS,
            )
        if status == "expired":
            return web.json_response({"error": "Approval expired"}, status=410, headers=DEFAULT_CORS_HEADERS)
        if status in ("ok", "approved", "denied") and approval is not None:
            return web.json_response(
                {"ok": True, "token_id": token_id, "status": approval.status.value},
                status=200,
                headers=DEFAULT_CORS_HEADERS,
            )

        return web.json_response({"error": f"Unknown status {status}"}, status=400, headers=DEFAULT_CORS_HEADERS)

    async def dispatch_harness_discord_notification(self, event_name: str, payload: dict[str, Any]) -> None:
        """Despacha notificaciones o fallback de aprobación del Coding Harness hacia Discord."""
        if event_name == "approval_fallback":
            token_id = str(payload.get("token_id", ""))
            action_type = str(payload.get("action_type", "unknown"))
            summary = str(payload.get("summary", ""))
            job_id = str(payload.get("job_id", "") or "n/a")
            ttl_secs = payload.get("ttl_secs", 60.0)

            msg = (
                f"⚠️ **[HUD APPROVAL REQUIRED]** Acción sensible en Coding Harness:\n"
                f"• **Acción:** `{action_type}`\n"
                f"• **Trabajo:** `{job_id}`\n"
                f"• **Resumen:** {summary}\n"
                f"• **Token:** `{token_id}` (Expira en {ttl_secs}s)"
            )
            view = DiscordApprovalView(cog=self, token_id=token_id)
            try:
                await self._send_notification_dm(
                    target_uid=None,
                    raw_embed=None,
                    message=msg,
                    node_id="coding_harness",
                    view=view,
                )
            except Exception as exc:
                logger.warning(f"Error despachando fallback de aprobación a Discord: {exc}")
        else:
            try:
                status_val = payload.get("status", "")
                task_or_job = payload.get("task_id") or payload.get("job_id")
                msg = f"ℹ️ **[Coding Harness]** {event_name}: job `{task_or_job}` status={status_val}"
                await self._send_notification_dm(
                    target_uid=None,
                    raw_embed=None,
                    message=msg,
                    node_id="coding_harness",
                )
            except Exception as exc:
                logger.debug(f"Error despachando notificación de harness a Discord: {exc}")

    # ------------------------------------------------------------------
    # 8. Endpoints de Voz y Audio (Orion Voice Activity & Web)
    # ------------------------------------------------------------------
    async def handle_cors_options(self, request: web.Request) -> web.Response:
        return web.Response(
            status=204,
            headers={
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": CORS_METHODS,
                "Access-Control-Allow-Headers": f"{CORS_HEADERS}, Range, X-Requested-With",
            },
        )

    async def handle_voice_presets(self, request: web.Request) -> web.Response:
        from cogs.voice import VOICE_PRESETS

        return web.json_response(
            {"ok": True, "presets": VOICE_PRESETS, "default": "normal"}, headers=DEFAULT_CORS_HEADERS
        )

    async def handle_voice_reload(self, request: web.Request) -> web.Response:
        if not self._check_auth(request, allow_voice_token=True):
            return web.json_response({"error": "Unauthorized"}, status=401, headers=DEFAULT_CORS_HEADERS)

        data = {}
        with contextlib.suppress(Exception):
            data = await request.json()

        new_voice = data.get("voice")
        if new_voice is not None:
            valid_voices = getattr(config, "VALID_LIVE_VOICES", {"Fenrir", "Puck", "Charon", "Aoede", "Kore"})
            if not isinstance(new_voice, str) or new_voice not in valid_voices:
                return web.json_response(
                    {"ok": False, "error": "Invalid voice preset"}, status=400, headers=DEFAULT_CORS_HEADERS
                )
            config.GEMINI_LIVE_VOICE = new_voice
            config.persist_env_variable("GEMINI_LIVE_VOICE", new_voice)

        res = config.reload_voice_config()
        voice_cog = self.bot.get_cog("Voz & TTS")
        reloaded_sessions = 0
        if voice_cog and hasattr(voice_cog, "managers"):
            for mgr in voice_cog.managers.values():
                if mgr.live_session:
                    mgr.live_session.hotreload_voice(res["voice"])
                    reloaded_sessions += 1

        return web.json_response(
            {
                "ok": True,
                "message": "Configuración de voz recargada en caliente.",
                "voice": res["voice"],
                "engine": res["engine"],
                "reloaded_sessions": reloaded_sessions,
            },
            headers=DEFAULT_CORS_HEADERS,
        )

    async def handle_voice_status(self, request: web.Request) -> web.Response:
        cors_headers = DEFAULT_CORS_HEADERS
        from cogs.voice import VOICE_PRESETS

        return web.json_response(
            {
                "ok": True,
                "status": "online",
                "voice_gateway": "OrionXn Realtime Voice Gateway v2.2",
                "active_voice_ws_clients": len(self.active_voice_ws_clients),
                "websocket_endpoints": [ROUTE_WS_VOICE, ROUTE_VOICE_WS],
                "stt_engine": "Groq Whisper (whisper-large-v3-turbo) / OpenAI Fallback",
                "tts_engine": "Edge-TTS Neural v7.2",
                "presets_available": list(VOICE_PRESETS.keys()),
                "default_preset": "normal",
                "streaming_supported": True,
                "transport_protocol": "WebSocket Full-Duplex (WSS) / REST Fallback",
                "webrtc_compatibility": "WebSocket Streaming Relay (Cloudflare WSS Safe)",
                "timestamp": time.time(),
            },
            headers=cors_headers,
        )

    async def handle_webrtc_config(self, request: web.Request) -> web.Response:
        cors_headers = DEFAULT_CORS_HEADERS
        return web.json_response(
            {
                "ok": True,
                "protocol": "WebSocket Voice Streaming Relay",
                "recommended_transport": f"wss://orion.ultraxn.workers.dev{ROUTE_WS_VOICE}",
                "reason": (
                    "Direct WebRTC UDP media is not proxied through standard Cloudflare WAF/CDN without Cloudflare Calls or TURN relay. "
                    "WebSocket Secure (WSS) provides sub-200ms latency, zero-setup traversal and native support in Discord Activities."
                ),
                "ice_servers": [{"urls": "stun:stun.l.google.com:19302"}, {"urls": "stun:stun1.l.google.com:19302"}],
                "endpoints": {
                    "websocket_voice": ROUTE_WS_VOICE,
                    "websocket_voice_alias": ROUTE_VOICE_WS,
                    "rest_talk": ROUTE_VOICE_TALK,
                    "rest_transcribe": ROUTE_VOICE_TRANSCRIBE,
                    "rest_synthesize": ROUTE_VOICE_SYNTHESIZE,
                },
            },
            headers=cors_headers,
        )

    async def handle_webrtc_offer(self, request: web.Request) -> web.Response:
        cors_headers = DEFAULT_CORS_HEADERS
        return web.json_response(
            {
                "ok": False,
                "status": "upgrade_required",
                "message": f"WebRTC UDP media is blocked by Cloudflare proxy. Please use WebSocket voice streaming endpoint at {ROUTE_WS_VOICE} or {ROUTE_VOICE_WS}.",
                "redirect_ws": f"wss://orion.ultraxn.workers.dev{ROUTE_WS_VOICE}",
            },
            status=426,
            headers=cors_headers,
        )

    async def handle_voice_transcribe(self, request: web.Request) -> web.Response:
        """Endpoint REST directo para transcribir audio a texto (STT con Groq/OpenAI Whisper)."""
        cors_headers = DEFAULT_CORS_HEADERS
        if not self._check_auth(request, allow_voice_token=True):
            return web.json_response({"error": "Unauthorized"}, status=401, headers=cors_headers)

        from cogs.voice import transcribe_speech_audio

        audio_bytes, err = await _extract_request_audio_bytes(request)
        if err:
            return web.json_response({"error": err}, status=400, headers=cors_headers)
        if not audio_bytes:
            return web.json_response({"error": "No audio payload received"}, status=400, headers=cors_headers)

        wav_bytes = normalize_audio_to_wav(audio_bytes)
        t0 = time.time()
        transcript = await transcribe_speech_audio(wav_bytes)
        elapsed = round(time.time() - t0, 2)

        return web.json_response(
            {"ok": True, "text": transcript.strip(), "elapsed_seconds": elapsed, "size_bytes": len(audio_bytes)},
            headers=cors_headers,
        )

    async def handle_voice_synthesize(self, request: web.Request) -> web.StreamResponse:
        """Endpoint REST directo para síntesis neuronal TTS (EdgeTTS) con soporte opcional de streaming HTTP."""
        cors_headers = DEFAULT_CORS_HEADERS
        if not self._check_auth(request, allow_voice_token=True):
            return web.json_response({"error": "Unauthorized"}, status=401, headers=cors_headers)

        from cogs.voice import VOICE_PRESETS, clean_text_for_tts

        try:
            body = await request.json()
        except Exception:
            return web.json_response(ERR_INVALID_BODY, status=400, headers=cors_headers)

        text = body.get("text", "").strip()
        if not text:
            return web.json_response({"error": "Missing 'text'"}, status=400, headers=cors_headers)

        preset_key = body.get("preset", "normal")
        cfg = VOICE_PRESETS.get(preset_key, VOICE_PRESETS["normal"])
        selected_voice = body.get("voice") or cfg["voice"]
        selected_rate = body.get("rate") or cfg["rate"]
        selected_pitch = body.get("pitch") or cfg["pitch"]
        should_stream = body.get("stream", False) or (request.query.get("stream", "").lower() in ("true", "1"))

        clean = clean_text_for_tts(text)
        if not clean:
            return web.json_response({"error": "Text is empty after cleanup"}, status=400, headers=cors_headers)

        if should_stream:
            return await _stream_edge_tts_to_response(
                request, clean, selected_voice, selected_rate, selected_pitch, preset_key
            )

        try:
            audio_b64 = await _synthesize_edge_tts_b64(clean, selected_voice, selected_rate, selected_pitch)
            return web.json_response(
                {
                    "ok": True,
                    "text": text,
                    "preset": preset_key,
                    "voice": selected_voice,
                    "audio_base64": audio_b64,
                    "format": "mp3",
                },
                headers=cors_headers,
            )
        except Exception as e:
            logger.exception(f"Error generando TTS en /api/voice/synthesize: {e}")
            return web.json_response({"error": f"TTS failure: {e}"}, status=500, headers=cors_headers)

    async def handle_voice_talk(self, request: web.Request) -> web.Response:
        cors_headers = DEFAULT_CORS_HEADERS
        if not self._check_auth(request, allow_voice_token=True):
            return web.json_response({"error": "Unauthorized"}, status=401, headers=cors_headers)

        from cogs.voice import VOICE_PRESETS, clean_text_for_tts

        user_text, preset_key, user_name, err = await _extract_voice_talk_params(request)
        if err or not user_text:
            return web.json_response({"error": err or "No speech or text detected"}, status=400, headers=cors_headers)

        response_text = await _run_voice_llm_chat(preset_key, user_name, user_text)

        cfg = VOICE_PRESETS.get(preset_key, VOICE_PRESETS["normal"])
        clean = clean_text_for_tts(response_text)
        audio_b64 = ""
        try:
            audio_b64 = await _synthesize_edge_tts_b64(clean, cfg["voice"], cfg["rate"], cfg["pitch"])
        except Exception as e:
            logger.exception(f"Error generando audio en /api/voice/talk: {e}")

        return web.json_response(
            {
                "ok": True,
                "user_text": user_text,
                "response_text": response_text,
                "audio_base64": audio_b64,
                "preset": preset_key,
                "voice": cfg["voice"],
            },
            headers=cors_headers,
        )

    async def handle_ws_voice(self, request: web.Request) -> web.WebSocketResponse:
        """
        WebSocket bidireccional en tiempo real para transmisión de audio STT/TTS
        dedicado a la Discord Activity y clientes Web App.
        """
        ws = web.WebSocketResponse(heartbeat=20.0, max_msg_size=32 * 1024 * 1024)
        await ws.prepare(request)

        from cogs.voice import VOICE_PRESETS

        is_authenticated = self._check_auth(request, allow_voice_token=True)
        client_ip = request.remote or "unknown"
        session_id = f"voice_{int(time.time() * 1000)}"
        preset_key = request.query.get("preset", "normal")
        if preset_key not in VOICE_PRESETS:
            preset_key = "normal"
        user_name = request.query.get("user_name", "Nero")
        binary_audio_output = request.query.get("binary_output", "false").lower() in ("true", "1")

        session = VoiceWSSession(ws, session_id, user_name, preset_key, binary_audio_output)
        self.active_voice_ws_clients.add(ws)
        logger.info(
            f"🎙️ [Voice WS] Cliente conectado desde {client_ip} (Session: {session_id}, Auth: {is_authenticated})"
        )

        await session.send_ready(is_authenticated)

        try:
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    if not await session.handle_binary(msg.data, is_authenticated):
                        break
                elif msg.type == WSMsgType.TEXT:
                    try:
                        payload = json.loads(msg.data)
                    except Exception:
                        continue
                    keep_going, is_auth = await session.handle_text(payload, is_authenticated)
                    is_authenticated = is_auth
                    if not keep_going:
                        break
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED):
                    break
        finally:
            self.active_voice_ws_clients.discard(ws)
            session.cancel_active()

        return ws

    async def _notify_mod_channel(self, text: str = "", embed: Optional[discord.Embed] = None):
        if not text and not embed:
            return

        try:
            channel = self.bot.get_channel(MOD_CHANNEL_ID) or await self.bot.fetch_channel(MOD_CHANNEL_ID)
            if not channel:
                return

            if embed:
                await channel.send(content=text if text else None, embed=embed)
                return

            clean_text = _sanitize_discord_notification_text(text)
            try:
                from orion_bot import smart_split_discord_message

                chunks = smart_split_discord_message(clean_text, max_chunk_size=1900)
            except Exception:
                chunks = [clean_text[i : i + 1900] for i in range(0, len(clean_text), 1900)]

            for chunk in chunks:
                await channel.send(chunk)
        except Exception as e:
            logger.debug(f"No se pudo notificar en canal {MOD_CHANNEL_ID}: {e}")

    # ------------------------------------------------------------------
    # 9. Comandos en Discord para Nero
    # ------------------------------------------------------------------
    @commands.command(name="agy")
    async def cmd_dispatch_to_agy(self, ctx: commands.Context, *, instruction: str):
        """Envía una instrucción u orden directamente al Termux de AGY desde Discord."""
        if ctx.author.id != int(
            config.ADMIN_USER_IDS[0] if isinstance(config.ADMIN_USER_IDS, list) else config.ADMIN_USER_IDS
        ):
            await ctx.send("⛔ Solo Nero (Nivel 0) puede despachar órdenes a AGY.")
            return

        task_id = f"cmd_{int(time.time() * 1000)}"
        payload = {
            "type": "dispatch_task",
            "task_id": task_id,
            "instruction": instruction,
            "sender": "Nero via Discord",
            "timestamp": time.time(),
        }

        # Si hay WebSocket activo, mandar y esperar respuesta
        if self.active_ws_clients:
            target_ws = next(iter(self.active_ws_clients))
            fut = asyncio.get_event_loop().create_future()
            self.task_futures[task_id] = fut

            await target_ws.send_json(payload)
            await ctx.send(f"🛰️ **[Enviado a AGY via WebSocket]** `{instruction}`\n⏳ Esperando respuesta...")

            try:
                result = await asyncio.wait_for(fut, timeout=45.0)
                out = result.get("output", "(Sin salida reportada)")
                clean_out = out.strip()
                if "```" in clean_out or clean_out.startswith("#") or "\n#" in clean_out:
                    resp_str = f"[📊 REPORTE] **[Respuesta de AGY Termux]:**\n{clean_out}"
                else:
                    resp_str = f"[📊 REPORTE] **[Respuesta de AGY Termux]:**\n```bash\n{clean_out}\n```"
                await ctx.reply(resp_str, mention_author=False)
            except asyncio.TimeoutError:
                await ctx.send(
                    "⚠️ AGY recibió la orden pero tardó más de 45s en responder. La respuesta llegará cuando termine."
                )
            finally:
                self.task_futures.pop(task_id, None)
        else:
            # Encolar para polling
            await self.pending_tasks_for_agy.put(payload)
            await ctx.send(
                "📥 **[Encolado]** AGY no tiene WebSocket activo en este momento. La tarea quedará esperando que haga poll o conecte."
            )

    # ------------------------------------------------------------------
    # 9.1 Termux Cyberdeck — Hardware & Sensor Control (Nero Nivel 0)
    # ------------------------------------------------------------------
    def _resolve_hardware_ws(self, node_hint: str) -> Optional[web.WebSocketResponse]:
        hint = node_hint.strip().lower()
        for ws in self.active_ws_clients.copy():
            if not ws.closed:
                node = str(getattr(ws, "node_id", "")).strip().lower()
                if (hint in node) if hint else ("termux" in node or node.startswith("agy")):
                    return ws
        if self.active_ws_clients and not hint:
            return next(iter(self.active_ws_clients))
        return None

    @staticmethod
    async def _prepare_hardware_speak_params(params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        p = dict(params or {})
        text_to_speak = p.get("text", "").strip()
        preset = p.get("preset", "normal")
        if not text_to_speak:
            return p

        try:
            import base64

            import edge_tts

            from cogs.voice import VOICE_PRESETS, clean_text_for_tts

            clean_t = clean_text_for_tts(text_to_speak)
            cfg = VOICE_PRESETS.get(
                preset,
                VOICE_PRESETS.get("normal", {"voice": "es-CL-LorenzoNeural", "rate": "+0%", "pitch": "+0Hz"}),
            )
            comm = edge_tts.Communicate(
                clean_t,
                cfg.get("voice", "es-CL-LorenzoNeural"),
                rate=cfg.get("rate", "+0%"),
                pitch=cfg.get("pitch", "+0Hz"),
            )
            audio_bytes = bytearray()
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    audio_bytes.extend(chunk["data"])
            p["audio_base64"] = base64.b64encode(audio_bytes).decode("utf-8")
            p["format"] = "mp3"
            p["voice"] = cfg.get("voice", "es-CL-LorenzoNeural")
        except Exception as e_tts:
            logger.warning(f"⚠️ [TTS Neural Hardware] Fallback a texto plano por error: {e_tts}")
        return p

    async def dispatch_hardware_action(
        self, action: str, params: Optional[Dict[str, Any]] = None, timeout: float = 20.0, node_hint: str = ""
    ) -> Dict[str, Any]:
        """
        Envía una directiva de hardware directa a AGY-Termux vía WebSocket persistente.
        Espera la respuesta atómica de Termux y la retorna.
        Con node_hint solo se usa un nodo cuyo id lo contenga (sin caer en otro nodo).
        """
        target_ws = self._resolve_hardware_ws(node_hint)
        if not target_ws or target_ws.closed:
            return {"status": "error", "error": "Nodo AGY-Termux no está conectado por WebSocket actualmente."}

        task_id = f"hw_{action}_{int(time.time() * 1000)}"
        fut = asyncio.get_running_loop().create_future()
        self.task_futures[task_id] = fut

        if action == "speak":
            params = await self._prepare_hardware_speak_params(params)

        payload = {
            "type": "hardware_action",
            "task_id": task_id,
            "action": action,
            "params": params or {},
            "timestamp": time.time(),
        }

        try:
            await target_ws.send_json(payload)
            result = await asyncio.wait_for(fut, timeout=timeout)
            return result
        except asyncio.TimeoutError:
            return {
                "status": "error",
                "error": f"Tiempo de espera agotado ({timeout}s) esperando hardware en AGY-Termux.",
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}
        finally:
            self.task_futures.pop(task_id, None)

    @commands.command(name="bateria", aliases=["battery", "batería"])
    async def cmd_termux_battery(self, ctx: commands.Context):
        """Consulta el estado en tiempo real de la batería del dispositivo Termux de Nero."""
        if ctx.author.id != int(
            config.ADMIN_USER_IDS[0] if isinstance(config.ADMIN_USER_IDS, list) else config.ADMIN_USER_IDS
        ):
            await ctx.send("⛔ Solo Nero (Nivel 0) puede consultar la telemetría del dispositivo físico.")
            return

        msg = await ctx.send("🔋 Consultando telemetría de batería en AGY-Termux...")
        res = await self.dispatch_hardware_action("battery_status", timeout=12.0)

        if res.get("status") == "error":
            await msg.edit(content=f"⚠️ {res.get('error')}")
            return

        data = res.get("data")
        if not data and "output" in res:
            try:
                data = json.loads(res["output"])
            except Exception:
                data = {}

        if isinstance(data, dict) and "percentage" in data:
            pct = data.get("percentage", "N/A")
            status = data.get("status", "N/A")
            plugged = data.get("plugged", "DESCONECTADO")
            temp = data.get("temperature", "N/A")
            health = data.get("health", "N/A")

            icon = "⚡" if plugged != "UNPLUGGED" else "🔋"
            embed_color = 0x00FF88
            try:
                if int(pct) <= 20:
                    embed_color = 0xFF3333
                elif int(pct) <= 50:
                    embed_color = 0xFFAA00
            except Exception:
                pass

            embed = discord.Embed(
                title=f"{icon} Estado de Batería — Cyberdeck Android",
                color=embed_color,
                timestamp=discord.utils.utcnow(),
            )
            embed.add_field(name="Nivel de Carga", value=f"**{pct}%**", inline=True)
            embed.add_field(name="Estado", value=f"`{status}`", inline=True)
            embed.add_field(name="Alimentación", value=f"`{plugged}`", inline=True)
            embed.add_field(name="Temperatura", value=f"{temp}°C" if temp != "N/A" else "N/A", inline=True)
            embed.add_field(name="Salud", value=f"`{health}`", inline=True)
            embed.set_footer(text="Termux:API • Battery Guardian")
            await msg.edit(content=None, embed=embed)
        else:
            await msg.edit(content=f"🔋 **Telemetría de Batería:**\n```json\n{res.get('output', str(res))}\n```")

    @commands.command(name="sonar", aliases=["sirena", "alarma_fisica"])
    async def cmd_termux_alarm(self, ctx: commands.Context):
        """Dispara la alarma física sonora en el teléfono físico a máximo volumen."""
        if ctx.author.id != int(
            config.ADMIN_USER_IDS[0] if isinstance(config.ADMIN_USER_IDS, list) else config.ADMIN_USER_IDS
        ):
            await ctx.send("⛔ Solo Nero (Nivel 0) puede activar la alarma física.")
            return

        msg = await ctx.send("🚨 Transmitiendo baliza de alarma a volumen máximo hacia AGY-Termux...")
        res = await self.dispatch_hardware_action("alarm", timeout=12.0)
        if res.get("status") == "error":
            await msg.edit(content=f"⚠️ {res.get('error')}")
            return
        await msg.edit(
            content="🚨 **[Alarma Física Disparada]** El teléfono físico de Nero está sonando a volumen máximo (15/15)."
        )

    @commands.command(name="hablar", aliases=["termux_speak", "say_device"])
    async def cmd_termux_speak(self, ctx: commands.Context, *, text: str):
        """Hace que el teléfono físico de Nero pronuncie un mensaje en voz alta por su altavoz con voz neural."""
        if ctx.author.id != int(
            config.ADMIN_USER_IDS[0] if isinstance(config.ADMIN_USER_IDS, list) else config.ADMIN_USER_IDS
        ):
            await ctx.send("⛔ Solo Nero (Nivel 0) puede enviar órdenes de voz física.")
            return

        clean_text = text.strip()
        if not clean_text:
            await ctx.send("⚠️ Especifica el texto a pronunciar: `!hablar [preset] <mensaje>`")
            return

        preset = "normal"
        parts = clean_text.split(maxsplit=1)
        from cogs.voice import VOICE_PRESETS

        possible_preset = parts[0].lower()
        if possible_preset in VOICE_PRESETS and len(parts) > 1:
            preset = possible_preset
            clean_text = parts[1].strip()
        elif f"sensual_{possible_preset}" in VOICE_PRESETS and len(parts) > 1:
            preset = f"sensual_{possible_preset}"
            clean_text = parts[1].strip()

        preset_name = VOICE_PRESETS.get(preset, {}).get("name", "Orion Lorenzo (Chileno)")
        msg = await ctx.send(f'🗣️ Sintetizando voz neural ({preset_name}) y transmitiendo a Termux: *"{clean_text}"*...')
        res = await self.dispatch_hardware_action("speak", {"text": clean_text, "preset": preset}, timeout=20.0)
        if res.get("status") == "error":
            await msg.edit(content=f"⚠️ {res.get('error')}")
            return
        await msg.edit(
            content=f'🗣️ **[Vocalizado en Celular]** *"{clean_text}"* reproducido en audio neural ({preset_name}) por el altavoz de Termux.'
        )

    @commands.command(name="foto", aliases=["camera", "snap"])
    async def cmd_termux_photo(self, ctx: commands.Context, cam_choice: str = "trasera"):
        """Captura una foto remota desde la cámara del teléfono físico y la envía a Discord."""
        if ctx.author.id != int(
            config.ADMIN_USER_IDS[0] if isinstance(config.ADMIN_USER_IDS, list) else config.ADMIN_USER_IDS
        ):
            await ctx.send("⛔ Solo Nero (Nivel 0) puede solicitar capturas de cámara remota.")
            return

        cam_id = 1 if cam_choice.lower() in ("frontal", "front", "selfie", "1") else 0
        cam_label = "Frontal" if cam_id == 1 else "Trasera"

        msg = await ctx.send(f"📸 Disparando obturador en AGY-Termux (Cámara {cam_label})...")
        res = await self.dispatch_hardware_action("photo", {"camera": cam_id}, timeout=25.0)

        if res.get("status") == "error":
            await msg.edit(content=f"⚠️ {res.get('error')}")
            return

        import base64
        import io

        b64_data = res.get("photo_base64") or res.get("image_base64")
        if b64_data:
            try:
                img_bytes = base64.b64decode(b64_data)
                d_file = discord.File(io.BytesIO(img_bytes), filename="orion_snap.jpg")
                embed = discord.Embed(
                    title=f"📸 Captura Remota — Cámara {cam_label}",
                    description="Fotografía tomada desde el nodo Android AGY-Termux.",
                    color=0x00F0FF,
                    timestamp=discord.utils.utcnow(),
                )
                embed.set_image(url="attachment://orion_snap.jpg")
                await ctx.reply(embed=embed, file=d_file, mention_author=False)
                await msg.delete()
                return
            except Exception as e:
                await msg.edit(content=f"⚠️ Error decodificando imagen: {e}")
                return

        out_txt = res.get("output", "Foto capturada en el dispositivo.")
        await msg.edit(content=f"📸 **[Captura Exitosa]** {out_txt}")

    @commands.command(name="ubicacion", aliases=["gps", "localizar", "ubicación"])
    async def cmd_termux_location(self, ctx: commands.Context):
        """Consulta la posición GPS en vivo del dispositivo Android de Nero."""
        if ctx.author.id != int(
            config.ADMIN_USER_IDS[0] if isinstance(config.ADMIN_USER_IDS, list) else config.ADMIN_USER_IDS
        ):
            await ctx.send("⛔ Solo Nero (Nivel 0) puede consultar la geolocalización física.")
            return

        msg = await ctx.send("🛰️ Adquiriendo fix de GPS en AGY-Termux...")
        res = await self.dispatch_hardware_action("location", timeout=25.0)

        if res.get("status") == "error":
            await msg.edit(content=f"⚠️ {res.get('error')}")
            return

        loc_data = res.get("data")
        if not loc_data and "output" in res:
            try:
                loc_data = json.loads(res["output"])
            except Exception:
                loc_data = {}

        if isinstance(loc_data, dict) and "latitude" in loc_data:
            lat = loc_data.get("latitude")
            lon = loc_data.get("longitude")
            accuracy = loc_data.get("accuracy", "N/A")
            provider = loc_data.get("provider", "gps")
            maps_url = f"https://www.google.com/maps?q={lat},{lon}"

            embed = discord.Embed(
                title="🛰️ Geolocalización en Tiempo Real — AGY-Termux", color=0x00E5FF, timestamp=discord.utils.utcnow()
            )
            embed.add_field(name="Latitud", value=f"`{lat}`", inline=True)
            embed.add_field(name="Longitud", value=f"`{lon}`", inline=True)
            embed.add_field(name="Precisión", value=f"{accuracy} m", inline=True)
            embed.add_field(name="Proveedor", value=f"`{str(provider).upper()}`", inline=True)
            embed.add_field(name="Google Maps", value=f"[Abrir Coordenadas en Mapa]({maps_url})", inline=False)
            embed.set_footer(text="Termux:API • GPS Fix")
            await msg.edit(content=None, embed=embed)
        else:
            out_str = res.get("output", str(res))
            await msg.edit(content=f"🛰️ **Ubicación Reportada:**\n```\n{out_str}\n```")

    # ------------------------------------------------------------------
    # POST /api/github/audit — Auditoría Unificada (Blade & Aegis)
    # ------------------------------------------------------------------
    async def handle_github_audit(self, request: web.Request) -> web.Response:
        if not self._check_auth(request):
            return web.json_response(
                {"error": "Unauthorized", "hint": "Header X-Orion-Key or Bearer <DEADMAN_SECRET_KEY>"}, status=401
            )

        try:
            body = await request.json()
        except Exception:
            return web.json_response(ERR_INVALID_BODY, status=400)

        repo = body.get("repo", "").strip()
        commit_sha = body.get("commit_sha", "").strip()
        branch = body.get("branch", "").strip()
        author = body.get("author", "").strip()
        diff_text = body.get("diff", "").strip()
        files = body.get("files", {})
        oxlint_diagnostics = body.get("oxlint_diagnostics", [])
        pr_url = body.get("pr_url", "").strip()
        manifests = body.get("manifests", {})

        if not diff_text:
            return web.json_response({"error": "Missing 'diff'"}, status=400)

        logger.info(
            f"📡 [API GitHub Audit] Auditoría solicitada para {repo} ({commit_sha[:7]} / {branch}) por {author} (Archivos: {len(files)}, Oxlint: {len(oxlint_diagnostics)}, Manifiestos: {len(manifests)})"
        )

        try:
            from reviewer.ai.github import audit_github_payload

            result = await audit_github_payload(body)

            # Notificar a Discord en MOD_CHANNEL_ID de forma no bloqueante
            try:
                mod_chan = self.bot.get_channel(MOD_CHANNEL_ID)
                if mod_chan:
                    from reviewer.engine import build_discord_embed

                    embed = build_discord_embed(result, pr_url=pr_url)
                    self._audit_notify_task = asyncio.create_task(mod_chan.send(embed=embed))
            except Exception as d_err:
                logger.debug(f"No se pudo enviar embed a Discord: {d_err}")

            return web.json_response(result)
        except Exception as e:
            logger.exception(f"❌ [API GitHub Audit] Error: {e}")
            return web.json_response({"error": "Audit failure", "detail": str(e)}, status=500)

    # ------------------------------------------------------------------
    # POST /api/compactor/compact — Orion Verbatim Compactor (Lossless)
    # ------------------------------------------------------------------
    async def handle_compactor_compact(self, request: web.Request) -> web.Response:
        """Endpoint para compactación sin pérdida (Orion Verbatim Compactor)."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        try:
            body = await request.json()
        except Exception:
            return web.json_response(ERR_INVALID_BODY, status=400)

        messages = body.get("messages", [])
        if not messages or not isinstance(messages, list):
            return web.json_response({"error": "Field 'messages' must be a non-empty list"}, status=400)

        max_tokens = body.get("max_tokens")
        use_scorer = body.get("use_scorer", True)

        try:
            from compactor import OrionVerbatimCompactor

            compactor = OrionVerbatimCompactor()
            res = compactor.compact(messages, max_tokens_target=max_tokens, use_scorer=use_scorer)

            return web.json_response(
                {
                    "status": "success",
                    "messages": res.messages,
                    "stats": {
                        "original_chars": res.stats.original_chars,
                        "compacted_chars": res.stats.compacted_chars,
                        "original_tokens": res.stats.original_estimated_tokens,
                        "compacted_tokens": res.stats.compacted_estimated_tokens,
                        "reduction_percentage": res.stats.reduction_percentage,
                        "stage1_pruned": res.stats.stage1_deterministic_pruned,
                        "stage2_pruned": res.stats.stage2_scorer_pruned,
                        "elapsed_ms": res.stats.elapsed_ms,
                    },
                }
            )
        except Exception as e:
            logger.exception(f"❌ [Compactor API] Error: {e}")
            return web.json_response({"error": "Compaction error", "detail": str(e)}, status=500)

    # ------------------------------------------------------------------
    # Endpoints REST del Coding Harness (/api/coding/jobs...)
    # ------------------------------------------------------------------
    async def handle_coding_jobs_create(self, request: web.Request) -> web.Response:
        """Encola un trabajo de Coding Harness en background (HTTP 202)."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        try:
            body = await request.json()
        except Exception:
            return web.json_response(ERR_INVALID_BODY, status=400)

        if not isinstance(body, dict):
            return web.json_response(ERR_INVALID_BODY, status=400)

        from coding_harness.safety import SecurityViolationError, redact_secrets
        from coding_harness.tools_adapter import build_harness_task, get_shared_coding_worker

        try:
            task = build_harness_task(
                goal=body.get("goal", ""),
                repo_path=body.get("repo_path"),
                backend=body.get("backend") if body.get("backend") is not None else "native",
                base_ref=body.get("base_ref") if body.get("base_ref") is not None else "HEAD",
                target_files=body.get("target_files"),
                test_commands=body.get("test_commands"),
                auto_commit=body.get("auto_commit") if body.get("auto_commit") is not None else False,
                model_override=body.get("model_override"),
                permission_level=0,
                requester_id=0,
            )
            worker = get_shared_coding_worker()
            self._wire_harness_bridge(worker)
            job_id = await worker.start_job(task)
            return web.json_response(
                {
                    "ok": True,
                    "job_id": job_id,
                    "status": "queued",
                    "backend": task.config.backend.value,
                },
                status=202,
            )
        except SecurityViolationError as exc:
            return web.json_response({"ok": False, "error": f"Access denied: {redact_secrets(str(exc))}"}, status=403)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": redact_secrets(str(exc))}, status=400)

    async def handle_coding_job_status(self, request: web.Request) -> web.Response:
        """Retorna estado y checkpoints redactados de un trabajo de Coding Harness."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        job_id = request.match_info.get("job_id", "").strip()
        if not job_id:
            return web.json_response({"ok": False, "error": "Missing job_id"}, status=400)

        from coding_harness.tools_adapter import format_job_status_dict, get_shared_coding_worker

        worker = get_shared_coding_worker()
        status_data = await worker.get_status(job_id)
        if status_data is None:
            return web.json_response({"ok": False, "error": f"Coding job {job_id!r} not found"}, status=404)

        return web.json_response(format_job_status_dict(status_data), status=200)

    async def handle_coding_job_abort(self, request: web.Request) -> web.Response:
        """Solicita el aborto de un trabajo activo de Coding Harness."""
        if not self._check_auth(request):
            return web.json_response({"error": "Unauthorized"}, status=401)

        job_id = request.match_info.get("job_id", "").strip()
        if not job_id:
            return web.json_response({"ok": False, "error": "Missing job_id"}, status=400)

        from coding_harness.tools_adapter import get_shared_coding_worker

        worker = get_shared_coding_worker()
        aborted = await worker.request_abort(job_id)
        if not aborted:
            return web.json_response(
                {
                    "ok": False,
                    "job_id": job_id,
                    "aborted": False,
                    "error": "Job not found",
                },
                status=404,
            )

        return web.json_response({"ok": True, "job_id": job_id, "aborted": True}, status=200)

    async def _publish_review_to_discord(self, review_data: dict, comments: list[dict]):
        """Publica el Walkthrough en MOD_CHANNEL_ID y abre un hilo con comentarios critical/major (§10.1)."""
        try:
            channel = self.bot.get_channel(MOD_CHANNEL_ID)
            if not channel:
                channel = await self.bot.fetch_channel(MOD_CHANNEL_ID)
            if not channel:
                return

            review_id = review_data.get("id", "rev-unknown")
            crits = int(review_data.get("critical_count", 0))
            majors = int(review_data.get("major_count", 0))
            minors = int(review_data.get("minor_count", 0))
            nits = int(review_data.get("nit_count", 0))

            color = 0x8A2BE2  # Violeta Judgment Day (§10.1)
            embed = discord.Embed(
                title=f"⚖️ [Judgment Day] Revisión de Código • {review_data.get('repo', 'orionXn')}",
                description=review_data.get("summary", "Revisión completada."),
                color=color,
            )
            embed.add_field(
                name="📊 Conteo de Hallazgos",
                value=f"🚨 {crits} críticos · ⚠️ {majors} mayores · ℹ️ {minors} menores · 🔍 {nits} nit",
                inline=False,
            )
            if "risk" in review_data:
                embed.add_field(name="⚡ Riesgo", value=str(review_data["risk"]), inline=True)
            if "estimated_effort" in review_data:
                embed.add_field(name="⏱️ Esfuerzo Estimado", value=str(review_data["estimated_effort"]), inline=True)

            msg = await channel.send(embed=embed)

            # Si hay comentarios critical o major, abrir un hilo debajo con botones de feedback (§10.1)
            actionable = [c for c in comments if str(c.get("severity", "")).lower() in ("critical", "major")]
            if actionable:
                thread = await msg.create_thread(
                    name=f"Revisión {review_id} — {len(actionable)} hallazgo(s) bloqueante(s)",
                    auto_archive_duration=1440,
                )
                from reviewer.ai.discord_view import ReviewFeedbackView

                for c in actionable:
                    c_embed = discord.Embed(
                        title=f"[{str(c.get('severity', '')).upper()}] {c.get('title', '')}",
                        description=c.get("body", ""),
                        color=0xED4245 if str(c.get("severity", "")).lower() == "critical" else 0xFEE75C,
                    )
                    c_embed.add_field(
                        name="📁 Archivo", value=f"`{c.get('file', '')}:{c.get('line_start', '')}`", inline=True
                    )
                    c_embed.add_field(name="🔍 Evidencia", value=f"`{c.get('evidence', '')[:100]}`", inline=False)
                    view = ReviewFeedbackView(comment_id=str(c.get("id", "")))
                    await thread.send(embed=c_embed, view=view)
        except Exception as e:
            logger.debug(f"Error al publicar review en Discord: {e}")

    async def _notify_portfolio_discord(self, embed: discord.Embed) -> None:
        """Envía notificaciones del portafolio a MOD_CHANNEL_ID (o DM al creador) sin permitir menciones."""
        allowed = discord.AllowedMentions.none()
        try:
            channel = self.bot.get_channel(MOD_CHANNEL_ID) or await self.bot.fetch_channel(MOD_CHANNEL_ID)
            if channel is not None:
                await channel.send(embed=embed, allowed_mentions=allowed)
                return
        except Exception as exc:
            logger.debug(f"No se pudo enviar contacto de portafolio al canal {MOD_CHANNEL_ID}: {exc}")

        creator_id = int(getattr(config, "CREATOR_ID", 0) or 0)
        if creator_id:
            creator_user = self.bot.get_user(creator_id) or await self.bot.fetch_user(creator_id)
            if creator_user is not None:
                dm_channel = creator_user.dm_channel or await creator_user.create_dm()
                await dm_channel.send(embed=embed, allowed_mentions=allowed)

    @commands.command(name="orion_restart")
    async def cmd_orion_restart(self, ctx: commands.Context):
        """Reinicia el contenedor de OrionXn."""
        if ctx.author.id != int(
            config.ADMIN_USER_IDS[0] if isinstance(config.ADMIN_USER_IDS, list) else config.ADMIN_USER_IDS
        ):
            await ctx.send("⛔ Permiso denegado.")
            return
        await ctx.send("🔄 Reiniciando OrionXn en OCI...")
        await asyncio.sleep(1)
        await self.bot.close()
        os._exit(0)

    # ------------------------------------------------------------------
    # Ciclo de Vida
    # ------------------------------------------------------------------
    async def cog_load(self):
        if self.runner is not None:
            return

        self.runner = web.AppRunner(self.app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, API_HOST, API_PORT)
        await site.start()
        logger.info(f"🌐 [API Gateway Bidireccional] Escuchando en http://{API_HOST}:{API_PORT}")

    @commands.Cog.listener()
    async def on_ready(self):
        if self.runner is None:
            await self.cog_load()

    async def cog_unload(self):
        if self.portfolio_controller is not None:
            await self.portfolio_controller.shutdown()

        for ws in self.active_ws_clients.copy():
            await ws.close(code=1001, message=b"Server shutting down")
        self.active_ws_clients.clear()

        for ws in self.active_voice_ws_clients.copy():
            await ws.close(code=1001, message=b"Server shutting down")
        self.active_voice_ws_clients.clear()

        if self.runner:
            await self.runner.cleanup()
            self.runner = None
            logger.info("🌐 [API Gateway] Detenido.")


async def setup(bot: commands.Bot):
    await bot.add_cog(ApiGateway(bot))


ApiCog = ApiGateway
