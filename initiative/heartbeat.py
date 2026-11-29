"""Motor de Heartbeat determinista (HEARTBEAT.md) para el cron de iniciativa.

Inspecciona el estado del sistema, telemetría y tareas pendientes cada 30 min.
Aplica evaluación estricta de saliencia: si salience < SALIENCE_THRESHOLD,
emite HEARTBEAT_OK de forma silenciosa sin hablar en Discord.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("orionXn.initiative.heartbeat")

DEFAULT_SALIENCE_THRESHOLD = 70


@dataclass
class HeartbeatResult:
    status: str  # "HEARTBEAT_OK" | "ALERT"
    salience: int
    should_notify_discord: bool = False
    alert_message: str = ""
    should_investigate_curiosity: bool = False
    pending_curiosities: int = 0
    details: Dict[str, Any] = field(default_factory=dict)


NODE_OFFLINE_S = 3600  # HEARTBEAT.md: nodo crítico > 60 min sin latido


def _default_deadman_checker() -> Dict[str, Any]:
    """Horas hasta el disparo según `deadman_sentinel.get_status()`. Vacaciones o sin datos: 48 h (sin alerta)."""
    try:
        from deadman_sentinel import deadman_sentinel

        st = deadman_sentinel.get_status()
        hours = float(st["days_remaining"]) * 24 if "days_remaining" in st else 48.0
        return {"status": st.get("status", "unknown"), "hours_left": hours}
    except Exception as e:
        logger.warning("Heartbeat: no pude leer el Dead Man's Switch: %s", e)
        return {"status": "unknown", "hours_left": 48.0}


def _critical_node_ids() -> List[str]:
    """Nodos críticos desde HEARTBEAT_CRITICAL_NODES (ids separados por coma, ej. 'AGY-Termux').

    Vacío por defecto: Rigel y Betelgeuse viven en el PC, que se apaga, y alertar por ellos sería spam.
    """
    raw = os.getenv("HEARTBEAT_CRITICAL_NODES", "")
    return [n.strip() for n in raw.split(",") if n.strip()]


def _default_nodes_checker() -> List[str]:
    critical = _critical_node_ids()
    if not critical:
        return []
    try:
        from nodes.catalog import CATALOG
        from nodes.presence import get_presence

        labels = {n.node_id: n.label for n in CATALOG}
        snapshot = get_presence().snapshot()
        now = time.time()
        offline = []
        for node_id in critical:
            row = snapshot.get(node_id) or {}
            if row.get("ws"):
                continue
            last = row.get("last_seen")
            if not last or now - float(last) > NODE_OFFLINE_S:
                offline.append(labels.get(node_id, node_id))
        return offline
    except Exception as e:
        logger.warning("Heartbeat: no pude leer la presencia de nodos: %s", e)
        return []


def _default_sla_checker() -> List[str]:
    """SLA del Vault en nivel 'vencido' (aplica lo cerrado o pospuesto desde Discord)."""
    try:
        from reminders import sla
        from reminders.tool import get_store

        items = sla.scan(states=get_store().sla_states())
        return [f"SLA vencido: {it.project} — {it.phase}"[:80] for it in items if it.level == "vencido"]
    except Exception as e:
        logger.warning("Heartbeat: no pude leer los SLA: %s", e)
        return []


def _default_curiosity_checker() -> int:
    try:
        from initiative.curiosity import get_pending_curiosity

        return len(get_pending_curiosity(limit=10))
    except Exception as e:
        logger.debug("Curiosity checker fallback: %s", e)
        return 0


class HeartbeatEngine:
    def __init__(
        self,
        deadman_checker: Optional[Callable[[], Dict[str, Any]]] = None,
        nodes_checker: Optional[Callable[[], List[str]]] = None,
        sla_checker: Optional[Callable[[], List[str]]] = None,
        curiosity_checker: Optional[Callable[[], int]] = None,
        salience_threshold: int = DEFAULT_SALIENCE_THRESHOLD,
    ):
        self.deadman_checker = deadman_checker or _default_deadman_checker
        self.nodes_checker = nodes_checker or _default_nodes_checker
        self.sla_checker = sla_checker or _default_sla_checker
        self.curiosity_checker = curiosity_checker or _default_curiosity_checker
        self.salience_threshold = salience_threshold

    def evaluate(self) -> HeartbeatResult:
        """Evalúa el estado del sistema según el checklist determinista de HEARTBEAT.md."""
        salience = 0
        findings: List[str] = []
        details: Dict[str, Any] = {}

        # 1. Dead Man's Switch
        deadman_data = self.deadman_checker()
        details["deadman"] = deadman_data
        hours_left = deadman_data.get("hours_left", 48.0)
        if hours_left < 6.0:
            salience += 80
            findings.append(f"🛡️ Dead Man's Switch crítico: {hours_left:.1f}h restantes antes de trip.")
        elif hours_left < 24.0:
            salience += 35
            findings.append(f"🛡️ Dead Man's Switch advertencia: {hours_left:.1f}h restantes.")

        # 2. Nodos críticos desconectados
        offline_nodes = self.nodes_checker()
        details["offline_nodes"] = offline_nodes
        if offline_nodes:
            salience += 40 * len(offline_nodes)
            findings.append(f"🛰️ Nodos satélites sin señal: {', '.join(offline_nodes)}.")

        # 3. Tareas y SLAs vencidos
        overdue_slas = self.sla_checker()
        details["overdue_slas"] = overdue_slas
        if overdue_slas:
            salience += 50
            findings.append(f"⏰ Tareas/SLAs vencidos: {', '.join(overdue_slas)}.")

        # 4. Semillas de curiosidad pendientes
        pending_curiosities = self.curiosity_checker()
        details["pending_curiosities"] = pending_curiosities
        if pending_curiosities > 0:
            salience += 10

        should_notify = salience >= self.salience_threshold
        status = "ALERT" if should_notify else "HEARTBEAT_OK"
        alert_msg = " | ".join(findings) if should_notify else ""

        if should_notify:
            logger.warning(
                "🚨 [Heartbeat] ALERTA (Saliencia: %d >= %d): %s", salience, self.salience_threshold, alert_msg
            )
        else:
            logger.debug("💓 [Heartbeat] HEARTBEAT_OK (Saliencia: %d < %d)", salience, self.salience_threshold)

        return HeartbeatResult(
            status=status,
            salience=salience,
            should_notify_discord=should_notify,
            alert_message=alert_msg,
            should_investigate_curiosity=(pending_curiosities > 0),
            pending_curiosities=pending_curiosities,
            details=details,
        )
