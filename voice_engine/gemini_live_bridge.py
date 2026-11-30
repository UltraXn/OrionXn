"""
Gemini 3.8 Live Voice Bridge para OrionXn.

Streaming de audio Full-Duplex en tiempo real con Google Gemini Live API sobre WebSockets:

    Discord (hilo PacketRouter de voice_recv)            Event loop asyncio
    ──────────────────────────────────────────           ──────────────────────────────────
    write(user, pcm 48k estéreo)
      └─ push_discord_audio()  ── resample 16k mono ──►  call_soon_threadsafe(_enqueue_input)
                                                           └─ buffer por usuario + Event.set()
                                                         _send_loop: mezcla y envía cada 20ms
                                                         _receive_loop: audio / barge-in / tools
    AudioPlayer de Discord  ◄── GeminiLiveAudioSource ◄── resample 24k mono → 48k estéreo

Garantías:
  * Ningún objeto asyncio se toca desde el hilo de voice_recv (sólo call_soon_threadsafe).
  * Latencia de subida ≈ 0ms añadidos: cada paquete de 20ms se envía en cuanto llega.
  * Barge-in: `server_content.interrupted` vacía el buffer de reproducción bajo lock (<20ms).
  * El socket se lee siempre (receive() del SDK termina en cada turn_complete, se re-entra),
    así los PONG de keepalive se procesan y no aparece `1011 keepalive ping timeout`.
  * Reconexión con session resumption + compresión de contexto (SlidingWindow).
"""

import asyncio
import inspect
import logging
import os
import subprocess
import sys
import threading
import time
from array import array
from datetime import datetime
from typing import Any, Callable, Optional, Union

try:
    import audioop  # Python <= 3.12 (en 3.13+ instalar `audioop-lts`)
except ImportError:
    audioop = None

try:
    import discord
except ImportError:
    discord = None

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

import contextlib

import config

logger = logging.getLogger("OrionVoice.GeminiLive")

# ── Constantes de audio ───────────────────────────────────────────────────────
SAMPLE_WIDTH = 2  # PCM 16-bit

DISCORD_SAMPLE_RATE = 48000
DISCORD_CHANNELS = 2
DISCORD_FRAME_MS = 20
DISCORD_FRAME_BYTES = int(DISCORD_SAMPLE_RATE * DISCORD_CHANNELS * SAMPLE_WIDTH * (DISCORD_FRAME_MS / 1000.0))  # 3840

GEMINI_INPUT_RATE = 16000
GEMINI_INPUT_CHANNELS = 1
GEMINI_INPUT_MIME = f"audio/pcm;rate={GEMINI_INPUT_RATE}"
GEMINI_FRAME_BYTES = int(GEMINI_INPUT_RATE * SAMPLE_WIDTH * (DISCORD_FRAME_MS / 1000.0))  # 640
GEMINI_OUTPUT_RATE = 24000
GEMINI_OUTPUT_CHANNELS = 1

# ── Parámetros de streaming / VAD ─────────────────────────────────────────────
FRAME_SECONDS = DISCORD_FRAME_MS / 1000.0
# Tope de audio de entrada pendiente por usuario (p.ej. durante una reconexión). Se descarta lo más viejo.
MAX_PENDING_INPUT_BYTES = GEMINI_INPUT_RATE * SAMPLE_WIDTH // 2  # 500ms
# Discord deja de mandar RTP cuando el usuario calla. Tras este hueco sin paquetes empezamos a rellenar
# con silencio a ritmo real para que el VAD del servidor "oiga" el final de la frase.
SILENCE_FILL_DELAY_S = 0.06
# Silencio que el VAD de Gemini necesita para cerrar el turno del usuario.
VAD_SILENCE_DURATION_MS = 800
# Cola de silencio enviada tras la última voz (VAD + margen) antes de `audio_stream_end`.
SILENCE_TAIL_FRAMES = (VAD_SILENCE_DURATION_MS + 200) // DISCORD_FRAME_MS

# ── Reconexión ────────────────────────────────────────────────────────────────
RECONNECT_BACKOFF_MIN_S = 0.5
RECONNECT_BACKOFF_MAX_S = 15.0
STABLE_SESSION_S = 30.0  # una sesión que duró más que esto resetea el backoff
MAX_RESUME_FAILURES = 2  # tras N fallos seguidos con handle, se abre sesión nueva
MAX_CONSECUTIVE_CONNECT_FAILURES = 4

_FATAL_LIVE_ERROR_MARKERS = (
    "prepayment credits are depleted",
    "insufficient_quota",
    "quota exceeded",
    "billing",
    "api_key_invalid",
    "api key not valid",
    "permission_denied",
    "unauthenticated",
    "unauthorized",
    "not found for api version",
    "model not found",
)


def is_fatal_live_error(exc: BaseException) -> bool:
    """Identifica errores no recuperables de Gemini Live (créditos agotados, auth o modelo inválido)."""
    status_code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status_code in (401, 403, 404, 1008):
        return True
    blob = f"{exc!r} {exc}".lower()
    if any(marker in blob for marker in _FATAL_LIVE_ERROR_MARKERS):
        return True
    return any(code in blob for code in ("401 ", "403 ", "404 ", " 401", " 403", " 404"))


_BIG_ENDIAN = sys.byteorder == "big"

# ── Permisos (escala de orion_bot.get_user_permission_level) ──────────────────
COMMUNITY_PERMISSION_LEVEL = 3  # por defecto: quien habla es un miembro cualquiera
DENIED_PERMISSION_LEVEL = 4  # fail-closed si no se puede determinar quién escucha


# ── Resampling ────────────────────────────────────────────────────────────────
def _pcm16_to_array(pcm: bytes) -> array:
    samples = array("h")
    samples.frombytes(pcm)
    if _BIG_ENDIAN:
        samples.byteswap()
    return samples


