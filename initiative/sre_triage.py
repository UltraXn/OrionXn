import logging
import time
from dataclasses import dataclass
from typing import Dict, List

logger = logging.getLogger("orionXn.sre.triage")


@dataclass
class SreTriageResult:
    action: str  # 'restart', 'wal_checkpoint', 'quarantine', 'inspect', 'none'
    reason: str
    confidence: float
    service: str
    timestamp: float = 0.0

    def __post_init__(self):
        if self.timestamp == 0.0:
            self.timestamp = time.time()


class SreTriageEngine:
    """
    Motor de diagnóstico y remediación autónoma de contenedores y servicios.
    Detecta patrones de fallo críticos y aplica contención con limitación de bucles (anti-thrashing).
    """

    MAX_RESTARTS_PER_HOUR = 2

    def __init__(self):
        self._action_history: Dict[str, List[float]] = {}

    def _clean_history(self, service: str, now: float) -> None:
        if service in self._action_history:
            self._action_history[service] = [t for t in self._action_history[service] if (now - t) < 3600.0]

    def record_action(self, service: str, result: SreTriageResult) -> None:
        if result.action in ("restart", "wal_checkpoint"):
            now = time.time()
            self._clean_history(service, now)
            if service not in self._action_history:
                self._action_history[service] = []
            self._action_history[service].append(now)

    def analyze_logs(self, service: str, logs: str) -> SreTriageResult:
        if not logs or not logs.strip():
            return SreTriageResult(action="none", reason="Sin logs disponibles", confidence=1.0, service=service)

        now = time.time()
        self._clean_history(service, now)
        restarts = len(self._action_history.get(service, []))
        if restarts >= self.MAX_RESTARTS_PER_HOUR:
            return SreTriageResult(
                action="quarantine",
                reason=f"Servicio {service} superó el límite de {self.MAX_RESTARTS_PER_HOUR} reinicios por hora. Contención para evitar bucle de caída.",
                confidence=1.0,
                service=service,
            )

        logs_lower = logs.lower()

        # 1. Patrón OOM / VRAM
        if any(p in logs_lower for p in ("outofmemoryerror", "cuda out of memory", "killed", "exit code 137")):
            return SreTriageResult(
                action="restart",
                reason="Agotamiento crítico de memoria RAM/VRAM (OOM)",
                confidence=0.95,
                service=service,
            )

        # 2. Patrón SQLite Locked
        if any(p in logs_lower for p in ("database is locked", "operationalerror: database is locked", "busytimeout")):
            return SreTriageResult(
                action="wal_checkpoint",
                reason="Bloqueo de concurrencia en base de datos SQLite",
                confidence=0.90,
                service=service,
            )

        # 3. Patrón Puerto en Conflicto
        if any(p in logs_lower for p in ("address already in use", "eaddrinuse", "bind failed")):
            return SreTriageResult(
                action="restart",
                reason="Conflicto de enlace o puerto zombi retenido",
                confidence=0.85,
                service=service,
            )

        # 4. Sin patrón conocido
        return SreTriageResult(
            action="inspect",
            reason="Error no catalogado; requiere análisis analítico",
            confidence=0.50,
            service=service,
        )
