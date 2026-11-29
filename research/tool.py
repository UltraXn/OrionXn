"""Herramienta deep_research: modo rápido en línea, modo profundo en segundo plano con aviso por DM."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Set

from research import engine, web

logger = logging.getLogger("orionXn.research")

VAULT_SUBDIR = Path("20-Conocimiento") / "Investigaciones"
_RUNNING: Set[asyncio.Task] = set()


def pick_mode(depth: Optional[int] = None, mode: str = "") -> str:
    m = unicodedata.normalize("NFKD", str(mode or "")).encode("ascii", "ignore").decode().lower().strip()
    if m in engine.MODES:
        return m
    if m in ("deep", "fondo", "a fondo", "completo"):
        return "profundo"
    if m in ("quick", "fast", "breve"):
        return "rapido"
    try:
        return "profundo" if int(depth or 2) >= 3 else "rapido"
    except (TypeError, ValueError):
        return "rapido"


def _slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^\w\s-]", "", text).strip()
    return re.sub(r"\s+", " ", text)[:70] or "investigacion"


def save_to_vault(report: engine.Report, vault: Optional[Path] = None, now: Optional[datetime] = None) -> Optional[Path]:
    """Guarda el informe como nota en Vault/20-Conocimiento/Investigaciones/. Devuelve la ruta."""
    if vault is None:
        try:
            import config
            vault = Path(config.VAULT_DIR)
        except Exception:
            return None
    now = now or datetime.now()
    folder = vault / VAULT_SUBDIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{now:%Y-%m-%d} - {_slug(report.question)}.md"
    i = 2
    while path.exists():
        path = folder / f"{now:%Y-%m-%d} - {_slug(report.question)} ({i}).md"
        i += 1
    question = report.question.replace('"', "'")
    front = (
        "---\n"
        "tipo: investigacion\n"
        f"fecha: {now:%Y-%m-%d %H:%M:%S}\n"
        f'pregunta: "{question}"\n'
        f"modo: {report.mode}\n"
        f"fuentes: {len(report.sources)}\n"
        "tags: [investigacion, orion]\n"
        "---\n\n"
    )
    queries = "\n".join(f"- `{q}`" for q in report.queries)
    path.write_text(f"{front}# {report.question}\n\n{report.to_markdown()}\n## Búsquedas usadas\n{queries}\n", encoding="utf-8")
    return path


def _for_chat(report: engine.Report, saved: Optional[Path]) -> str:
    short_q = report.question if len(report.question) <= 140 else report.question[:137].rsplit(" ", 1)[0] + "..."
    head = f"🔬 **Investigación ({'a fondo' if report.mode == 'profundo' else 'rápida'}):** {short_q}\n\n"
    tail = f"\n\n_{len(report.sources)} fuentes leídas en {report.seconds:.0f} s"
    tail += f" · guardado en `{saved.name}`_" if saved else "_"
    return head + report.to_markdown().strip() + tail


async def _notify(user_id: int, channel_id: int, text: str) -> None:
    try:
        import tools
        bot = getattr(tools, "_DISCORD_BOT_INSTANCE", None)
    except Exception:
        bot = None
    if bot is None:
        logger.warning("Investigación lista pero no hay bot para avisar a %s", user_id)
        return

    try:
        from orion_bot import send_chunked_message
        user = bot.get_user(user_id) or await bot.fetch_user(user_id)
        if user is not None:
            await send_chunked_message(user, text, is_creator_private_dm=True)
            return
    except Exception as e:
        logger.warning("No pude mandar el DM de la investigación vía send_chunked_message (%s); probando el canal.", e)
        channel = bot.get_channel(channel_id) if channel_id else None
        if channel is not None:
            with contextlib.suppress(Exception):
                from orion_bot import send_chunked_message
                await send_chunked_message(channel, text, is_creator_private_dm=False)


async def research(question: str, mode: str = "rapido", permission_level: int = 0, context: str = "",
                   save: bool = True, deps: Optional[Dict] = None) -> str:
    """Corre la investigación y devuelve el texto para el chat (y la guarda en el Vault si es del Creador)."""
    deps = deps or {}
    scope: Any
    try:
        import telemetry
        scope = telemetry.span("job", "research.deep", mode=mode)
    except Exception:
        scope = contextlib.nullcontext()
    with scope as sp:
        report = await engine.run_research(
            question, mode,
            search=deps.get("search", web.search), fetch=deps.get("fetch", web.fetch), llm=deps.get("llm", web.llm),
            context=context,
        )
        saved = None
        if save and permission_level == 0 and report.sources:
            try:
                saved = await asyncio.to_thread(save_to_vault, report, deps.get("vault"))
            except Exception as e:
                logger.warning("No pude guardar la investigación en el Vault: %s", e)
        if sp is not None and hasattr(sp, "set"):
            sp.set(sources=len(report.sources), queries=len(report.queries), errors=len(report.errors))
    return _for_chat(report, saved)


async def tool_deep_research(topic: str, depth: Optional[int] = None, mode: str = "", user_id: int = 0,
                             channel_id: int = 0, permission_level: int = 0, background: Optional[bool] = None,
                             deps: Optional[Dict] = None) -> str:
    if permission_level > 1:
        return "❌ La investigación profunda es para el Creador y su círculo de confianza."
    question = (topic or "").strip()
    if len(question) < 4:
        return "❌ ¿Qué investigo? Dame el tema o la pregunta."
    chosen = pick_mode(depth, mode)
    run_bg = chosen == "profundo" if background is None else background
    if not run_bg or not user_id:
        return await research(question, chosen, permission_level, deps=deps)

    async def _job():
        try:
            text = await research(question, chosen, permission_level, deps=deps)
        except Exception as e:
            logger.exception("Investigación en segundo plano falló")
            text = f"❌ La investigación sobre '{question[:80]}' falló: {e}"
        await _notify(user_id, channel_id, text)

    task = asyncio.create_task(_job())
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)
    short_q = question if len(question) <= 100 else question[:97].rsplit(" ", 1)[0] + "..."
    return (f"🔬 Empecé a investigar a fondo **{short_q}**. Leo varias fuentes y te mando el informe por DM "
            "cuando termine (suele tardar 1 a 3 minutos).")
