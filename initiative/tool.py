"""Herramientas briefing (a pedido) y follow_topic (temas que orion investiga por su cuenta)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Optional

from initiative import briefing, signals
from initiative.store import InitiativeStore

_STORE: Optional[InitiativeStore] = None


def get_store() -> InitiativeStore:
    global _STORE
    if _STORE is None:
        _STORE = InitiativeStore()
    return _STORE


async def tool_briefing(user_id: int = 0, permission_level: int = 0, store: Optional[InitiativeStore] = None) -> str:
    if permission_level > 0:
        return "❌ El briefing es solo del Creador."
    from reminders.timeparse import local_tz

    store = store or get_store()
    now = datetime.now(local_tz())
    sigs = await asyncio.to_thread(signals.gather, now, user_id, store)
    return briefing.morning(sigs, now)


async def tool_follow_topic(
    action: str = "list",
    topic: str = "",
    reason: str = "",
    permission_level: int = 0,
    store: Optional[InitiativeStore] = None,
) -> str:
    if permission_level > 0:
        return "❌ Solo el Creador elige qué temas investigo por mi cuenta."
    store = store or get_store()
    action = (action or "list").strip().lower()
    if action in ("add", "seguir", "agregar"):
        added = [
            t
            for t in [x.strip() for x in topic.replace(";", ",").split(",") if x.strip()]
            if await asyncio.to_thread(store.add_topic, t, reason)
        ]
        if not added:
            return "❌ ¿Qué tema sigo? Dámelo (puedes separar varios con comas)."
        return (
            f"🧭 Listo, sigo: {', '.join(f'**{t}**' for t in added)}. Lo investigaré por mi cuenta de vez en "
            "cuando y te cuento solo si encuentro algo que valga la pena."
        )
    if action in ("remove", "dejar", "quitar", "borrar"):
        ok = await asyncio.to_thread(store.remove_topic, topic)
        return f"🗑️ Dejé de seguir **{topic}**." if ok else f"❌ No estaba siguiendo '{topic}'."
    rows = await asyncio.to_thread(store.topics)
    if not rows:
        return "📭 No sigo ningún tema todavía. Dime 'sígueme <tema>' y empiezo."
    lines = ["🧭 **Temas que sigo por ti**"]
    for r in rows:
        last = datetime.fromtimestamp(r["last_researched"]).strftime("%d/%m") if r["last_researched"] else "aún no"
        why = f" · {r['reason']}" if r["reason"] else ""
        lines.append(f"- **{r['topic']}**{why} · última vez: {last}")
    return "\n".join(lines)
