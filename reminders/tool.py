"""Herramientas reminder (recordatorios y tareas) y sla_status (SLA de proyectos del Vault)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Optional

from reminders import sla
from reminders.store import REPEATS, ReminderStore
from reminders.timeparse import describe, local_tz, parse_when

_STORE: Optional[ReminderStore] = None

REPEAT_ALIASES = {
    "": "", "no": "", "nunca": "", "none": "",
    "diario": "diario", "diaria": "diario", "cada dia": "diario", "todos los dias": "diario", "daily": "diario",
    "habiles": "habiles", "dias habiles": "habiles", "lunes a viernes": "habiles", "weekdays": "habiles",
    "semanal": "semanal", "cada semana": "semanal", "weekly": "semanal",
    "mensual": "mensual", "cada mes": "mensual", "monthly": "mensual",
}


def get_store() -> ReminderStore:
    global _STORE
    if _STORE is None:
        _STORE = ReminderStore()
    return _STORE


def _repeat(value: str) -> Optional[str]:
    import unicodedata
    key = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().lower().strip()
    return REPEAT_ALIASES.get(key)


def _line(r: dict, now: datetime) -> str:
    due = datetime.fromtimestamp(r["due_at"], tz=local_tz())
    rep = f" · 🔁 {r['repeat']}" if r.get("repeat") else ""
    state = " · ✅ ya te avisé (márcalo hecho o pospónlo)" if r["status"] == "avisado" else ""
    return f"`#{r['id']}` {r['text']} · {describe(due, now)}{rep}{state}"


async def tool_reminder(action: str = "list", text: str = "", when: str = "", repeat: str = "",
                        reminder_id: Optional[int] = None, user_id: int = 0, channel_id: int = 0,
                        permission_level: int = 0, store: Optional[ReminderStore] = None) -> str:
    """Crea, lista, cierra, cancela o pospone recordatorios del usuario que habla."""
    if permission_level > 1:
        return "❌ Los recordatorios son para el Creador y su círculo de confianza."
    if not user_id:
        return "❌ No sé a quién avisarle (falta el usuario)."
    store = store or get_store()
    now = datetime.now(local_tz())
    action = (action or "list").strip().lower()

    if action in ("add", "crear", "nuevo", "agregar"):
        if not text.strip():
            return "❌ ¿Qué te recuerdo? Falta el texto."
        due = parse_when(when, now)
        if not due:
            return f"❌ No entendí la fecha '{when}'. Prueba con 'mañana a las 10', 'en 2 horas' o '2026-10-25 09:00'."
        if due <= now - timedelta(minutes=1):
            return f"❌ Esa hora ya pasó ({describe(due, now)})."
        rep = _repeat(repeat)
        if rep is None:
            return f"❌ Repetición no válida: '{repeat}'. Usa: {', '.join(r for r in REPEATS if r)}."
        rid = await asyncio.to_thread(store.add, user_id, text, due.timestamp(), rep, channel_id)
        extra = f", y luego {rep}" if rep else ""
        return f"⏰ Listo: te recuerdo **{text.strip()}** {describe(due, now)}{extra}. (`#{rid}`)"

    if action in ("list", "listar", "ver", "pendientes"):
        rows = await asyncio.to_thread(store.list_open, user_id)
        if not rows:
            return "📭 No tienes recordatorios pendientes."
        return "⏰ **Tus recordatorios**\n" + "\n".join(f"- {_line(r, now)}" for r in rows)

    if reminder_id is None:
        return "❌ Dime cuál (el número `#id` que sale en la lista)."
    rid = int(reminder_id)

    if action in ("done", "hecho", "listo", "completar"):
        ok = await asyncio.to_thread(store.set_status, rid, "hecho", user_id)
        return f"✅ Marcado como hecho (`#{rid}`)." if ok else f"❌ No encontré el recordatorio `#{rid}`."
    if action in ("cancel", "cancelar", "borrar", "eliminar"):
        ok = await asyncio.to_thread(store.set_status, rid, "cancelado", user_id)
        return f"🗑️ Cancelado (`#{rid}`)." if ok else f"❌ No encontré el recordatorio `#{rid}`."
    if action in ("snooze", "posponer", "aplazar"):
        due = parse_when(when or "en 1 hora", now)
        if not due:
            return f"❌ No entendí '{when}'."
        ok = await asyncio.to_thread(store.snooze, rid, due.timestamp(), user_id)
        return f"💤 Pospuesto para {describe(due, now)} (`#{rid}`)." if ok else f"❌ No encontré el recordatorio `#{rid}`."
    return f"❌ Acción desconocida '{action}'. Usa add, list, done, cancel o snooze."


async def tool_sla_status(action: str = "list", item: str = "", when: str = "", show_all: bool = False,
                          permission_level: int = 0, store: Optional[ReminderStore] = None) -> str:
    """Lista los SLA del Vault (vencidos, críticos, próximos) o cierra/pospone uno."""
    if permission_level > 0:
        return "❌ Los SLA de proyectos son solo del Creador."
    store = store or get_store()
    now = datetime.now(local_tz())
    states = await asyncio.to_thread(store.sla_states)
    items = await asyncio.to_thread(sla.scan, None, now, states)
    action = (action or "list").strip().lower()

    if action in ("list", "listar", "ver", "estado"):
        if not items:
            return "📭 No encontré SLA en las notas del Vault."
        hidden = ("cumplido", "cerrado", "pospuesto")
        shown = items if show_all else [it for it in items if it.level not in hidden]
        counts = {}
        for it in items:
            counts[it.level] = counts.get(it.level, 0) + 1
        summary = " · ".join(f"{sla.LEVEL_ICON[k]} {v} {k}" for k, v in sorted(counts.items(), key=lambda kv: sla.LEVEL_ORDER.index(kv[0])))
        lines = [f"⏱️ **SLA de proyectos** ({summary})"]
        lines += [f"- {sla.format_item(it, now)}" for it in shown[:25]]
        if len(shown) > 25:
            lines.append(f"… y {len(shown) - 25} más.")
        lines.append("_Para cerrar uno: 'cierra el SLA <id>'. Para posponer: 'pospón el SLA <id> hasta el lunes'._")
        return "\n".join(lines)

    needle = item.strip().lower()
    if not needle:
        return "❌ Dime cuál SLA (su id o parte del nombre del proyecto y la fase)."
    matches = [it for it in items if it.item_id == needle] or [
        it for it in items if needle in f"{it.project} {it.phase}".lower()
    ]
    if not matches:
        return f"❌ No encontré un SLA que coincida con '{item}'."
    if len(matches) > 1:
        return "❓ Hay varios, dime el id:\n" + "\n".join(f"- {sla.format_item(it, now)}" for it in matches[:10])
    target = matches[0]

    if action in ("close", "cerrar", "done", "hecho", "cumplido"):
        await asyncio.to_thread(store.sla_set, target.item_id, closed=1)
        return f"✅ Cerré el SLA **{target.project} · {target.phase}**. No te avisaré más de él."
    if action in ("reopen", "reabrir"):
        await asyncio.to_thread(store.sla_set, target.item_id, closed=0, snoozed_until=0, level="")
        return f"🔓 Reabrí el SLA **{target.project} · {target.phase}**."
    if action in ("snooze", "posponer", "aplazar"):
        due = parse_when(when or "mañana", now)
        if not due:
            return f"❌ No entendí '{when}'."
        await asyncio.to_thread(store.sla_set, target.item_id, snoozed_until=due.timestamp())
        return f"💤 No te aviso de **{target.project} · {target.phase}** hasta {describe(due, now)}."
    return f"❌ Acción desconocida '{action}'. Usa list, close, reopen o snooze."


def pending_alerts(items, states, now: datetime):
    """SLA que pasaron a crítico o vencido desde el último aviso (uno por nivel)."""
    out = []
    for it in items:
        if it.level not in ("crítico", "vencido"):
            continue
        if (states.get(it.item_id) or {}).get("level") == it.level:
            continue
        out.append(it)
    return out