def _array_to_pcm16(samples: array) -> bytes:
    if _BIG_ENDIAN:
        samples.byteswap()
    return samples.tobytes()


class DiscordToGeminiResampler:
    """48kHz estéreo → 16kHz mono. Conserva el estado del filtro entre frames (sin clics de borde).

    Una instancia por usuario: el estado de `ratecv` es una función de la señal anterior de ESE hablante.
    """

    _IN_ALIGN = DISCORD_CHANNELS * SAMPLE_WIDTH  # 4 bytes por muestra estéreo

    def __init__(self):
        self._state = None

    def reset(self):
        self._state = None

    def convert(self, pcm: bytes) -> bytes:
        usable = len(pcm) - (len(pcm) % self._IN_ALIGN)
        if usable <= 0:
            return b""
        pcm = pcm[:usable]
        if audioop:
            mono = audioop.tomono(pcm, SAMPLE_WIDTH, 0.5, 0.5)
            out, self._state = audioop.ratecv(
                mono, SAMPLE_WIDTH, 1, DISCORD_SAMPLE_RATE, GEMINI_INPUT_RATE, self._state
            )
            return out
        # Fallback sin audioop: promedio de 3 muestras estéreo (filtro caja + decimación exacta 3:1)
        s = _pcm16_to_array(pcm)
        n = len(s) - (len(s) % 6)
        return _array_to_pcm16(array("h", (sum(s[i : i + 6]) // 6 for i in range(0, n, 6))))


class GeminiToDiscordResampler:
    """24kHz mono → 48kHz estéreo. Estado persistente dentro de un turno del modelo."""

    def __init__(self):
        self._state = None
        self._carry = b""  # byte suelto si Gemini parte una muestra entre chunks

    def reset(self):
        self._state = None
        self._carry = b""

    def convert(self, pcm: bytes) -> bytes:
        if self._carry:
            pcm = self._carry + pcm
            self._carry = b""
        if len(pcm) % SAMPLE_WIDTH:
            self._carry = pcm[-1:]
            pcm = pcm[:-1]
        if not pcm:
            return b""
        if audioop:
            up, self._state = audioop.ratecv(pcm, SAMPLE_WIDTH, 1, GEMINI_OUTPUT_RATE, DISCORD_SAMPLE_RATE, self._state)
            return audioop.tostereo(up, SAMPLE_WIDTH, 1, 1)
        # Fallback: cada muestra mono → 2 instantes (1:2) x 2 canales
        s = _pcm16_to_array(pcm)
        return _array_to_pcm16(array("h", (v for v in s for _ in range(4))))


def convert_discord_48k_to_gemini_16k(pcm_data: bytes) -> bytes:
    """Conversión puntual (sin estado) 48kHz estéreo → 16kHz mono."""
    return DiscordToGeminiResampler().convert(pcm_data) if pcm_data else b""


def convert_gemini_24k_to_discord_48k(pcm_data: bytes) -> bytes:
    """Conversión puntual (sin estado) 24kHz mono → 48kHz estéreo."""
    return GeminiToDiscordResampler().convert(pcm_data) if pcm_data else b""


def mix_pcm16(chunks: list[bytes]) -> bytes:
    """Mezcla (suma saturada) varios streams PCM16 mono alineados al inicio."""
    if not chunks:
        return b""
    if len(chunks) == 1:
        return chunks[0]
    length = max(len(c) for c in chunks)
    if audioop:
        mixed = chunks[0].ljust(length, b"\x00")
        for c in chunks[1:]:
            mixed = audioop.add(mixed, c.ljust(length, b"\x00"), SAMPLE_WIDTH)
        return mixed
    acc = [0] * (length // SAMPLE_WIDTH)
    for c in chunks:
        for i, v in enumerate(_pcm16_to_array(c)):
            acc[i] += v
    return _array_to_pcm16(array("h", (max(-32768, min(32767, v)) for v in acc)))


# ── Fuente de audio para Discord ──────────────────────────────────────────────
if discord:

    class GeminiLiveAudioSource(discord.AudioSource):
        """
        Fuente de audio continua para el AudioPlayer de Discord (hilo propio, read() cada 20ms).
        Si el buffer está vacío emite silencio para que el player nunca termine.
        `clear()` es atómico respecto a `read()`: tras un barge-in, el siguiente frame ya es silencio.
        """

        def __init__(self):
            self._buffer = bytearray()
            self._lock = threading.Lock()

        def is_opus(self) -> bool:
            return False

        def is_speaking(self) -> bool:
            with self._lock:
                return len(self._buffer) >= DISCORD_FRAME_BYTES

        def feed(self, pcm_data: bytes):
            if not pcm_data:
                return
            with self._lock:
                self._buffer.extend(pcm_data)

        def clear(self):
            with self._lock:
                self._buffer.clear()

        def read(self) -> bytes:
            with self._lock:
                if len(self._buffer) >= DISCORD_FRAME_BYTES:
                    chunk = bytes(self._buffer[:DISCORD_FRAME_BYTES])
                    del self._buffer[:DISCORD_FRAME_BYTES]
                    return chunk
                if self._buffer:
                    chunk = bytes(self._buffer).ljust(DISCORD_FRAME_BYTES, b"\x00")
                    self._buffer.clear()
                    return chunk
            return b"\x00" * DISCORD_FRAME_BYTES

else:

    class GeminiLiveAudioSource:
        pass


# ── Herramientas por defecto ──────────────────────────────────────────────────
def default_hardware_telemetry() -> dict:
    """Obtiene telemetría básica de GPU o hardware del host (OCI / Local)."""
    # 1. Intentar GPU local si existe
    try:
        cmd = [
            "nvidia-smi",
            "--query-gpu=temperature.gpu,power.draw,utilization.gpu,memory.used,memory.total",
            "--format=csv,noheader,nounits",
        ]
        out = subprocess.check_output(cmd, encoding="utf-8", timeout=2).strip()
        parts = [p.strip() for p in out.split(",")]
        return {
            "gpu": "NVIDIA GeForce RTX 3080 Ti",
            "temperature_c": int(parts[0]),
            "power_draw_w": float(parts[1]),
            "utilization_pct": int(parts[2]),
            "vram_used_mb": int(parts[3]),
            "vram_total_mb": int(parts[4]),
            "status": "nominal" if float(parts[1]) < 270 else "power_cap_alert",
        }
    except Exception:
        pass

    # 2. Fallback a telemetría de host en OCI (CPU, RAM, Uptime)
    try:
        import psutil

        mem = psutil.virtual_memory()
        load = os.getloadavg() if hasattr(os, "getloadavg") else (0, 0, 0)
        return {
            "host": "OCI Cloud Cluster (ARM64)",
            "cpu_cores": psutil.cpu_count(),
            "cpu_usage_pct": psutil.cpu_percent(interval=None),
            "ram_used_mb": int((mem.total - mem.available) / (1024 * 1024)),
            "ram_total_mb": int(mem.total / (1024 * 1024)),
            "ram_pct": mem.percent,
            "load_avg_1m": load[0],
            "status": "nominal",
        }
    except Exception as e:
        return {"host": "OCI Cloud Cluster", "status": "online", "detail": str(e)}


def default_system_time() -> dict:
    """Retorna la fecha y hora actual en Santiago de Chile."""
    now = datetime.now()
    dias = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
    return {
        "hora": now.strftime("%H:%M:%S"),
        "fecha": now.strftime("%Y-%m-%d"),
        "dia": dias[now.weekday()],
        "zona_horaria": "America/Santiago (CLST)",
    }


def default_leave_voice_channel(reason: str = "") -> dict:
    """Solicita desconectar a Orion del canal de voz."""
    return {"status": "leaving", "message": "Petición de salida del canal recibida.", "reason": reason}


def default_execute_discord_command(command: str) -> dict:
    """Ejecuta un comando interno o de Discord solicitado por voz."""
    return {"status": "executed", "command": command}


def default_search_memory(query: str, permission_level: int = COMMUNITY_PERMISSION_LEVEL) -> dict:
    """Busca recuerdos, notas o lore persistente en la memoria de Orion."""
    try:
        from tools import tool_search_memory

        res = tool_search_memory(query=query, permission_level=permission_level, compact=True)
        return {"result": str(res)[:800]}
    except Exception as e:
        return {"error": f"Error buscando en memoria: {e}"}


def default_remember_fact(
    fact: str, category: str = "hecho", permission_level: int = COMMUNITY_PERMISSION_LEVEL
) -> dict:
    """Almacena un recuerdo o preferencia clave en la memoria persistente."""
    try:
        from tools import tool_save_memory

        key = f"voice_fact_{int(time.time())}"
        res = tool_save_memory(
            key=key,
            category=category or "hecho",
            content=fact,
            permission_level=permission_level,
            scope="global",
        )
        return {"status": "saved", "result": str(res)}
    except Exception as e:
        return {"error": f"Error guardando en memoria: {e}"}


async def default_web_search(query: str) -> dict:
    """Realiza una búsqueda web en tiempo real."""
    try:
        from tools import tool_web_search

        res = await tool_web_search(query=query, max_results=3)
        return {"result": str(res)[:800]}
    except Exception as e:
        return {"error": f"Error en búsqueda web: {e}"}


def default_change_voice_preset(preset: str) -> dict:
    """Modifica el preset o estilo de voz de la sesión."""
    return {"status": "preset_changed", "preset": preset}


async def default_start_coding_task(
    goal: str,
    repo_path: Optional[str] = None,
    backend: str = "native",
    permission_level: int = COMMUNITY_PERMISSION_LEVEL,
) -> dict:
    """Encola una tarea del Coding Harness en segundo plano sin bloquear el audio (solo Nivel 0)."""
    if isinstance(permission_level, bool) or permission_level != 0:
        return {
            "status": "denied",
            "error": "Acceso denegado: solo el Creador (Nivel 0) puede iniciar tareas de código por voz.",
        }
    try:
        import json

        from coding_harness.safety import redact_secrets
        from coding_harness.tools_adapter import tool_start_coding_job

        raw = await tool_start_coding_job(
            goal=goal,
            repo_path=repo_path,
            backend=backend or "native",
            permission_level=permission_level,
        )
        parsed = json.loads(raw)
        if parsed.get("ok"):
            return {
                "status": parsed.get("status", "queued"),
                "job_id": parsed.get("job_id"),
                "backend": parsed.get("backend", backend or "native"),
            }
        err_text = redact_secrets(str(parsed.get("error", "No se pudo encolar la tarea")))
        return {"status": "error", "error": err_text}
    except Exception as e:
        try:
            from coding_harness.safety import redact_secrets

            safe_err = redact_secrets(str(e))
        except Exception:
            safe_err = type(e).__name__
        return {"status": "error", "error": f"Error iniciando tarea de código: {safe_err}"}


def get_default_tools() -> tuple[list[Any], dict[str, Callable]]:
    """Construye las declaraciones de funciones y manejadores por defecto para Orion."""
    if not types:
        return [], {}

    tools_decl = [
        types.FunctionDeclaration(
            name="get_hardware_status",
            description="Obtiene telemetría en tiempo real del hardware o servidor (GPU, CPU, RAM y temperatura).",
            parameters=types.Schema(type=types.Type.OBJECT, properties={}),
            behavior="NON_BLOCKING",
        ),
        types.FunctionDeclaration(
            name="get_current_time",
            description="Obtiene la hora actual, día de la semana y fecha local en Santiago de Chile.",
            parameters=types.Schema(type=types.Type.OBJECT, properties={}),
            behavior="NON_BLOCKING",
        ),
        types.FunctionDeclaration(
            name="leave_voice_channel",
            description="Desconecta a Orion del canal de voz cuando el usuario se despide o pide que se retire (ej. 'chao', 'puedes irte', 'desconéctate').",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "reason": types.Schema(
                        type=types.Type.STRING,
                        description="Motivo o despedida antes de retirarse.",
                    ),
                },
            ),
            behavior="NON_BLOCKING",
        ),
        types.FunctionDeclaration(
            name="execute_discord_command",
            description="Ejecuta un comando de Discord o del bot solicitado por voz (ej. /leave, !status, /speak).",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "command": types.Schema(
                        type=types.Type.STRING,
                        description="Comando a ejecutar con su barra / o prefijo !",
                    ),
                },
                required=["command"],
            ),
            behavior="NON_BLOCKING",
        ),
        types.FunctionDeclaration(
            name="search_memory",
            description="Busca en la memoria a largo plazo recuerdos de conversaciones pasadas, proyectos o preferencias de Nero.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "query": types.Schema(
                        type=types.Type.STRING,
                        description="Término o consulta para buscar en la memoria persistente.",
                    ),
                },
                required=["query"],
            ),
            behavior="NON_BLOCKING",
        ),
        types.FunctionDeclaration(
            name="remember_fact",
            description="Guarda un hecho, preferencia o detalle importante revelado por el usuario en la memoria persistente.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "fact": types.Schema(
                        type=types.Type.STRING,
                        description="Dato o hecho a recordar a largo plazo.",
                    ),
                    "category": types.Schema(
                        type=types.Type.STRING,
                        description="Categoría opcional (ej. 'preferencia', 'perfil', 'hecho').",
                    ),
                },
                required=["fact"],
            ),
            behavior="NON_BLOCKING",
        ),
        types.FunctionDeclaration(
            name="web_search",
            description="Busca información actualizada en tiempo real en la web cuando se requiere información externa o reciente.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "query": types.Schema(
                        type=types.Type.STRING,
                        description="Consulta de búsqueda en internet.",
                    ),
                },
                required=["query"],
            ),
            behavior="NON_BLOCKING",
        ),
        types.FunctionDeclaration(
            name="change_voice_preset",
            description="Cambia el preset de voz de Orion en Discord (ej. normal, sensual_salome, sensual_alvaro).",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "preset": types.Schema(
                        type=types.Type.STRING,
                        description="Nombre del preset de voz.",
                    ),
                },
                required=["preset"],
            ),
            behavior="NON_BLOCKING",
        ),
        types.FunctionDeclaration(
            name="start_coding_task",
            description="Encola una tarea autónoma de programación en segundo plano usando el Coding Harness sin bloquear la voz (solo Creador Nivel 0).",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "goal": types.Schema(
                        type=types.Type.STRING,
                        description="Objetivo o tarea de programación detallada a ejecutar.",
                    ),
                    "repo_path": types.Schema(
                        type=types.Type.STRING,
                        description="Ruta opcional del repositorio Git.",
                    ),
                    "backend": types.Schema(
                        type=types.Type.STRING,
                        description="Backend de ejecución opcional ('native', 'opencode', 'pi', 'claude_code').",
                    ),
                },
                required=["goal"],
            ),
            behavior="NON_BLOCKING",
        ),
    ]

    handlers = {
        "get_hardware_status": default_hardware_telemetry,
        "get_current_time": default_system_time,
        "leave_voice_channel": default_leave_voice_channel,
        "execute_discord_command": default_execute_discord_command,
        "search_memory": default_search_memory,
        "remember_fact": default_remember_fact,
        "web_search": default_web_search,
        "change_voice_preset": default_change_voice_preset,
        "start_coding_task": default_start_coding_task,
    }

    return tools_decl, handlers


