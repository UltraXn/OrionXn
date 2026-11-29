"""Señales: lo que orion podría contar en el briefing o preguntar por iniciativa propia.

Cada colector es independiente y nunca rompe el ciclo: si una fuente falla, se salta.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, List, Optional

logger = logging.getLogger("orionXn.initiative")

# Días antes de volver a preguntar lo mismo, por tipo
COOLDOWN_DAYS = {"sla": 3, "node": 2, "job": 4, "topics": 14, "telemetry": 1}


@dataclass
class Signal:
    kind: str
    key: str
    priority: int
    line: str = ""  # cómo aparece en el briefing
    question: str = ""  # cómo lo pregunta por iniciativa (vacío = solo briefing)
    section: str = ""  # sección del briefing


def _tz():
    from reminders.timeparse import local_tz

    return local_tz()


def reminders_today(user_id: int, now: datetime) -> List[Signal]:
    from reminders.timeparse import describe
    from reminders.tool import get_store

    end = now.replace(hour=23, minute=59, second=59)
    out = []
    for r in get_store().list_open(user_id):
        due = datetime.fromtimestamp(r["due_at"], tz=now.tzinfo)
        if due <= end:
            when = "ya te avisé" if r["status"] == "avisado" else describe(due, now)
            out.append(
                Signal("reminder", f"rem:{r['id']}", 40, f"⏰ {r['text']} · {when} (`#{r['id']}`)", section="Hoy")
            )
    return out


def sla_signals(now: datetime) -> List[Signal]:
    from reminders import sla
    from reminders.tool import get_store

    states = get_store().sla_states()
    out = []
    for it in sla.scan(None, now, states):
        if it.level not in ("vencido", "crítico", "próximo"):
            continue
        line = sla.format_item(it, now)
        question = ""
        if it.level == "vencido":
            question = (
                f"El SLA **{it.project} · {it.phase}** está vencido. ¿Ya lo cumpliste (lo cierro), "
                f"lo pospongo, o quieres que te ayude a avanzarlo hoy? (`{it.item_id}`)"
            )
        prio = {"vencido": 60, "crítico": 70, "próximo": 30}[it.level]
        out.append(Signal("sla", f"sla:{it.item_id}", prio, line, question, section="SLA"))
    return out


def node_signals(now: datetime) -> List[Signal]:
    from nodes import catalog
    from nodes.presence import get_presence, humanize
    from nodes.tool import self_node_id

    presence = get_presence()
    here = self_node_id()
    out = []
    for node in catalog.nodes("nodo"):
        if node.node_id == here:
            out.append(
                Signal(
                    "node",
                    f"node:{node.node_id}",
                    5,
                    f"🟢 **{node.star}**: aquí estoy corriendo",
                    section="Constelación",
                )
            )
            continue
        st = presence.status(node.node_id, now=now.timestamp())
        out.append(
            Signal(
                "node", f"node:{node.node_id}", 5, f"{st['icon']} **{node.star}**: {st['text']}", section="Constelación"
            )
        )
        last = st.get("last_seen")
        if last and now.timestamp() - float(last) > 24 * 3600:
            out.append(
                Signal(
                    "node",
                    f"node-silent:{node.node_id}",
                    45,
                    "",
                    f"**{node.star}** ({node.node_id}) no da señales desde hace {humanize(now.timestamp() - float(last))}. "
                    "¿Está apagado a propósito o reviso qué le pasó?",
                )
            )
    return out


def job_signals(now: datetime) -> List[Signal]:
    from careers.tool import get_store

    store = get_store()
    out = []
    try:
        from careers.profile import load_profile

        min_score = load_profile().alert_min_score
    except Exception:
        min_score = 60
    cutoff = now - timedelta(days=1)

    def _recent(row) -> bool:
        try:
            return datetime.fromisoformat(row["first_seen"]) >= cutoff
        except (TypeError, ValueError):
            return False

    fresh = [r for r in store.by_status(["nueva"], 200) if _recent(r) and (r["score"] or 0) >= min_score]
    if fresh:
        best = max(fresh, key=lambda r: r["score"] or 0)
        out.append(
            Signal(
                "job",
                "jobs:fresh",
                20,
                f"💼 {len(fresh)} ofertas nuevas buenas en 24 h; la mejor: **{best['title']}** en {best['company']} ({best['score']} pts)",
                section="Empleo",
            )
        )
    out.extend(
        Signal(
            "job",
            f"job:{r['key']}",
            50,
            f"💼 Te interesó: **{r['title']}** en {r['company']}",
            f"Marcaste como interesante **{r['title']}** en {r['company']}. ¿Te preparo la postulación (CV adaptado y respuestas) o la descarto?",
            section="Empleo",
        )
        for r in store.by_status(["interesa"], 10)
    )
    return out


def telemetry_signals(now: datetime) -> List[Signal]:
    import telemetry
    from initiative.sre_triage import SreTriageEngine

    path = telemetry.db_path()
    if not path.exists():
        return []
    since = (now - timedelta(days=1)).astimezone().isoformat()[:19]
    with sqlite3.connect(str(path), timeout=30.0) as conn:
        rows = conn.execute(
            "SELECT kind, name, COUNT(*) FROM spans "
            "WHERE status != 'ok' AND ts >= ? "
            "AND (node IS NULL OR (node NOT LIKE 'DESKTOP-%' AND node NOT LIKE 'LAPTOP-%')) "
            "GROUP BY kind, name ORDER BY COUNT(*) DESC LIMIT 3",
            (since,),
        ).fetchall()
    if not rows:
        return []
    text = ", ".join(f"`{name}` ({n})" for _, name, n in rows)
    total = sum(n for *_, n in rows)

    triage = SreTriageEngine()
    actions = []
    for _, name, _ in rows:
        res = triage.analyze_logs(name, name)
        if res.action in ("restart", "wal_checkpoint", "quarantine"):
            actions.append(f"{name}->{res.action}")
    extra = f" [Triage: {', '.join(actions)}]" if actions else ""

    return [
        Signal(
            "telemetry",
            "telemetry:errors",
            15 if total < 10 else 35,
            f"⚠️ Fallos en 24 h: {text}{extra}",
            section="Salud",
        )
    ]


def topic_signals(store) -> List[Signal]:
    if store.topics():
        return []
    return [
        Signal(
            "topics",
            "topics:seed",
            25,
            "",
            "Quiero investigar cosas por mi cuenta para ti. ¿Qué temas te sigo? (tecnologías, noticias, "
            "empresas, precios...). Dime por ejemplo 'sígueme MCP y agentes' y me pongo.",
        )
    ]


def vault_signals(now: datetime) -> List[Signal]:
    from pathlib import Path

    from initiative.vault_janitor import VaultJanitor

    vault_dir = Path("Vault")
    if not vault_dir.exists():
        return []
    md_files = list(vault_dir.glob("*.md"))
    if not md_files:
        return []
    titles = [f.stem for f in md_files]
    janitor = VaultJanitor()
    opportunities = 0
    for f in md_files[:10]:
        with contextlib.suppress(Exception):
            content = f.read_text(encoding="utf-8")
            if opps := janitor.find_link_opportunities(content, titles):
                opportunities += len(opps)
    if opportunities:
        return [
            Signal(
                "vault",
                "vault:links",
                20,
                f"🧠 {opportunities} conexiones pendientes en el Vault",
                section="Segundo Cerebro",
            )
        ]
    return []


COLLECTORS: List[Callable] = [sla_signals, node_signals, job_signals, telemetry_signals, vault_signals]


def _collect_signal(fn: Callable, now: datetime) -> List[Signal]:
    try:
        return fn(now)
    except Exception as e:
        logger.debug("Colector de señales falló (%s): %s", getattr(fn, "__name__", fn), e)
        return []


def gather(now: datetime, creator_id: int, store) -> List[Signal]:
    out: List[Signal] = []
    for fn in [lambda n: reminders_today(creator_id, n), *COLLECTORS, lambda n: topic_signals(store)]:
        out.extend(_collect_signal(fn, now))
    return out


def due_question(signals: List[Signal], store, now: Optional[float] = None) -> Optional[Signal]:
    """La pregunta más importante que no se haya hecho dentro de su enfriamiento."""
    now = now if now is not None else time.time()
    for sig in sorted((s for s in signals if s.question), key=lambda s: -s.priority):
        last = store.said_at(sig.key)
        if last is None or now - last >= COOLDOWN_DAYS.get(sig.kind, 3) * 86400:
            return sig
    return None
