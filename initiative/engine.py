"""El ciclo de iniciativa: decide si orion habla ahora y qué dice.

Una pasada (tick) hace como mucho UNA cosa, en este orden:
1. Horario de sueño -> nada.
2. Briefing de la mañana (una vez al día desde MORNING_HOUR).
3. Cierre de la noche (una vez al día desde EVENING_HOUR, solo si hay algo que decir).
4. Si pasó el espacio mínimo desde el último mensaje: la pregunta más importante pendiente.
5. Si no hay preguntas: curiosidad, investiga un tema que sigue Nero y le cuenta lo que encontró.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Optional, Set

from initiative import briefing, signals
from initiative.store import InitiativeStore

logger = logging.getLogger("orionXn.initiative")

SendFn = Callable[[str], Awaitable[bool]]
ResearchFn = Callable[[str, str], Awaitable[str]]


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _quiet_from_env() -> tuple:
    raw = os.getenv("INITIATIVE_QUIET", "23-8")
    try:
        a, b = (int(x) for x in raw.split("-"))
        return a % 24, b % 24
    except ValueError:
        return 23, 8


@dataclass
class Settings:
    quiet: tuple = field(default_factory=_quiet_from_env)
    morning_hour: int = field(default_factory=lambda: _env_int("INITIATIVE_MORNING_HOUR", 9))
    evening_hour: int = field(default_factory=lambda: _env_int("INITIATIVE_EVENING_HOUR", 21))
    min_gap_min: int = field(default_factory=lambda: _env_int("INITIATIVE_MIN_GAP_MIN", 45))
    curiosity_every_h: int = field(default_factory=lambda: _env_int("INITIATIVE_CURIOSITY_HOURS", 20))
    curiosity_hours: tuple = (11, 19)


def is_quiet(hour: int, quiet: tuple) -> bool:
    start, end = quiet
    if start == end:
        return False
    return (start <= hour or hour < end) if start > end else (start <= hour < end)


class Initiative:
    def __init__(
        self,
        send: SendFn,
        research: Optional[ResearchFn] = None,
        store: Optional[InitiativeStore] = None,
        creator_id: int = 0,
        settings: Optional[Settings] = None,
        extra_briefing: Optional[Callable[[], str]] = None,
        heartbeat_engine: Optional[Any] = None,
        curiosity_worker: Optional[Any] = None,
    ):
        self.send = send
        self.research = research
        self.store = store or InitiativeStore()
        self.creator_id = creator_id
        self.settings = settings or Settings()
        self.extra_briefing = extra_briefing
        from initiative.curiosity_worker import CuriosityWorker
        from initiative.heartbeat import HeartbeatEngine

        self.heartbeat_engine = heartbeat_engine if heartbeat_engine is not None else HeartbeatEngine()
        self.curiosity_worker = (
            curiosity_worker if curiosity_worker is not None else CuriosityWorker(research_fn=self.research)
        )
        self._curiosity_task: Optional[asyncio.Task] = None
        self._background_tasks: Set[asyncio.Task] = set()

    async def _run_curiosity_worker(self) -> None:
        try:
            if self.curiosity_worker:
                await self.curiosity_worker.process_next()
        except Exception as e:
            logger.warning("Error en tarea background de curiosidad: %s", e, exc_info=True)

    def _on_curiosity_done(self, task: asyncio.Task) -> None:
        self._background_tasks.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc:
                logger.error("Excepción no controlada en tarea background de curiosidad: %s", exc)

    async def _say(self, kind: str, key: str, text: str, now: datetime) -> bool:
        ok = await self.send(text)
        if ok:
            self.store.mark_said(key, kind, text.split("\n")[0], now.timestamp())
            self.store.set("last_proactive_at", str(now.timestamp()))
        return ok

    def build_morning(self, now: datetime) -> str:
        sigs = signals.gather(now, self.creator_id, self.store)
        extra = None
        if self.extra_briefing:
            try:
                extra = self.extra_briefing()
            except Exception as e:
                logger.debug("Extra del briefing falló: %s", e)
        return briefing.morning(sigs, now, extra)

    async def tick(self, now: Optional[datetime] = None) -> str:
        """Una pasada. Devuelve qué hizo: quiet, briefing, wrap, question, curiosity, gap o nothing."""
        from reminders.timeparse import local_tz

        now = (now or datetime.now(local_tz())).astimezone(local_tz())
        s = self.settings
        if is_quiet(now.hour, s.quiet):
            return "quiet"
        today = now.strftime("%Y-%m-%d")

        # 0. Heartbeat determinista (HEARTBEAT.md) & Curiosity Worker silencioso
        if self.heartbeat_engine:
            # Lee el Vault, SQLite y el deadman: fuera del event loop del bot (~0,3 s; varios segundos en frío)
            hb = await asyncio.to_thread(self.heartbeat_engine.evaluate)
            if (
                hb.should_notify_discord
                and hb.alert_message
                and await self._say(
                    "heartbeat_alert",
                    f"hb_alert:{today}:{now.hour}",
                    f"🚨 **[Alerta Heartbeat]** {hb.alert_message}",
                    now,
                )
            ):
                return "heartbeat_alert"
            if (
                hb.should_investigate_curiosity
                and self.curiosity_worker
                and s.curiosity_hours[0] <= now.hour < s.curiosity_hours[1]
                and (self._curiosity_task is None or self._curiosity_task.done())
            ):
                task = asyncio.create_task(self._run_curiosity_worker())
                self._curiosity_task = task
                self._background_tasks.add(task)
                task.add_done_callback(self._on_curiosity_done)
                await asyncio.sleep(0)

        if now.hour >= s.morning_hour and self.store.get("briefing_date") != today and now.hour < s.evening_hour:
            text = self.build_morning(now)
            if await self._say("briefing", f"briefing:{today}", text, now):
                self.store.set("briefing_date", today)
                return "briefing"
            return "nothing"

        sigs = signals.gather(now, self.creator_id, self.store)

        if now.hour >= s.evening_hour and self.store.get("wrap_date") != today:
            self.store.set("wrap_date", today)
            start_of_day = now.replace(hour=0, minute=0, second=0).timestamp()
            text = briefing.evening(sigs, self.store.said_since(start_of_day), now)
            if text and await self._say("wrap", f"wrap:{today}", text, now):
                return "wrap"

        last = float(self.store.get("last_proactive_at", "0") or 0)
        if now.timestamp() - last < s.min_gap_min * 60:
            return "gap"

        q = signals.due_question(sigs, self.store, now.timestamp())
        if q and await self._say(q.kind, q.key, f"🤔 {q.question}", now):
            return "question"

        if self.research and s.curiosity_hours[0] <= now.hour < s.curiosity_hours[1]:
            last_c = float(self.store.get("last_curiosity_at", "0") or 0)
            topics = self.store.topics()
            if topics and now.timestamp() - last_c >= s.curiosity_every_h * 3600:
                topic = topics[0]  # el que lleva más tiempo sin investigar
                self.store.set("last_curiosity_at", str(now.timestamp()))
                self.store.mark_researched(topic["id"], now.timestamp())
                question = f"Novedades recientes sobre {topic['topic']}"
                try:
                    report = await self.research(question, topic.get("reason") or "")
                except Exception as e:
                    logger.warning("Curiosidad falló para %r: %s", topic["topic"], e)
                    return "nothing"
                why = f" (lo sigues porque {topic['reason']})" if topic.get("reason") else ""
                text = f"🧭 **Estuve investigando por mi cuenta: {topic['topic']}**{why}\n\n{report}"
                if await self._say("curiosity", f"curiosity:{topic['id']}:{today}", text, now):
                    return "curiosity"
        return "nothing"