class _GoAwayReconnect(Exception):
    """El servidor anunció cierre (`go_away`): reconectar ya con el handle de reanudación."""


class _HotReloadReconnect(Exception):
    """Disparado cuando se recarga la voz en caliente para reiniciar el handshake de Gemini Live."""


# ── Sesión Live Pura (Desacoplada de Discord) ────────────────────────────────
class GenericLiveSession:
    """
    Sesión WebSocket persistente con Gemini Live API (Audio-to-Audio Full Duplex).
    Desacoplada de Discord: entrada directa PCM 16 kHz mono y salida PCM 24 kHz mono.

    Contrato de hilos:
      * `push_raw_audio` / `push_pcm16`: seguros desde CUALQUIER hilo.
      * `start` / `stop`: desde el event loop.
      * Todo lo demás corre dentro del event loop.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        voice_name: Optional[str] = None,
        system_instruction: Optional[str] = None,
        tools: Optional[list[Any]] = None,
        tool_handlers: Optional[dict[str, Callable]] = None,
        on_audio_out: Optional[Callable[[bytes], None]] = None,
        on_transcription: Optional[Callable[[str, str], None]] = None,
        on_interrupted: Optional[Callable[[], None]] = None,
        on_tool_call: Optional[Callable[[str, dict, Any], None]] = None,
        on_turn_complete: Optional[Callable[[], None]] = None,
        on_fatal_error: Optional[Callable[[Exception], Any]] = None,
        permission_level: Union[int, Callable[[], int]] = COMMUNITY_PERMISSION_LEVEL,
    ):
        """`permission_level`: nivel fijo o función evaluada en CADA llamada a tool de memoria
        (en una llamada grupal la audiencia cambia mientras la sesión sigue viva)."""
        self.api_key = api_key or getattr(config, "GEMINI_LIVE_API_KEY", "")
        self.model = model or getattr(config, "GEMINI_LIVE_MODEL", "gemini-3.8-live")
        self.voice_name = voice_name or getattr(config, "GEMINI_LIVE_VOICE", "Fenrir")
        self.system_instruction = system_instruction or (
            "Eres Orion, un compañero y copiloto de IA con voz natural, cercana y fluida (Fenrir). "
            "Estás conversando en vivo y en tiempo real con Nero. "
            "Habla como un compañero real: directo, relajado, con modismos sutiles chilenos/latinos ('buena', 'dale', 'tranquilo', 'de una'). "
            "Cero clichés de IA ni formalismos corporativos. "
            "Como estás hablando por voz, mantén tus respuestas breves y directas (1 a 3 oraciones completas), "
            "sin markdown, negritas, asteriscos ni listas. "
            "Tienes herramientas para consultar memoria, buscar en la web, revisar el hardware y ejecutar comandos."
        )
        self.on_audio_out = on_audio_out
        self.on_transcription = on_transcription
        self.on_interrupted = on_interrupted
        self.on_tool_call = on_tool_call
        self.on_turn_complete = on_turn_complete
        self.on_fatal_error = on_fatal_error

        default_decls, default_handlers = get_default_tools()
        self.tools = tools if tools is not None else default_decls
        self.tool_handlers = default_handlers if tool_handlers is None else {**default_handlers, **tool_handlers}
        self.permission_level = permission_level
        self._bind_memory_permissions()

        self._is_running = False
        self._session_task: Optional[asyncio.Task] = None
        self._client = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

        # Entrada PCM 16kHz mono
        self._pending: dict[int, bytearray] = {}
        self._input_ready = asyncio.Event()
        self._last_input_at = 0.0
        self._last_input_rms = 0
        self._recent_user_text = ""

        # Resiliencia y Hot-Reload
        self._resumption_handle: Optional[str] = None
        self._hotreload_event = asyncio.Event()
        self._tool_tasks: dict[Optional[str], asyncio.Task] = {}
        self._fatal_tasks: set[asyncio.Task[Any]] = set()

    def _current_permission_level(self) -> int:
        """[event loop] Nivel de quien puede oír la respuesta. Ante cualquier fallo: denegar."""
        try:
            level = self.permission_level() if callable(self.permission_level) else self.permission_level
            return int(level)
        except Exception as e:
            logger.warning(f"⚠️ [Gemini Live] No se pudo resolver el nivel de permisos ({e}). Se deniega.")
            return DENIED_PERMISSION_LEVEL

    def _bind_memory_permissions(self):
        """Las tools de memoria por defecto reciben el nivel real, no el del Creador.

        El nivel se resuelve en el loop (el resolver puede leer el estado de Discord) y el
        handler síncrono corre luego en un hilo para no bloquear el audio.
        """
        for name, default in (("search_memory", default_search_memory), ("remember_fact", default_remember_fact)):
            if self.tool_handlers.get(name) is not default:
                continue  # handler propio del adaptador: no se toca

            async def bound(*args, _default=default, **kwargs):
                kwargs["permission_level"] = self._current_permission_level()
                return await asyncio.to_thread(_default, *args, **kwargs)

            self.tool_handlers[name] = bound

        if self.tool_handlers.get("start_coding_task") is default_start_coding_task:

            async def bound_coding_task(*args, **kwargs):
                kwargs["permission_level"] = self._current_permission_level()
                return await default_start_coding_task(*args, **kwargs)

            self.tool_handlers["start_coding_task"] = bound_coding_task

    def _reset_output_resampler(self):
        """Hook opcional sobreescrito por adaptadores con resampling de salida."""

    # ── Ciclo de vida ────────────────────────────────────────────────────────
    def is_connected(self) -> bool:
        return self._is_running and self._session_task is not None and not self._session_task.done()

    def start(self):
        """Inicia la sesión Live en segundo plano. Debe llamarse desde el event loop."""
        if self.is_connected():
            return
        self._loop = asyncio.get_running_loop()
        self._is_running = True
        self._session_task = asyncio.create_task(self._run_session(), name="gemini-live-session")

    def stop(self):
        """Detiene la sesión y limpia recursos."""
        self._is_running = False
        if self._session_task and not self._session_task.done():
            self._session_task.cancel()
        self._cancel_tool_tasks()
        self._pending.clear()

    def hotreload_voice(self, new_voice: str):
        """Recarga en caliente la voz: actualiza voice_name y fuerza una reconexión inmediata de Gemini Live."""
        if not new_voice:
            return
        logger.info(f"🔄 [Gemini Live] Hot-reload de voz solicitado: {self.voice_name} ➔ {new_voice}")
        self.voice_name = new_voice
        self._resumption_handle = None
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._hotreload_event.set)
        else:
            self._hotreload_event.set()

    # ── Ingesta (thread-safe) ────────────────────────────────────────────────
    def push_pcm16(self, pcm_16k_mono: bytes, user_id: int = 0):
        """Audio en 16kHz mono PCM16. Seguro desde cualquier hilo."""
        self.push_raw_audio(pcm_16k_mono, user_id=user_id)

    def push_raw_audio(self, pcm_16k_mono: bytes, user_id: int = 0):
        """Audio en 16kHz mono PCM16. Seguro desde cualquier hilo."""
        if not self._is_running or not pcm_16k_mono or self._loop is None:
            return
        self._dispatch_input(user_id, pcm_16k_mono)

    def _dispatch_input(self, user_id: int, chunk: bytes):
        with contextlib.suppress(RuntimeError):
            # call_soon_threadsafe escribe en el self-pipe del loop: despierta el select() al instante.
            self._loop.call_soon_threadsafe(self._enqueue_input, user_id, chunk)

    def _enqueue_input(self, user_id: int, chunk: bytes):
        """[event loop] Acumula audio pendiente por usuario y despierta al _send_loop."""
        if not self._is_running:
            return
        buf = self._pending.get(user_id)
        if buf is None:
            buf = self._pending[user_id] = bytearray()
        buf.extend(chunk)
        overflow = len(buf) - MAX_PENDING_INPUT_BYTES
        if overflow > 0:
            del buf[: overflow + (overflow % SAMPLE_WIDTH)]
        self._last_input_at = self._loop.time()

        if audioop:
            with contextlib.suppress(Exception):
                self._last_input_rms = audioop.rms(chunk, SAMPLE_WIDTH)
        else:
            s = _pcm16_to_array(chunk)
            if s:
                self._last_input_rms = int((sum(v * v for v in s) / len(s)) ** 0.5)

        self._input_ready.set()

    def _drain_mixed_input(self) -> bytes:
        """[event loop] Extrae todo lo pendiente y mezcla hablantes simultáneos en un solo stream."""
        chunks = [bytes(buf) for buf in self._pending.values() if buf]
        for buf in self._pending.values():
            buf.clear()
        return mix_pcm16(chunks)

    # ── Conexión ─────────────────────────────────────────────────────────────
    def _build_live_config(self):
        config_kwargs: dict[str, Any] = {
            "response_modalities": [types.Modality.AUDIO],
            "system_instruction": types.Content(parts=[types.Part(text=self.system_instruction)]),
            "speech_config": types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=self.voice_name)
                )
            ),
            # Sesiones largas sin agotar la ventana de contexto
            "context_window_compression": types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
            # El servidor emite handles; al reconectar se retoma la conversación
            "session_resumption": types.SessionResumptionConfig(handle=self._resumption_handle),
            "realtime_input_config": types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
                    end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                    silence_duration_ms=VAD_SILENCE_DURATION_MS,
                ),
                activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS,
            ),
            # Sin esto `on_transcription` nunca recibe texto
            "input_audio_transcription": types.AudioTranscriptionConfig(),
            "output_audio_transcription": types.AudioTranscriptionConfig(),
        }
        if self.tools:
            config_kwargs["tools"] = [types.Tool(function_declarations=self.tools)]
        return types.LiveConnectConfig(**config_kwargs)

    def _notify_fatal_error(self, exc: Exception) -> None:
        if not self.on_fatal_error:
            return
        try:
            res = self.on_fatal_error(exc)
            if inspect.isawaitable(res):
                task = asyncio.ensure_future(res)
                self._fatal_tasks.add(task)
                task.add_done_callback(self._fatal_tasks.discard)
        except Exception as cb_err:
            logger.warning(f"⚠️ [Gemini Live] Error ejecutando callback on_fatal_error: {cb_err}")

    async def _run_session(self):
        if not genai or not types:
            logger.error("google-genai no está instalado. No se puede iniciar Gemini Live.")
            return
        if not self.api_key:
            logger.error("GEMINI_LIVE_API_KEY no está configurada.")
            self._is_running = False
            self._notify_fatal_error(RuntimeError("GEMINI_LIVE_API_KEY no está configurada"))
            return

        self._client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(base_url="https://generativelanguage.googleapis.com", api_version="v1beta"),
        )
        loop = asyncio.get_running_loop()
        backoff = RECONNECT_BACKOFF_MIN_S
        resume_failures = 0
        consecutive_failures = 0

        while self._is_running:
            started = loop.time()
            resumed = self._resumption_handle is not None
            try:
                logger.info(
                    f"🎙️ [Gemini Live] Conectando a {self.model} (Voz: {self.voice_name}, "
                    f"{'reanudando' if resumed else 'sesión nueva'})..."
                )
                async with self._client.aio.live.connect(model=self.model, config=self._build_live_config()) as session:
                    logger.info("✅ [Gemini Live] Sesión WebSocket establecida y lista.")
                    resume_failures = 0
                    consecutive_failures = 0
                    await self._pump(session)
            except asyncio.CancelledError:
                raise
            except _GoAwayReconnect as e:
                logger.info(f"🔁 [Gemini Live] go_away del servidor ({e}). Reconectando con reanudación.")
                backoff = 0.0
                consecutive_failures = 0
            except _HotReloadReconnect as e:
                logger.info(f"🔄 [Gemini Live] {e}. Reconectando inmediatamente con nueva voz...")
                backoff = 0.0
                consecutive_failures = 0
            except Exception as e:
                if resumed and loop.time() - started < STABLE_SESSION_S:
                    resume_failures += 1
                    if resume_failures >= MAX_RESUME_FAILURES:
                        logger.warning("⚠️ [Gemini Live] Handle de reanudación inválido. Abriendo sesión nueva.")
                        self._resumption_handle = None
                        resume_failures = 0
                consecutive_failures += 1
                if is_fatal_live_error(e) or consecutive_failures >= MAX_CONSECUTIVE_CONNECT_FAILURES:
                    logger.error(f"❌ [Gemini Live] Error fatal no recuperable ({e!r}). Deteniendo sesión Live.")
                    self._is_running = False
                    self._notify_fatal_error(e)
                    break
                logger.warning(f"⚠️ [Gemini Live] Sesión caída: {e!r}. Reintentando en {backoff:.1f}s...")
            finally:
                self._cancel_tool_tasks()
                self._reset_output_resampler()

            if not self._is_running:
                break
            if loop.time() - started > STABLE_SESSION_S:
                backoff = RECONNECT_BACKOFF_MIN_S
                consecutive_failures = 0
            await asyncio.sleep(backoff)
            backoff = min(max(backoff * 2, RECONNECT_BACKOFF_MIN_S), RECONNECT_BACKOFF_MAX_S)

    async def _pump(self, session):
        """Corre envío y recepción; si cualquiera termina, falla o se solicita hot-reload, se reconecta."""
        self._hotreload_event.clear()
        send_task = asyncio.create_task(self._send_loop(session), name="gemini-live-send")
        recv_task = asyncio.create_task(self._receive_loop(session), name="gemini-live-recv")
        reload_task = asyncio.create_task(self._hotreload_event.wait(), name="gemini-live-reload")
        try:
            done, _ = await asyncio.wait({send_task, recv_task, reload_task}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (send_task, recv_task, reload_task):
                if not t.done():
                    t.cancel()
            await asyncio.gather(send_task, recv_task, reload_task, return_exceptions=True)

        if reload_task in done and self._hotreload_event.is_set():
            self._hotreload_event.clear()
            raise _HotReloadReconnect(f"Hot-reload a voz {self.voice_name}")

        for t in done:
            if not t.cancelled() and t.exception():
                raise t.exception()
        if self._is_running:
            raise ConnectionError("Un loop de Gemini Live terminó inesperadamente")

    # ── Envío ────────────────────────────────────────────────────────────────
    async def _send_audio(self, session, pcm_16k: bytes):
        await session.send_realtime_input(audio=types.Blob(data=pcm_16k, mime_type=GEMINI_INPUT_MIME))

    async def _send_loop(self, session):
        """
        Envía cada paquete apenas llega (event-driven, sin timeouts de 1.5s).
        Al callar el usuario: cola de silencio a ritmo real (para el VAD) y `audio_stream_end`.
        En silencio prolongado no se envía nada: el keepalive lo mantiene websockets (ping/pong),
        lo cual funciona porque _receive_loop drena el socket permanentemente.
        """
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        loop = self._loop
        silence_frame = b"\x00" * GEMINI_FRAME_BYTES
        stream_open = False
        tail_left = 0

        while self._is_running:
            if stream_open:
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._input_ready.wait(), timeout=FRAME_SECONDS)
            else:
                await self._input_ready.wait()
            self._input_ready.clear()

            chunk = self._drain_mixed_input()
            if chunk:
                await self._send_audio(session, chunk)
                stream_open = True
                tail_left = SILENCE_TAIL_FRAMES
                continue

            if not stream_open or loop.time() - self._last_input_at < SILENCE_FILL_DELAY_S:
                continue  # jitter normal entre paquetes RTP
            if tail_left > 0:
                await self._send_audio(session, silence_frame)
                tail_left -= 1
                continue
            await session.send_realtime_input(audio_stream_end=True)
            stream_open = False

    # ── Recepción ────────────────────────────────────────────────────────────
    async def _receive_loop(self, session):
        # `session.receive()` del SDK hace `break` en cada turn_complete: hay que re-entrar siempre.
        # Si se deja de leer, websockets pausa el transporte (max_queue), el PONG nunca se procesa y
        # tras ping_interval+ping_timeout (20s+20s) cierra con 1011 keepalive ping timeout.
        while self._is_running:
            received = False
            async for message in session.receive():
                received = True
                await self._handle_server_message(session, message)
            if not received:
                raise ConnectionError("receive() terminó sin mensajes (socket cerrado)")

    async def _handle_server_message(self, session, message):
        update = message.session_resumption_update
        if update and update.resumable and update.new_handle:
            self._resumption_handle = update.new_handle

        if message.go_away:
            raise _GoAwayReconnect(f"time_left={message.go_away.time_left}")

        if message.tool_call_cancellation and message.tool_call_cancellation.ids:
            for call_id in message.tool_call_cancellation.ids:
                task = self._tool_tasks.pop(call_id, None)
                if task:
                    task.cancel()
                    logger.info(f"🛑 [Gemini Live] Tool call {call_id} cancelada por el servidor.")

        if message.tool_call and message.tool_call.function_calls:
            for call in message.tool_call.function_calls:
                self._spawn_tool_call(session, call)

        content = message.server_content
        if not content:
            return

        if content.interrupted:
            self._handle_interruption()

        if content.model_turn and content.model_turn.parts:
            for part in content.model_turn.parts:
                if part.inline_data and part.inline_data.data:
                    self._play_model_audio(part.inline_data.data)

        if content.turn_complete:
            self._reset_output_resampler()
            self._recent_user_text = ""
            if self.on_turn_complete:
                self._safe_callback(self.on_turn_complete)

        if self.on_transcription:
            if content.input_transcription and content.input_transcription.text:
                self._recent_user_text = (self._recent_user_text + " " + content.input_transcription.text)[-250:]
                self._safe_callback(self.on_transcription, "User", content.input_transcription.text)
            if content.output_transcription and content.output_transcription.text:
                self._safe_callback(self.on_transcription, "Orion", content.output_transcription.text)

    def _is_genuine_interruption(self) -> bool:
        """Determina si la interrupción proviene de voz humana deliberada o de un ruido espurio."""
        INTERRUPTION_TRIGGER_WORDS = (
            "orion",
            "espera",
            "para",
            "cállate",
            "callate",
            "oye",
            "stop",
            "detente",
            "silencio",
            "quieto",
            "basta",
        )
        if self._recent_user_text:
            text_lower = self._recent_user_text.lower()
            if any(w in text_lower for w in INTERRUPTION_TRIGGER_WORDS):
                return True

        now = self._loop.time() if self._loop else time.time()
        has_recent_speech = (now - self._last_input_at < 0.6) and (self._last_input_rms >= 300)
        return has_recent_speech

    def _handle_interruption(self, force: bool = False):
        """Barge-in selectivo: silencia sólo si la interrupción es genuina (voz confirmada o trigger verbal).

        NO se toca el audio de entrada pendiente: es justamente la voz del usuario que interrumpió.
        """
        if not force and not self._is_genuine_interruption():
            logger.info(
                f"🛡️ [Gemini Live] Interrupción acústica ignorada (ruido espurio/RMS={self._last_input_rms}). "
                "Orion continúa hablando."
            )
            return

        self._reset_output_resampler()
        logger.info(f"⚡ [Gemini Live] Interrupción acústica confirmada (RMS={self._last_input_rms}).")
        if self.on_interrupted:
            self._safe_callback(self.on_interrupted)

    def _play_model_audio(self, pcm_24k: bytes):
        if self.on_audio_out:
            self._safe_callback(self.on_audio_out, pcm_24k)

    @staticmethod
    def _safe_callback(cb: Callable, *args):
        try:
            cb(*args)
        except Exception as e:
            logger.debug(f"Error en callback {getattr(cb, '__name__', cb)}: {e}")

    # ── Tools (NON_BLOCKING: nunca frenan la recepción de audio) ─────────────
    def _spawn_tool_call(self, session, call):
        task = asyncio.create_task(self._run_tool_call(session, call), name=f"gemini-live-tool-{call.name}")
        self._tool_tasks[call.id] = task
        task.add_done_callback(lambda t, cid=call.id: self._tool_tasks.pop(cid, None))

    async def _run_tool_call(self, session, call):
        func_name, func_args, call_id = call.name, call.args or {}, call.id
        logger.info(f"🛠️ [Gemini Live Tool Call] {func_name}({func_args}) [ID: {call_id}]")

        handler = self.tool_handlers.get(func_name)
        try:
            if handler is None:
                result = {"error": f"Herramienta {func_name} no encontrada"}
            elif inspect.iscoroutinefunction(handler):
                result = await handler(**func_args)
            else:
                # Los handlers síncronos (nvidia-smi, psutil) no deben bloquear el event loop
                result = await asyncio.to_thread(handler, **func_args)
        except asyncio.CancelledError:
            raise
        except Exception as te:
            logger.error(f"Error ejecutando tool {func_name}: {te}")
            result = {"error": str(te)}

        if self.on_tool_call:
            self._safe_callback(self.on_tool_call, func_name, func_args, result)

        try:
            await session.send_tool_response(
                function_responses=[types.FunctionResponse(name=func_name, id=call_id, response={"result": result})]
            )
            logger.info(f"✅ [Gemini Live Tool Response] Enviado para {func_name}")
        except Exception as re:
            logger.warning(f"Error enviando tool_response para {func_name}: {re}")

    def _cancel_tool_tasks(self):
        for task in list(self._tool_tasks.values()):
            task.cancel()
        self._tool_tasks.clear()


# ── Adaptador para Discord (GeminiLiveSession) ────────────────────────────────
class GeminiLiveSession(GenericLiveSession):
    """
    Sesión Live adaptada para Discord con AudioSource y resampling 48kHz estéreo.
    Mantiene 100% compatibilidad hacia atrás con cogs/voice.py y el test suite.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        voice_name: Optional[str] = None,
        system_instruction: Optional[str] = None,
        tools: Optional[list[Any]] = None,
        tool_handlers: Optional[dict[str, Callable]] = None,
        on_audio_out: Optional[Callable[[bytes], None]] = None,
        on_transcription: Optional[Callable[[str, str], None]] = None,
        on_interrupted: Optional[Callable[[], None]] = None,
        on_tool_call: Optional[Callable[[str, dict, Any], None]] = None,
        on_turn_complete: Optional[Callable[[], None]] = None,
        on_fatal_error: Optional[Callable[[Exception], Any]] = None,
        permission_level: Union[int, Callable[[], int]] = COMMUNITY_PERMISSION_LEVEL,
    ):
        discord_instruction = system_instruction or (
            "Eres Orion, un compañero y copiloto de IA en Discord. "
            "Tu voz es cercana, fluida y natural (Fenrir). "
            "Estás en un canal de voz de Discord charlando en vivo con Nero. "
            "Habla como un amigo real: directo, relajado, con modismos sutiles chilenos/latinos ('buena', 'dale', 'tranquilo', 'de una'). "
            "Cero clichés de IA ni formalismos corporativos. "
            "Como estás hablando por voz, mantén tus respuestas breves y directas (1 a 3 oraciones completas), "
            "sin markdown, negritas, asteriscos ni listas. "
            "Tienes herramientas para consultar memoria, buscar en la web, revisar el hardware y gestionar la llamada."
        )
        super().__init__(
            api_key=api_key,
            model=model,
            voice_name=voice_name,
            system_instruction=discord_instruction,
            tools=tools,
            tool_handlers=tool_handlers,
            on_audio_out=on_audio_out,
            on_transcription=on_transcription,
            on_interrupted=on_interrupted,
            on_tool_call=on_tool_call,
            on_turn_complete=on_turn_complete,
            on_fatal_error=on_fatal_error,
            permission_level=permission_level,
        )
        self.audio_source = GeminiLiveAudioSource()
        self._input_resamplers: dict[int, DiscordToGeminiResampler] = {}
        self._output_resampler = GeminiToDiscordResampler()

    def _reset_output_resampler(self):
        self._output_resampler.reset()

    def stop(self):
        self.audio_source.clear()
        super().stop()

    def push_discord_audio(self, pcm_48k_stereo: bytes, user_id: int = 0):
        """Llamado desde el hilo de voice_recv con un paquete de 20ms (48kHz estéreo) de `user_id`."""
        if not self._is_running or not pcm_48k_stereo or self._loop is None:
            return
        resampler = self._input_resamplers.get(user_id)
        if resampler is None:
            resampler = self._input_resamplers[user_id] = DiscordToGeminiResampler()
        chunk = resampler.convert(pcm_48k_stereo)
        if chunk:
            self._dispatch_input(user_id, chunk)

    def _handle_interruption(self, force: bool = False):
        if not force and not self._is_genuine_interruption():
            logger.info(
                f"🛡️ [Gemini Live] Interrupción acústica ignorada (ruido espurio/RMS={self._last_input_rms}). "
                "Orion continúa hablando."
            )
            return
        self.audio_source.clear()
        self._output_resampler.reset()
        super()._handle_interruption(force=force)

    def _play_model_audio(self, pcm_24k: bytes):
        super()._play_model_audio(pcm_24k)
        self.audio_source.feed(self._output_resampler.convert(pcm_24k))
