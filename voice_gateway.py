"""
voice_gateway.py — Servidor WebSocket Unificado para Voz en Tiempo Real (Full-Duplex)
=====================================================================================
Puerto por defecto: 8765
Ruta WebSocket: /ws/voice

Permite a clientes externos (móvil PWA, apps desktop GPUI en Rust, scripts o navegadores)
conectarse directamente al motor de voz Full-Duplex de Orion sin pasar por Discord.

Seguridad:
  * Autenticación activada por defecto (VOICE_GATEWAY_AUTH=1) con DEADMAN_SECRET_KEY como token.
  * Fail-closed: sin token configurado el servidor no arranca; sin auth sólo arranca en loopback.
  * El token autenticado es el del Creador: la sesión corre con permission_level=0.

Protocolo de Comunicación:
1. Cliente ➔ Servidor:
   - Chunks binarios (PCM 16-bit, 16000 Hz, mono): voz del usuario (streaming continuo o PTT).
   - Mensajes JSON (objetos):
     - {"type": "ping"} -> responde pong
     - {"type": "interrupt"} -> descarta el audio pendiente y el resto del turno en curso del modelo
       (Gemini sigue generando ese turno en su lado: el gateway lo filtra hasta `turn_complete`)
     - {"type": "config", "voice": "Fenrir"} -> aplica en la próxima reconexión de la sesión

2. Servidor ➔ Cliente (orden FIFO preservado):
   - Chunks binarios (PCM 16-bit, 24000 Hz, mono): audio del modelo en tiempo real.
   - Mensajes JSON:
     - {"type": "status", "state": "connected", ...}
     - {"type": "transcription", "speaker": "User" | "Orion", "text": "..."}
     - {"type": "interrupted"} -> Notificación para vaciar buffer de reproducción del cliente
     - {"type": "tool_call", "name": "...", "args": {...}, "result": {...}}
     - {"type": "turn_complete"}
     - {"type": "pong", "timestamp": float}
"""

import asyncio
import contextlib
import hmac
import inspect
import json
import logging
import os
import signal
import sys
import time
from collections import deque
from typing import Any, Callable, Optional, Set
from urllib.parse import parse_qs, urlparse

import websockets
from websockets.asyncio.server import Server, ServerConnection

import config
from voice_engine.gemini_live_bridge import GenericLiveSession

logger = logging.getLogger("OrionVoice.Gateway")
if not logger.handlers:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] [VoiceGateway] %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

DEFAULT_HOST = os.getenv("VOICE_GATEWAY_HOST", "0.0.0.0")
DEFAULT_PORT = int(os.getenv("VOICE_GATEWAY_PORT", "8765"))
AUTH_REQUIRED = os.getenv("VOICE_GATEWAY_AUTH", "1").lower() in ("1", "true", "yes")
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")

# Audio pendiente de enviar por cliente: 10 s de PCM 24 kHz mono. Al superarlo se descarta lo más viejo.
MAX_AUDIO_BUFFER_BYTES = 24000 * 2 * 10
# Eventos JSON pendientes por cliente. Nunca se descartan: si se acumulan tantos, el cliente no lee y se cierra.
MAX_PENDING_CONTROL = 256

# Declaraciones de herramientas para Coding Harness vía Gemini Live
VOICE_CODING_DECLARATIONS = [
    {
        "name": "start_coding_job",
        "description": "Start an asynchronous autonomous coding job in an isolated worktree.",
        "parameters": {
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "Clear goal for the coding job."},
                "backend": {
                    "type": "string",
                    "enum": ["native", "claude_code", "opencode", "pi"],
                    "description": "Execution backend.",
                },
                "auto_commit": {"type": "boolean", "description": "Whether to auto-commit verified changes."},
            },
            "required": ["goal"],
        },
    },
    {
        "name": "get_coding_job_status",
        "description": "Get current status, iterations, and summary of a coding job.",
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job ID string."},
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "abort_coding_job",
        "description": "Request abort/cancellation of an active coding job.",
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job ID string to cancel."},
            },
            "required": ["job_id"],
        },
    },
]


