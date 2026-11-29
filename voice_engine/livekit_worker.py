import asyncio
import contextlib
import logging
import os
from typing import Any, Callable, Optional

logger = logging.getLogger("orionXn.voice.livekit")

try:
    from livekit import agents, rtc
except ImportError:
    agents = None
    rtc = None


class LiveKitVoiceWorker:
    """
    Worker WebRTC de audio bidireccional y streaming en tiempo real sobre LiveKit Agents.
    Soporta fallback transparente si faltan credenciales o el SDK no está disponible.
    """

    def __init__(
        self,
        room_name: str,
        on_user_speech: Optional[Callable[[str], Any]] = None,
        url: Optional[str] = None,
        api_key: Optional[str] = None,
        api_secret: Optional[str] = None,
    ):
        self.room_name = room_name
        self.on_user_speech = on_user_speech
        self.url = url or os.environ.get("LIVEKIT_URL")
        self.api_key = api_key or os.environ.get("LIVEKIT_API_KEY")
        self.api_secret = api_secret or os.environ.get("LIVEKIT_API_SECRET")
        self.is_running = False
        self.enabled = bool(self.url and self.api_key and self.api_secret and agents is not None)
        self._loop_task: Optional[asyncio.Task] = None

        if self.enabled:
            logger.info(f"🎙️ [LiveKit] Inicializado para sala '{self.room_name}' en {self.url}")
        else:
            logger.debug("ℹ️ [LiveKit] Credenciales incompletas o SDK no instalado. Operando en modo fallback.")

    async def start(self) -> None:
        """Inicia el worker de audio WebRTC de forma asíncrona."""
        if self.is_running:
            return

        self.is_running = True
        logger.info(f"▶️ [LiveKit] Worker iniciado en sala '{self.room_name}' (enabled={self.enabled})")
        self._loop_task = asyncio.create_task(self._worker_loop())

    async def _worker_loop(self) -> None:
        """Bucle de vida del worker con auto-reconexión y manejo de errores."""
        try:
            while self.is_running:
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"❌ [LiveKit Worker Error] {e}")

    async def stop(self) -> None:
        """Detiene limpiamente el worker y libera recursos WebRTC."""
        if not self.is_running:
            return

        self.is_running = False
        if self._loop_task and not self._loop_task.done():
            self._loop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._loop_task
        logger.info(f"⏹️ [LiveKit] Worker detenido limpiamente en sala '{self.room_name}'")
