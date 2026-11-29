"""Contratos de disciplina agéntica adaptados de deepseek-ai/dsh-superagent-prototype.

Implementa tres mecanismos para OrionXn:
1. WorkerReport: Protocolo estructurado de reporte de workers con anti-noise budget.
2. AdmissionCandidate & evaluate_proactive_admission: Admission gate en 2 capas.
3. ThreadSubscriptionRegistry: Registro de suscripciones por hilo de Discord.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Literal, NamedTuple, Optional, Tuple

WorkerState = Literal["progress", "ready", "blocked", "failed", "dropped"]

VALID_WORKER_STATES: set[str] = {
    "progress",
    "ready",
    "blocked",
    "failed",
    "dropped",
}

RE_FILE_TARGET = re.compile(
    r"\b[\w\-./\\]+\.(py|ts|tsx|json|sql|yaml|yml|md|toml|sh|html|css)\b",
    re.IGNORECASE,
)
RE_PATH_TARGET = re.compile(
    r"\b(apps|cogs|tests|initiative|docs|scripts|orion_tools|src)/[\w\-./]+\b",
    re.IGNORECASE,
)
KNOWN_REPO_COMPONENTS = {
    "orion_bot",
    "tools",
    "research",
    "compactor",
    "memory_engine",
    "initiative",
    "signals",
    "briefing",
    "store",
    "engine",
    "sre_triage",
    "ghost_contributor",
    "dsh_contracts",
    "info_diet",
    "vault_janitor",
    "cogs",
    "twitch",
    "sirius",
    "voice",
    "navigator",
    "telemetry",
    "decision_engine",
}

CHANGE_INTENT_PATTERNS = [
    # Spanish
    r"\b(implementa|implementar|implementes|implemente|implementalo|impleméntalo)\b",
    r"\b(arregla|arreglar|arregles|arregle|arréglalo|arreglalo)\b",
    r"\b(refactoriza|refactorizar|refactorices|refactorice|refactorízalo|refactorizalo)\b",
    r"\b(agrega|agregar|agregues|agregue|agrégalo|agregalo|añade|añadir|añadas|añada|añádelo)\b",
    r"\b(cambia|cambiar|cambies|cambie|cámbialo|cambialo|modifica|modificar|modifiques|modifique|modifícalo)\b",
    r"\b(crea|crear|crees|cree|créalo|crealo)\b",
    r"\b(corrige|corregir|corrijas|corrija|corrígelo|corrigelo)\b",
    r"\b(elimina|eliminar|elimines|elimine|elimínalo|borra|borrar|borres|borre|bórralo)\b",
    r"\b(actualiza|actualizar|actualices|actualice|actualízalo)\b",
    r"\b(optimiza|optimizar|optimices|optimice|optimízalo)\b",
    r"\b(porta|portar|portes|porte|pórtalo)\b",
    r"\b(construye|construir|construyas|construya)\b",
    r"\b(integra|integrar|integres|integre|intégralo)\b",
    # English
    r"\b(implement|implements|implementing|implemented)\b",
    r"\b(fix|fixes|fixing|fixed)\b",
    r"\b(refactor|refactors|refactoring|refactored)\b",
    r"\b(add|adds|adding|added)\b",
    r"\b(change|changes|changing|changed|modify|modifies|modifying|modified)\b",
    r"\b(create|creates|creating|created)\b",
    r"\b(update|updates|updating|updated)\b",
    r"\b(delete|deletes|deleting|deleted|remove|removes|removing|removed)\b",
    r"\b(optimize|optimizes|optimizing|optimized)\b",
    r"\b(port|ports|porting|ported)\b",
    r"\b(build|builds|building|built)\b",
    r"\b(patch|patches|patching|patched)\b",
]

DOUBT_PATTERNS = [
    r"¿?\s*qu[eé]\s+opinas\b",
    r"¿?\s*qu[eé]\s+te\s+parece\b",
    r"\bno\s+s[eé]\s+si\b",
    r"\btal\s+vez\b",
    r"\bquiz[aá]s\b",
    r"\bdeber[ií]amos\s+discutir\b",
    r"\bpodr[ií]amos\s+discutir\b",
    r"\bno\s+estoy\s+segur[oa]\b",
    r"\bestoy\s+en\s+duda\b",
    r"\bqued[oó]\s+en\s+duda\b",
    r"\bwhat\s+do\s+you\s+think\b",
    r"\bnot\s+sure\s+if\b",
    r"\bi('?m|\s+am)\s+not\s+sure\b",
    r"\bmaybe\b",
    r"\bperhaps\b",
    r"\bshould\s+we\s+discuss\b",
    r"\bwe\s+could\s+discuss\b",
    r"\bopen\s+for\s+discussion\b",
]

PURE_INQUIRY_PREFIXES = re.compile(
    r"^\s*¿?\s*(cómo\s+se\s+|how\s+to\s+|cómo\s+puedo\s+|how\s+can\s+i\s+)",
    re.IGNORECASE,
)


@dataclass
class WorkerReport:
    """Reporte estructurado emitido por un worker."""

    ticket_id: str
    state: str
    summary: str
    human_action: Optional[str] = None
    artifacts: list[str] = field(default_factory=list)

    def enforce_budget(self, max_words: int = 100) -> str:
        """Trunca summary si excede max_words conservando el anti-noise budget."""
        words = self.summary.split()
        if len(words) > max_words:
            self.summary = " ".join(words[:max_words]) + "..."
        return self.summary

    def should_notify_human(self) -> bool:
        """Determina si el reporte debe notificar al humano según DSH anti-noise budget."""
        return self.state in {"ready", "blocked", "failed"}

    def format_discord_message(self) -> str:
        """Formatea el mensaje para Discord o devuelve vacio si no requiere notificacion."""
        if not self.should_notify_human():
            return ""

        self.enforce_budget(100)

        if self.state == "blocked":
            if self.human_action:
                return (
                    f"⏸️ **[Tarea #{self.ticket_id} Bloqueada — Acción Requerida]**\n"
                    f"{self.summary}\n\n"
                    f"👉 **Decisión requerida:** {self.human_action}"
                )
            return f"⏸️ **[Tarea #{self.ticket_id} Bloqueada — Acción Requerida]**\n{self.summary}"

        if self.state == "ready":
            msg = f"✅ **[Tarea #{self.ticket_id} Lista]** {self.summary}"
            if self.artifacts:
                art_list = "\n".join(f"- {art}" for art in self.artifacts)
                msg += f"\n\n📦 **Artefactos:**\n{art_list}"
            return msg

        if self.state == "failed":
            return f"❌ **[Tarea #{self.ticket_id} Fallida]** {self.summary}"

        return ""


@dataclass
class AdmissionCandidate:
    """Candidato evaluado para admision proactiva."""

    sender_id: int
    is_bot: bool
    message: str
    mode: str = "auto"
    has_concrete_repo_target: bool = False
    has_explicit_change_intent: bool = False
    has_settled_technical_direction: bool = False


class AdmissionVerdict(NamedTuple):
    """Veredicto de admision con compatibilidad para desempaquetado de tupla."""

    admitted: bool
    reason: str


def _detect_concrete_target(text: str) -> bool:
    if RE_FILE_TARGET.search(text) or RE_PATH_TARGET.search(text):
        return True
    lower = text.lower()
    return any(re.search(rf"\b{re.escape(component)}\b", lower) for component in KNOWN_REPO_COMPONENTS)


def _detect_change_intent(text: str) -> bool:
    if PURE_INQUIRY_PREFIXES.search(text):
        return False
    lower = text.lower()
    return any(re.search(pattern, lower) for pattern in CHANGE_INTENT_PATTERNS)


def _detect_settled_direction(text: str) -> bool:
    lower = text.lower()
    return all(not re.search(pattern, lower) for pattern in DOUBT_PATTERNS)


def infer_admission_flags_from_text(text: str) -> Tuple[bool, bool, bool]:
    """Infiere los 3 pilares DSH a partir del texto del mensaje."""
    clean = text.strip() if text else ""
    if not clean:
        return (False, False, False)
    return (
        _detect_concrete_target(clean),
        _detect_change_intent(clean),
        _detect_settled_direction(clean),
    )


def evaluate_proactive_admission(
    candidate: AdmissionCandidate,
    allowed_senders: Optional[set[int]] = None,
) -> AdmissionVerdict:
    """Evalua si una solicitud califica para admision proactiva en 2 capas."""
    # Capa 1: Gate determinista
    if candidate.mode == "off":
        return AdmissionVerdict(False, "gate:mode_off")
    if candidate.is_bot:
        return AdmissionVerdict(False, "gate:sender_is_bot")
    if allowed_senders is not None and candidate.sender_id not in allowed_senders:
        return AdmissionVerdict(False, "gate:sender_not_allowed")
    if candidate.mode == "observe":
        return AdmissionVerdict(False, "gate:observe_only")

    # Capa 2: Tres pilares de DSH
    inf_target, inf_intent, inf_direction = infer_admission_flags_from_text(candidate.message)
    target_ok = candidate.has_concrete_repo_target or inf_target
    intent_ok = candidate.has_explicit_change_intent or inf_intent
    direction_ok = candidate.has_settled_technical_direction or inf_direction

    if not target_ok:
        return AdmissionVerdict(False, "rejected:missing_pillar_concrete_repo_target")
    if not intent_ok:
        return AdmissionVerdict(False, "rejected:missing_pillar_explicit_change_intent")
    if not direction_ok:
        return AdmissionVerdict(False, "rejected:missing_pillar_settled_technical_direction")

    return AdmissionVerdict(True, "admitted:three_pillars_met")


@dataclass
class ThreadSubscription:
    """Estado interno de un hilo suscrito."""

    thread_id: int
    ticket_id: str
    metadata: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    active: bool = True


class ThreadSubscriptionRegistry:
    """Gestiona suscripciones de hilos de Discord a tickets activos."""

    def __init__(self) -> None:
        self._subscriptions: dict[int, ThreadSubscription] = {}
        self._lock = threading.Lock()

    def subscribe(
        self,
        thread_id: int,
        ticket_id: str,
        metadata: Optional[dict[str, Any]] = None,
    ) -> None:
        """Registra o actualiza la suscripcion de un hilo a un ticket activo."""
        with self._lock:
            meta = dict(metadata) if metadata else {}
            sub = ThreadSubscription(
                thread_id=thread_id,
                ticket_id=ticket_id,
                metadata=meta,
                events=[],
                created_at=time.time(),
                active=True,
            )
            self._subscriptions[thread_id] = sub

    def unsubscribe(self, thread_id: int) -> bool:
        """Desuscribe un hilo marcandolo como inactivo."""
        with self._lock:
            sub = self._subscriptions.get(thread_id)
            if sub and sub.active:
                sub.active = False
                return True
            return False

    def is_subscribed(self, thread_id: int) -> bool:
        """Determina si un hilo tiene una suscripcion activa."""
        with self._lock:
            sub = self._subscriptions.get(thread_id)
            return bool(sub and sub.active)

    def get_active_ticket(self, thread_id: int) -> Optional[str]:
        """Obtiene el ticket_id activo asociado al hilo si esta suscrito."""
        with self._lock:
            sub = self._subscriptions.get(thread_id)
            if sub and sub.active:
                return sub.ticket_id
            return None

    def append_thread_event(
        self,
        thread_id: int,
        author: str,
        content: str,
    ) -> bool:
        """Agrega un evento contextual al hilo si la suscripcion esta activa."""
        with self._lock:
            sub = self._subscriptions.get(thread_id)
            if sub and sub.active:
                event = {
                    "author": author,
                    "content": content,
                    "timestamp": time.time(),
                }
                sub.events.append(event)
                return True
            return False

    def get_thread_events(self, thread_id: int) -> list[dict[str, Any]]:
        """Devuelve el historial de eventos acumulados en el hilo."""
        with self._lock:
            sub = self._subscriptions.get(thread_id)
            if sub:
                return [dict(evt) for evt in sub.events]
            return []

    def clear(self) -> None:
        """Limpia todas las suscripciones."""
        with self._lock:
            self._subscriptions.clear()
