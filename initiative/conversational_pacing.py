"""Motor analítico de ritmo conversacional (Discourse-Aware Conversational Pacing Engine).

Analiza el contexto discursivo, actos de habla y estructura del mensaje para determinar
si una respuesta debe dividirse en múltiples mensajes de Discord (message bursts / splatter)
con delays de tipeo naturales, preservando bloques técnicos, coherencia causal y orden cronológico.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger("orionXn.initiative.pacing")


@dataclass
class PacingContext:
    user_message: str = ""
    channel_name: str = ""
    is_direct_dm: bool = False


@dataclass
class PacingDecision:
    should_split: bool
    segments: list[str]
    reason: str


# Inviolabilidad: Bloques de código (```), tablas (|), o listas estructuradas (- / * / 1.)
RE_CODE_BLOCK = re.compile(r"```[\s\S]*?```")
RE_TABLE = re.compile(r"\|.+\|\s*\n\s*\|[-:\s|]+\|")
RE_LIST_ITEM = re.compile(r"^(\s*[-*+]\s+|\s*\d+\.\s+)", re.MULTILINE)

# Inhibición por solicitud de calma, concisión o queja del usuario
RE_CALM_REQUEST = re.compile(
    r"\b(tranqui|calma|en un solo mensaje|no sigas demostr[aá]ndolo|no es necesario que sigas|no sigas|para de|deja de|no lo hagas|por\s*qu[eé]\s+lo\s+sigues\s+haciendo|porque\s+lo\s+sigues\s+haciendo|no mandes tantos|no hagas spam|un solo mensaje|no te dividas|no te separes)\b",
    re.IGNORECASE,
)

# Coherencia causal continua (conectores causales explicativos que unen causa y efecto)
RE_CAUSAL_CONNECTORS = re.compile(
    r"\b(porque|debido a|ya que|puesto que|dado que)\b",
    re.IGNORECASE,
)

# Quiebre retórico: Marcadores de pivote temático o follow-up al inicio de un segmento
RE_PIVOT_START = re.compile(
    r"^(oye|a todo esto|a prop[oó]sito|por cierto|viste|y si|sab[ií]as que|en qu[eé] andamos|qu[eé] hacemos|qu[eé] onda)\b",
    re.IGNORECASE,
)

# Reacción social inicial / Backchannel
RE_SOCIAL_START = re.compile(
    r"^(jajaja*|jaja|jeje|de una|dale|wena|buena|anotado|vale|ok|okay|entendido|ya qued[oó] listo|cost[oó] sacarlo|ah[ií] qued[oó]|listo po)\b",
    re.IGNORECASE,
)


def check_and_fix_order(parts: list[str]) -> list[str]:
    """Corrige orden invertido de partes (ej: 'segundo mensaje' antes de 'primer mensaje')."""
    if len(parts) != 2:
        return parts

    p1_lower = parts[0].lower()
    p2_lower = parts[1].lower()

    p1_is_second = bool(re.search(r"\b(este es el segundo|segundo mensaje|mensaje 2|segunda parte|2/2)\b", p1_lower))
    p2_is_first = bool(re.search(r"\b(este es el primer|primer mensaje|mensaje 1|primera parte|1/2)\b", p2_lower))

    if p1_is_second and p2_is_first:
        logger.info("🔄 [Pacing Engine] Detectado orden invertido. Corrigiendo cronología.")
        return [parts[1], parts[0]]

    return parts


class ConversationalPacingEngine:
    """Motor analítico que decide la segmentación de mensajes en base al discurso."""

    def analyze(self, text: str, ctx: Optional[PacingContext] = None) -> PacingDecision:
        clean = (text or "").strip()
        if not clean:
            return PacingDecision(should_split=False, segments=[], reason="empty_text")

        # 1. Inviolabilidad estructural técnica
        if RE_CODE_BLOCK.search(clean) or RE_TABLE.search(clean) or RE_LIST_ITEM.search(clean):
            return PacingDecision(
                should_split=False,
                segments=[clean],
                reason="inviolable_structural_block",
            )

        # 2. Inhibición contextual por solicitud de calma o queja del usuario (prioridad sobre splits)
        if ctx and ctx.user_message and RE_CALM_REQUEST.search(ctx.user_message):
            merged = re.sub(r"\s*---SPLIT---\s*", " ", clean)
            merged = re.sub(r"\n\s*---\s*\n", "\n", merged).strip()
            return PacingDecision(
                should_split=False,
                segments=[merged],
                reason="user_requested_calm",
            )

        # 3. Delimitadores explícitos (solicitud deliberada del modelo o prompt)
        if "---SPLIT---" in clean:
            parts = [p.strip() for p in clean.split("---SPLIT---") if p.strip()]
            if len(parts) > 1:
                return PacingDecision(
                    should_split=True,
                    segments=check_and_fix_order(parts),
                    reason="explicit_delimiter",
                )

        if re.search(r"\n\s*---\s*\n", clean):
            parts = [p.strip() for p in re.split(r"\n\s*---\s*\n", clean) if p.strip()]
            if len(parts) > 1:
                return PacingDecision(
                    should_split=True,
                    segments=check_and_fix_order(parts),
                    reason="explicit_delimiter",
                )

        # 4. Coherencia causal continua
        if RE_CAUSAL_CONNECTORS.search(clean):
            has_pivot_or_question = bool(re.search(r"\n\s*(\¿|[?]|oye|a todo esto)", clean, re.IGNORECASE))
            if not has_pivot_or_question:
                return PacingDecision(
                    should_split=False,
                    segments=[clean],
                    reason="causal_explanation_continuous",
                )

        # 5. Quiebre Retórico / Discourse Act Shift
        if "\n" in clean:
            lines = [line.strip() for line in clean.split("\n") if line.strip()]
            if len(lines) >= 2:
                p1 = lines[0]
                p2 = "\n".join(lines[1:])

                is_p2_question = p2.startswith("¿") or bool(re.search(r"¿.*?\?", p2)) or p2.endswith("?")
                is_p2_pivot = bool(RE_PIVOT_START.search(p2))
                is_p1_social = bool(RE_SOCIAL_START.search(p1))

                # Solo dividir si p1 es una reacción social y p2 es una pregunta o pivote temático
                if is_p1_social and (is_p2_pivot or is_p2_question):
                    parts = check_and_fix_order([p1, p2])
                    return PacingDecision(
                        should_split=True,
                        segments=parts,
                        reason="discourse_act_shift",
                    )

        # Default: flujo unitario
        return PacingDecision(
            should_split=False,
            segments=[clean],
            reason="monolithic_single_flow",
        )
