"""
Pool de navegador compartido para Sirius.

Un proceso Chrome por puerto CDP y por proceso Python; cada CDPClient abre su propia pestaña
(Target) y al cerrar solo cierra esa pestaña. El pool es el único dueño del proceso:
lo lanza una vez (con lock, sin carreras entre llamadas paralelas), lo mantiene caliente
y lo termina tras SIRIUS_BROWSER_IDLE_S segundos sin pestañas abiertas o al salir del intérprete.

Si en el puerto ya responde un navegador que no lanzamos (p. ej. otro proceso), se reutiliza
sin tomar posesión: nunca se termina un navegador ajeno.
"""

import asyncio
import atexit
import contextlib
import logging
import os
import subprocess
import time
from typing import Awaitable, Callable, Dict, Optional, Tuple

logger = logging.getLogger("orionXn.sirius.pool")

DEFAULT_PORT = int(os.environ.get("SIRIUS_CDP_PORT", "9222"))
IDLE_SHUTDOWN_S = float(os.environ.get("SIRIUS_BROWSER_IDLE_S", "300"))
LAUNCH_TIMEOUT_S = 5.0

Probe = Callable[[], Awaitable[Optional[str]]]
Launcher = Callable[[], subprocess.Popen]


class BrowserPool:
    def __init__(self) -> None:
        self._procs: Dict[int, subprocess.Popen] = {}
        self._refs: Dict[int, int] = {}
        self._locks: Dict[Tuple[int, int], asyncio.Lock] = {}
        self._idle_timers: Dict[int, asyncio.TimerHandle] = {}

    def _lock(self, port: int) -> asyncio.Lock:
        # Un lock por (puerto, event loop): asyncio.Lock queda ligado al loop donde se usa.
        key = (port, id(asyncio.get_running_loop()))
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()
        return self._locks[key]

    def refs(self, port: int) -> int:
        return self._refs.get(port, 0)

    def owns(self, port: int) -> bool:
        proc = self._procs.get(port)
        return proc is not None and proc.poll() is None

    async def acquire(self, port: int, probe: Probe, launch: Launcher) -> Tuple[str, bool]:
        """Devuelve (ws_url del navegador, si se lanzó ahora) y suma una referencia al puerto."""
        async with self._lock(port):
            self._cancel_idle(port)
            launched = False
            ws_url = await probe()
            if not ws_url:
                if port in self._procs:
                    # Nuestro proceso murió o dejó de responder: reciclarlo.
                    self._terminate(port)
                proc = launch()
                self._procs[port] = proc
                launched = True
                deadline = time.monotonic() + LAUNCH_TIMEOUT_S
                while time.monotonic() < deadline:
                    ws_url = await probe()
                    if ws_url or proc.poll() is not None:
                        break
                    await asyncio.sleep(0.1)
                if not ws_url:
                    self._terminate(port)
                    raise RuntimeError(f"El navegador no levantó el listener CDP en puerto {port} a tiempo.")
            self._refs[port] = self._refs.get(port, 0) + 1
            return ws_url, launched

    def release(self, port: int) -> None:
        """Resta una referencia. Sin referencias, programa el apagado por inactividad del navegador propio."""
        remaining = max(0, self._refs.get(port, 0) - 1)
        self._refs[port] = remaining
        if remaining or port not in self._procs:
            return
        if IDLE_SHUTDOWN_S <= 0:
            self._terminate(port)
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._cancel_idle(port)
        self._idle_timers[port] = loop.call_later(IDLE_SHUTDOWN_S, self._shutdown_if_idle, port)

    def _cancel_idle(self, port: int) -> None:
        timer = self._idle_timers.pop(port, None)
        if timer is not None:
            timer.cancel()

    def _shutdown_if_idle(self, port: int) -> None:
        self._idle_timers.pop(port, None)
        if self._refs.get(port, 0) == 0:
            logger.info(f"🧹 [BrowserPool] Navegador del puerto {port} inactivo: cerrando.")
            self._terminate(port)

    def _terminate(self, port: int) -> None:
        proc = self._procs.pop(port, None)
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            with contextlib.suppress(Exception):
                proc.kill()

    def shutdown_all(self) -> None:
        for port in list(self._procs):
            self._cancel_idle(port)
            self._terminate(port)


POOL = BrowserPool()
atexit.register(POOL.shutdown_all)
