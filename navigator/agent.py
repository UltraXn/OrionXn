"""
Agente Orquestador FastDOMNavigator para OrionXn.
Ejecuta el bucle de navegación autónomo: Observe -> Decide -> Act -> Verify.
El bucle vive en navigator/autopilot.py (reglas → S1 local → S2); esta clase lo envuelve
con el guard "public" y una pestaña del pool sin acceso a localhost.
"""

import logging
from typing import Any, Dict, List, Optional

from . import autopilot
from .cdp_client import CDPClient
from .guard import BlockedURLError, ensure_url_allowed
from .recorder import TrajectoryRecorder

logger = logging.getLogger("orionXn.sirius.agent")

SNAPSHOT_SCRIPT = autopilot.SNAPSHOT_SCRIPT


class FastDOMNavigator:
    """Navegador web autónomo ultra-rápido basado en DOM indexado para OrionXn."""

    def __init__(
        self,
        start_url: str,
        goal: str,
        max_steps: int = 12,
        headless: bool = True,
        cdp_port: int = 9222,
        inference_engine: Optional[Any] = None,
        forced_provider: Optional[str] = None,
        record_trajectory: bool = True
    ):
        self.start_url = start_url.strip()
        self.goal = goal.strip()
        self.max_steps = max_steps
        self.headless = headless
        self.cdp_port = cdp_port
        self.inference_engine = inference_engine
        self.forced_provider = forced_provider
        self.record_trajectory = record_trajectory
        self.recorder = TrajectoryRecorder() if record_trajectory else None
        self.client: Optional[CDPClient] = None
        self.history: List[Dict[str, Any]] = []

    async def run(self) -> Dict[str, Any]:
        """Ejecuta el ciclo de navegación completo y retorna el informe de resultado."""
        try:
            await ensure_url_allowed(self.start_url, "public")
        except BlockedURLError as blocked:
            logger.warning(f"⛔ [Navigator] URL bloqueada por guardrail Anti-SSRF: {self.start_url} ({blocked})")
            return {
                "status": "blocked",
                "error": f"Acceso a URL no permitido: {blocked}",
                "goal": self.goal,
                "final_answer": None,
                "history": [],
                "elapsed_seconds": 0.0
            }

        self.client = CDPClient(port=self.cdp_port, headless=self.headless, allow_localhost=False)
        try:
            await self.client.start()
            logger.info(f"🌐 [Navigator] Navegando a: {self.start_url}")
            result = await autopilot.run_goal(
                self.client,
                self.start_url,
                self.goal,
                self.max_steps,
                inference_engine=self.inference_engine,
                forced_provider=self.forced_provider,
                recorder=self.recorder,
            )
            self.history = result.get("history", [])
            return result
        finally:
            await self.client.close()


async def fast_browser_navigate(url: str, goal: str, max_steps: int = 12) -> str:
    """Función de entrada para invocar el navegador DOM desde tools de Orion."""
    navigator = FastDOMNavigator(start_url=url, goal=goal, max_steps=max_steps)
    res = await navigator.run()
    return format_result(res)


def format_result(res: Dict[str, Any]) -> str:
    """Resultado de run_goal en el formato de texto que espera el bot."""
    status = res.get("status")
    if status == "completed":
        answer = res.get("final_answer", "")
        time_taken = res.get("elapsed_seconds", 0)
        steps_count = len(res.get("history", []))
        paths = res.get("decision_paths") or {}
        local = paths.get("rules", 0) + paths.get("s1", 0)
        route = f" | {local}/{sum(paths.values())} sin LLM" if paths else ""
        return f"✅ [Navegación Completada en {time_taken}s | {steps_count} pasos{route}]\n\n{answer}"
    elif status == "blocked":
        err = res.get("error", "Bloqueado")
        return f"⛔ [Navegación Bloqueada]: {err}"
    else:
        return f"⚠️ [Navegación Incompleta]: {res.get('final_answer')}"