def _redact_data(obj: Any) -> Any:
    """Scrub sensitive secrets from strings, dictionaries, lists, and tuples."""
    try:
        from coding_harness.safety import redact_secrets
    except Exception:
        return obj

    if isinstance(obj, str):
        return redact_secrets(obj)
    if isinstance(obj, dict):
        return {k: _redact_data(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact_data(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(_redact_data(v) for v in obj)
    return obj


async def _call_coding_api(
    name: str,
    args: dict[str, Any],
    *,
    permission_level: int = 0,
    api_client: Optional[Any] = None,
) -> dict[str, Any]:
    """Execute coding tool via HTTP REST to cogs.api (:5050) or fall back to coding_harness local adapters."""
    api_base = os.getenv("ORION_API_URL", "http://127.0.0.1:5050").rstrip("/")
    auth_token = (
        os.getenv("DEADMAN_SECRET_KEY")
        or getattr(config, "DEADMAN_SECRET_KEY", "")
        or os.getenv("ORION_SECRET_KEY", "")
    )
    headers = {"Authorization": f"Bearer {auth_token}", "Content-Type": "application/json"}

    if name == "start_coding_job":
        goal = str(args.get("goal") or "").strip()
        if not goal:
            return {"ok": False, "error": "El parámetro 'goal' es requerido."}
        payload = {
            "goal": goal,
            "backend": args.get("backend", "native"),
            "auto_commit": bool(args.get("auto_commit", False)),
        }
        if api_client is not None:
            try:
                async with api_client.post(f"{api_base}/api/coding/jobs", json=payload, headers=headers) as resp:
                    return await resp.json()
            except Exception as exc:
                logger.warning(f"Error llamando API REST start_coding_job: {exc}")

        # Intentar llamada HTTP efímera o fallback a tools_adapter local
        try:
            import aiohttp

            timeout = aiohttp.ClientTimeout(total=3.0)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(f"{api_base}/api/coding/jobs", json=payload, headers=headers) as resp:
                    return await resp.json()
        except Exception:
            try:
                from coding_harness.tools_adapter import tool_start_coding_job

                raw = await tool_start_coding_job(
                    goal=goal,
                    backend=payload["backend"],
                    auto_commit=payload["auto_commit"],
                    permission_level=permission_level,
                )
                return json.loads(raw)
            except Exception as e:
                return {"ok": False, "error": f"Error iniciando trabajo de código: {e}"}

    elif name == "get_coding_job_status":
        job_id = str(args.get("job_id") or "").strip()
        if not job_id:
            return {"ok": False, "error": "El parámetro 'job_id' es requerido."}

        if api_client is not None:
            try:
                async with api_client.get(f"{api_base}/api/coding/jobs/{job_id}", headers=headers) as resp:
                    return await resp.json()
            except Exception as exc:
                logger.warning(f"Error llamando API REST get_coding_job_status: {exc}")

        try:
            from coding_harness.tools_adapter import tool_get_coding_job_status

            raw = await tool_get_coding_job_status(job_id=job_id, permission_level=permission_level)
            return json.loads(raw)
        except Exception:
            try:
                import aiohttp

                timeout = aiohttp.ClientTimeout(total=3.0)
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.get(f"{api_base}/api/coding/jobs/{job_id}", headers=headers) as resp:
                        return await resp.json()
            except Exception as e:
                return {"ok": False, "error": f"Error consultando estado de trabajo: {e}"}

    elif name == "abort_coding_job":
        job_id = str(args.get("job_id") or "").strip()
        if not job_id:
            return {"ok": False, "error": "El parámetro 'job_id' es requerido."}

        if api_client is not None:
            try:
                async with api_client.post(f"{api_base}/api/coding/jobs/{job_id}/abort", headers=headers) as resp:
                    return await resp.json()
            except Exception as exc:
                logger.warning(f"Error llamando API REST abort_coding_job: {exc}")

        try:
            import aiohttp

            timeout = aiohttp.ClientTimeout(total=3.0)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(f"{api_base}/api/coding/jobs/{job_id}/abort", headers=headers) as resp:
                    return await resp.json()
        except Exception:
            try:
                from coding_harness.tools_adapter import tool_abort_coding_job

                raw = await tool_abort_coding_job(job_id=job_id, permission_level=permission_level)
                return json.loads(raw)
            except Exception as e:
                return {"ok": False, "error": f"Error abortando trabajo de código: {e}"}

    return {"ok": False, "error": f"Herramienta desconocida: {name}"}


async def dispatch_voice_coding_tool(
    name: str,
    args: Optional[dict[str, Any]] = None,
    *,
    permission_level: int,
    api_client: Optional[Any] = None,
) -> dict[str, Any]:
    """Despacha llamadas a herramientas de codificación por voz restringidas estrictamente a Nivel 0 (Nero)."""
    if not isinstance(permission_level, int) or isinstance(permission_level, bool) or permission_level != 0:
        return {"ok": False, "error": "ACCESO DENEGADO: Requiere nivel 0 (Nero)"}

    call_args = args if isinstance(args, dict) else {}

    try:
        kwargs: dict[str, Any] = {"permission_level": permission_level}
        sig = inspect.signature(_call_coding_api)
        if "api_client" in sig.parameters:
            kwargs["api_client"] = api_client
        raw_result = await _call_coding_api(name, call_args, **kwargs)
    except Exception as exc:
        raw_result = {"ok": False, "error": str(exc)}

    return _redact_data(raw_result)


class _ClientSender:
    """Cola de salida FIFO de un cliente.

    El audio es descartable (tope en bytes, se tira lo más viejo); los eventos de control no:
    perder un `interrupted` o `turn_complete` deja al cliente en otro estado que el servidor.
    """

    def __init__(self, websocket: Any, client_label: str):
        self._ws = websocket
        self._label = client_label
        self._items: deque = deque()
        self._audio_bytes = 0
        self._control_count = 0
        self._wakeup = asyncio.Event()
        self.overflowed = False
        self.audio_gated = False  # True tras un `interrupt` del cliente, hasta el próximo turno

    def send_control(self, payload: str):
        if self.overflowed:
            return
        if self._control_count >= MAX_PENDING_CONTROL:
            logger.warning(f"Cliente {self._label} no consume eventos ({MAX_PENDING_CONTROL} pendientes). Se cierra.")
            self.overflowed = True
            self._wakeup.set()
            return
        self._items.append(payload)
        self._control_count += 1
        self._wakeup.set()

    def send_audio(self, pcm: bytes):
        if self.audio_gated or self.overflowed or not pcm:
            return
        self._items.append(pcm)
        self._audio_bytes += len(pcm)
        if self._audio_bytes > MAX_AUDIO_BUFFER_BYTES:
            self._drop_oldest_audio()
        self._wakeup.set()

    def _drop_oldest_audio(self):
        dropped = 0
        kept: deque = deque()
        for item in self._items:
            if isinstance(item, bytes) and self._audio_bytes > MAX_AUDIO_BUFFER_BYTES:
                self._audio_bytes -= len(item)
                dropped += len(item)
            else:
                kept.append(item)
        self._items = kept
        logger.debug(f"Cliente {self._label} lento: descartados {dropped} bytes de audio viejo.")

    def flush_audio(self):
        self._items = deque(item for item in self._items if not isinstance(item, bytes))
        self._audio_bytes = 0

    async def run(self):
        """Envía en orden hasta que el socket falle o el cliente se declare saturado."""
        while True:
            await self._wakeup.wait()
            self._wakeup.clear()
            while self._items and not self.overflowed:
                item = self._items.popleft()
                if isinstance(item, bytes):
                    self._audio_bytes -= len(item)
                else:
                    self._control_count -= 1
                await self._ws.send(item)
            if self.overflowed:
                await self._ws.close(1008, "Client too slow")
                return


class VoiceGatewayServer:
    """Servidor WebSocket autónomo para streaming de audio Full-Duplex."""

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        auth_token: Optional[str] = None,
        auth_required: bool = AUTH_REQUIRED,
        session_factory: Optional[Callable[..., GenericLiveSession]] = None,
    ):
        self.host = host
        self.port = port
        self.auth_token = auth_token or getattr(config, "DEADMAN_SECRET_KEY", None)
        self.auth_required = auth_required
        self.session_factory = session_factory or (lambda **kw: GenericLiveSession(**kw))
        self._server: Optional[Server] = None
        self._active_connections: Set[ServerConnection] = set()
        self._is_running = False

    def _check_secure_config(self):
        """Fail-closed: no exponer una sesión Live (API key + tools de nivel Creador) sin autenticación."""
        if self.auth_required and not self.auth_token:
            raise RuntimeError("Voice Gateway: auth activada pero sin token (DEADMAN_SECRET_KEY vacío). No se inicia.")
        if not self.auth_required and self.host not in LOOPBACK_HOSTS:
            raise RuntimeError(
                f"Voice Gateway: auth desactivada sólo se permite en loopback, no en {self.host!r}. No se inicia."
            )

    def _token_matches(self, candidate: Optional[str]) -> bool:
        return bool(candidate) and hmac.compare_digest(candidate.encode(), self.auth_token.encode())

    def _is_authorized(self, websocket: ServerConnection) -> bool:
        """Valida token en URL query (?token=...) o header Authorization."""
        if not self.auth_required:
            return True
        if not self.auth_token:
            return False

        req = getattr(websocket, "request", None)
        if not req:
            return False

        # 1. Validar por query param
        qs = parse_qs(urlparse(req.path).query)
        if self._token_matches(qs.get("token", [None])[0]):
            return True

        # 2. Validar por header Authorization: Bearer <token>
        auth_header = getattr(req, "headers", {}).get("Authorization", "")
        if auth_header.startswith("Bearer "):
            return self._token_matches(auth_header.split(" ", 1)[1].strip())

        return False

    async def _client_handler(self, websocket: ServerConnection):
        """Maneja la conexión y ciclo de vida de un cliente WebSocket."""
        client_ip = getattr(websocket, "remote_address", "unknown")
        # Sólo la ruta: el query string puede traer el token y los logs terminan en Dozzle.
        req_path = urlparse(getattr(getattr(websocket, "request", None), "path", "/ws/voice")).path
        logger.info(f"🔌 Nueva conexión desde {client_ip} [ruta: {req_path}]")

        if not self._is_authorized(websocket):
            logger.warning(f"⛔ Conexión rechazada (token no autorizado): {client_ip}")
            await websocket.close(4001, "Unauthorized")
            return

        self._active_connections.add(websocket)
        sender = _ClientSender(websocket, client_label=str(client_ip))
        sender_task = asyncio.create_task(sender.run(), name=f"ws-sender-{client_ip}")

        def on_audio_out(pcm_24k: bytes):
            # Enviar audio binario directo para latencia ultra-baja
            sender.send_audio(pcm_24k)

        def on_transcription(speaker: str, text: str):
            sender.send_control(json.dumps({"type": "transcription", "speaker": speaker, "text": text}))

        def on_interrupted():
            # Gemini truncó su turno: lo pendiente ya no vale y lo que venga es la respuesta nueva.
            sender.flush_audio()
            sender.audio_gated = False
            sender.send_control(json.dumps({"type": "interrupted"}))

        def on_tool_call(func_name: str, args: dict, result: Any):
            safe_args = _redact_data(args) if isinstance(args, dict | list | tuple | str) else args
            safe_result = _redact_data(result) if isinstance(result, dict | list | tuple | str) else result
            sender.send_control(
                json.dumps(
                    {"type": "tool_call", "name": func_name, "args": safe_args, "result": safe_result},
                    default=str,
                )
            )

        def on_turn_complete():
            sender.audio_gated = False
            sender.send_control(json.dumps({"type": "turn_complete"}))

        def on_client_interrupt():
            # No hay API para cancelar la generación con VAD automático: se filtra el resto del turno.
            sender.flush_audio()
            sender.audio_gated = True
            sender.send_control(json.dumps({"type": "interrupted"}))

        # default_decls, default_handlers de Gemini Live
        try:
            from voice_engine.gemini_live_bridge import get_default_tools

            default_decls, default_handlers = get_default_tools()
        except Exception:
            default_decls, default_handlers = [], {}

        # Handlers asíncronos para herramientas de coding harness (Nivel 0)
        async def _handle_start_coding_job(**kw):
            return await dispatch_voice_coding_tool("start_coding_job", kw, permission_level=0)

        async def _handle_get_coding_job_status(**kw):
            return await dispatch_voice_coding_tool("get_coding_job_status", kw, permission_level=0)

        async def _handle_abort_coding_job(**kw):
            return await dispatch_voice_coding_tool("abort_coding_job", kw, permission_level=0)

        # Registrar herramientas de coding para sesiones autenticadas (Nivel 0)
        session_tools = list(default_decls) + list(VOICE_CODING_DECLARATIONS)
        session_tool_handlers = {
            **default_handlers,
            "start_coding_job": _handle_start_coding_job,
            "get_coding_job_status": _handle_get_coding_job_status,
            "abort_coding_job": _handle_abort_coding_job,
        }

        # Instanciar sesión Live desacoplada
        session_kwargs = {
            "on_audio_out": on_audio_out,
            "on_transcription": on_transcription,
            "on_interrupted": on_interrupted,
            "on_tool_call": on_tool_call,
            "on_turn_complete": on_turn_complete,
            "permission_level": 0,  # autenticado con el secreto del Creador
            "tools": session_tools,
            "tool_handlers": session_tool_handlers,
        }
        try:
            sig = inspect.signature(self.session_factory)
            has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
            if not has_var_kw:
                session_kwargs = {k: v for k, v in session_kwargs.items() if k in sig.parameters}
        except (ValueError, TypeError):
            pass

        session = self.session_factory(**session_kwargs)

        try:
            session.start()
            sender.send_control(
                json.dumps(
                    {
                        "type": "status",
                        "state": "connected",
                        "model": str(getattr(session, "model", "gemini-3.8-live")),
                        "voice": str(getattr(session, "voice_name", "Fenrir")),
                        "sample_rate_in": 16000,
                        "sample_rate_out": 24000,
                    },
                    default=str,
                )
            )
            logger.info(f"🎙️ [Voice Gateway] Sesión Live activa para {client_ip}")

            async for message in websocket:
                if isinstance(message, bytes):
                    # Ingesta de audio PCM 16kHz mono del micrófono del cliente
                    session.push_raw_audio(message)
                    continue
                try:
                    data = json.loads(message)
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue
                mtype = data.get("type")
                if mtype == "ping":
                    sender.send_control(json.dumps({"type": "pong", "timestamp": time.time()}))
                elif mtype == "interrupt":
                    on_client_interrupt()
                elif mtype == "config" and "voice" in data:
                    new_voice = data["voice"]
                    if hasattr(session, "hotreload_voice"):
                        session.hotreload_voice(new_voice)
                    elif hasattr(session, "voice_name"):
                        session.voice_name = new_voice
                    sender.send_control(json.dumps({"type": "status", "state": "voice_updated", "voice": new_voice}))
                    logger.info(f"Voz recargada en caliente a {new_voice}")
        except websockets.exceptions.ConnectionClosed as e:
            logger.info(f"🔌 Cliente {client_ip} cerró conexión ({e.rcvd.code if e.rcvd else 'sin código'})")
        except Exception as e:
            logger.error(f"Error en sesión WebSocket con {client_ip}: {e}")
        finally:
            self._active_connections.discard(websocket)
            session.stop()
            sender_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await sender_task
            logger.info(f"🛑 Sesión cerrada para cliente {client_ip}")

    async def start(self):
        """Inicia el servidor WebSocket."""
        if self._is_running:
            return
        self._check_secure_config()
        self._is_running = True
        logger.info(f"🚀 Iniciando Voice Gateway en ws://{self.host}:{self.port}/ws/voice ...")
        self._server = await websockets.serve(
            self._client_handler,
            self.host,
            self.port,
            ping_interval=20,
            ping_timeout=20,
            max_size=2 * 1024 * 1024,
        )
        logger.info(f"✅ Voice Gateway escuchando en el puerto {self.port}.")

    async def stop(self):
        """Detiene el servidor WebSocket y desconecta clientes."""
        self._is_running = False
        if self._active_connections:
            logger.info(f"Cerrando {len(self._active_connections)} conexiones activas...")
            for ws in list(self._active_connections):
                with contextlib.suppress(Exception):
                    await ws.close(1001, "Server shutdown")
            self._active_connections.clear()

        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
            logger.info("🛑 Voice Gateway detenido.")

    async def serve_forever(self):
        """Ejecuta el servidor indefinidamente hasta recibir cancelación."""
        await self.start()
        stop_event = asyncio.Event()

        def _on_signal():
            stop_event.set()

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, _on_signal)

        try:
            await stop_event.wait()
        finally:
            await self.stop()


async def main():
    server = VoiceGatewayServer()
    with contextlib.suppress(KeyboardInterrupt, asyncio.CancelledError):
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
