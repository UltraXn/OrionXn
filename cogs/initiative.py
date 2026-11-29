"""
🧭 OrionXn Iniciativa Cog
orion habla primero: briefing en la mañana, cierre en la noche, una pregunta a la vez cuando
nota algo pendiente (SLA vencido, nodo sin señal, oferta marcada) y curiosidad (investiga los
temas que sigue Nero y le cuenta lo que encontró). Modo libre: sin tope diario, respeta el
horario de sueño y un espacio mínimo entre mensajes. Reemplaza al briefing fijo de orion_bot.

Comandos (solo Creador): !briefing, !iniciativa (estado)
Variables: INITIATIVE=0 lo apaga, INITIATIVE_QUIET (default 23-8), INITIATIVE_MORNING_HOUR (9),
INITIATIVE_EVENING_HOUR (21), INITIATIVE_MIN_GAP_MIN (45), INITIATIVE_CURIOSITY_HOURS (20).
"""

import asyncio
import logging
import os
from datetime import datetime
from typing import List

import discord
from discord.ext import commands, tasks

import config
import telemetry
from identity.permissions import is_creator
from initiative.engine import Initiative, is_quiet
from initiative.tool import get_store, tool_briefing

logger = logging.getLogger("orionXn.cogs.initiative")

ENABLED = os.getenv("INITIATIVE", "1").strip().lower() not in ("0", "false", "no", "off")


def _chunks(text: str, size: int = 1900) -> List[str]:
    out, buf = [], ""
    for line in text.split("\n"):
        if len(buf) + len(line) + 1 > size and buf:
            out.append(buf)
            buf = ""
        buf += line + "\n"
    if buf.strip():
        out.append(buf)
    return out


def _host_status() -> str:
    """Estado del host y del Dead Man's Switch para el briefing (recortado)."""
    try:
        from deadman_sentinel import deadman_sentinel

        label = deadman_sentinel.get_status_summary()
        return f"**🛡️ Dead Man's Switch:** {label}"
    except Exception:
        try:
            import json

            from tools import tool_deadman_status

            data = json.loads(tool_deadman_status())
            label = data.get("label", "sin datos")
            return f"**🛡️ Dead Man's Switch:** {label}"
        except Exception:
            return ""


