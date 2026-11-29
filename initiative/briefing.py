"""Briefing de la mañana y cierre de la noche, a partir de las señales."""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from initiative.signals import Signal

SECTIONS = [("Hoy", "📅"), ("SLA", "⏱️"), ("Empleo", "💼"), ("Constelación", "🌌"), ("Salud", "🩺")]
DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _section_lines(signals: List[Signal], section: str, limit: int = 6) -> List[str]:
    rows = sorted((s for s in signals if s.section == section and s.line), key=lambda s: -s.priority)
    lines = [f"- {s.line}" for s in rows[:limit]]
    if len(rows) > limit:
        lines.append(f"- … y {len(rows) - limit} más")
    return lines


def morning(signals: List[Signal], now: datetime, extra: Optional[str] = None) -> str:
    out = [f"🌅 **Buenos días, Nero.** Hoy es {DAYS[now.weekday()]} {now:%d/%m}."]
    for name, icon in SECTIONS:
        lines = _section_lines(signals, name)
        if name == "Hoy" and not lines:
            lines = ["- Nada agendado para hoy."]
        if lines:
            out.append(f"\n**{icon} {name}**")
            out.extend(lines)
    if extra:
        out.append(f"\n{extra.strip()}")
    questions = [s for s in signals if s.question]
    if questions:
        out.append(f"\n_Tengo {len(questions)} cosa(s) que preguntarte; te las iré haciendo de a una durante el día._")
    return "\n".join(out)


def evening(signals: List[Signal], said_today: List[dict], now: datetime) -> Optional[str]:
    """Cierre corto: lo que conversamos hoy por iniciativa y lo que queda para mañana. None si no hay nada."""
    pending = [s for s in signals if s.section == "SLA" and s.priority >= 60]
    talked = [d for d in said_today if d.get("kind") not in ("briefing", "wrap")]
    if not pending and not talked:
        return None
    out = ["🌙 **Cierre del día.**"]
    if talked:
        out.append("Hoy te pregunté o conté:")
        out += [f"- {d['text'][:140]}" for d in talked[:6]]
    if pending:
        out.append("Sigue pendiente:")
        out += [f"- {s.line}" for s in pending[:5]]
    out.append("_Que descanses. Mañana te mando el briefing._")
    return "\n".join(out)