class InitiativeCog(commands.Cog, name="Iniciativa"):
    """orion habla primero."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.engine = Initiative(
            send=self._send_creator,
            research=self._research,
            store=get_store(),
            creator_id=getattr(config, "CREATOR_ID", 0),
            extra_briefing=_host_status,
        )
        if ENABLED:
            self._loop.start()
        logger.info("[InitiativeCog] Iniciado (%s).", "activo" if ENABLED else "apagado")

    def cog_unload(self):
        self._loop.cancel()

    async def _send_creator(self, text: str) -> bool:
        try:
            creator = self.bot.get_user(config.CREATOR_ID) or await self.bot.fetch_user(config.CREATOR_ID)
            for part in _chunks(text):
                await creator.send(part)
            return True
        except discord.HTTPException as e:
            logger.warning("[InitiativeCog] No pude hablarle al Creador: %s", e)
            return False

    async def _research(self, question: str, reason: str) -> str:
        from research.tool import research

        return await research(question, "rapido", permission_level=0, context=reason)

    @tasks.loop(minutes=10)
    async def _loop(self):
        try:
            with telemetry.span("job", "initiative.tick", caller="scheduler") as sp:
                did = await self.engine.tick()
                sp.set(did=did)
            if did not in ("quiet", "gap", "nothing"):
                logger.info("[InitiativeCog] Iniciativa: %s", did)
        except Exception:
            logger.exception("[InitiativeCog] Error en el ciclo de iniciativa")

    @_loop.before_loop
    async def _before(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(180)  # dejar que nodos y radar den señales primero

    @commands.command(name="briefing", aliases=["brief", "reporte"])
    async def cmd_briefing(self, ctx: commands.Context):
        """El briefing de ahora mismo (por DM)."""
        if not is_creator(ctx.author.id):
            await ctx.send("❌ Solo el Creador.")
            return
        out = await tool_briefing(ctx.author.id, 0)
        for part in _chunks(out):
            await ctx.author.send(part)
        if ctx.guild is not None:
            await ctx.send("📬 Te lo mandé por DM.")

    @commands.command(name="iniciativa")
    async def cmd_iniciativa(self, ctx: commands.Context):
        """Estado del motor de iniciativa."""
        if not is_creator(ctx.author.id):
            await ctx.send("❌ Solo el Creador.")
            return
        s = self.engine.settings
        store = self.engine.store
        last = float(store.get("last_proactive_at", "0") or 0)
        last_txt = datetime.fromtimestamp(last).strftime("%d/%m %H:%M") if last else "nunca"
        quiet_now = is_quiet(datetime.now().hour, s.quiet)

        # Heartbeat & curiosidades
        # evaluate() lee el Vault y SQLite: fuera del event loop
        hb = await asyncio.to_thread(self.engine.heartbeat_engine.evaluate) if self.engine.heartbeat_engine else None
        hb_txt = f"{hb.status} (Saliencia: {hb.salience})" if hb else "N/A"

        try:
            from initiative.curiosity import get_pending_curiosity

            pending_count = len(get_pending_curiosity(limit=50))
        except Exception:
            pending_count = 0

        lines = [
            f"🧭 **Iniciativa**: {'activa' if ENABLED and self._loop.is_running() else 'apagada'} (modo libre)",
            f"- Sueño: {s.quiet[0]}:00 a {s.quiet[1]}:00" + (" (ahora en silencio)" if quiet_now else ""),
            f"- Briefing {s.morning_hour}:00 · cierre {s.evening_hour}:00 · mínimo {s.min_gap_min} min entre mensajes",
            f"- Último mensaje por iniciativa: {last_txt}",
            f"- Temas que sigo: {len(store.topics())}",
            f"- 💓 Heartbeat: `{hb_txt}`",
            f"- 🧠 Semillas de curiosidad pendientes: `{pending_count}`",
        ]
        await ctx.send("\n".join(lines))

    @commands.command(name="heartbeat")
    async def cmd_heartbeat(self, ctx: commands.Context):
        """Inspección inmediata de salud del sistema según HEARTBEAT.md."""
        if not is_creator(ctx.author.id):
            await ctx.send("❌ Solo el Creador.")
            return
        if not self.engine.heartbeat_engine:
            await ctx.send("⚠️ HeartbeatEngine no disponible.")
            return
        hb = await asyncio.to_thread(self.engine.heartbeat_engine.evaluate)
        icon = "🚨" if hb.status == "ALERT" else "💓"
        msg = [
            f"{icon} **Heartbeat Report**: `{hb.status}`",
            f"- **Saliencia:** {hb.salience} / {self.engine.heartbeat_engine.salience_threshold}",
            f"- **Acción en Discord:** {'Notificar' if hb.should_notify_discord else 'Silencio'}",
            f"- **Curiosidades pendientes:** {hb.pending_curiosities}",
        ]
        if hb.alert_message:
            msg.append(f"- **Hallazgos:** {hb.alert_message}")
        await ctx.send("\n".join(msg))

    @commands.command(name="curiosidades", aliases=["curiosidad"])
    async def cmd_curiosidades(self, ctx: commands.Context):
        """Lista las semillas en curiosity_queue."""
        if not is_creator(ctx.author.id):
            await ctx.send("❌ Solo el Creador.")
            return
        try:
            from initiative.curiosity import list_curiosities

            items = list_curiosities(limit=10)
            if not items:
                await ctx.send("🧠 No hay semillas de curiosidad registradas.")
                return
            lines = ["🧠 **Cola de Curiosidad Cognitiva (Últimas 10)**:"]
            for it in items:
                status_icon = "⏳" if it["status"] == "pending" else ("🔬" if it["status"] == "investigating" else "✅")
                note_str = f" ➔ `{it['obsidian_note_path']}`" if it.get("obsidian_note_path") else ""
                lines.append(f"{status_icon} `#{it['id']}` **{it['topic']}** (Prio {it['priority']}){note_str}")
            await ctx.send("\n".join(lines))
        except Exception as e:
            await ctx.send(f"❌ Error consultando curiosidades: {e}")


async def setup(bot: commands.Bot):
    """Punto de entrada para carga dinámica de Cog en OrionXn."""
    await bot.add_cog(InitiativeCog(bot))
