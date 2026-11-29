"""
⏰ OrionXn Recordatorios y SLA Cog
- Cada 30 s revisa los recordatorios vencidos y avisa por DM a quien lo pidió (los que se
  repiten se reprograman solos).
- Cada SLA_CHECK_MINUTES lee los SLA de las notas del Vault y avisa al Creador cuando uno
  pasa a crítico (<6 h) o vencido. Un aviso por nivel: no repite.

Comandos: !recordatorios (tus pendientes), !sla (solo Creador).
Variables: SLA_ALERTS=0 apaga los avisos de SLA, SLA_CHECK_MINUTES (default 30).
"""

import asyncio
import logging
import os
import time
from datetime import datetime
from typing import List

import discord
from discord.ext import commands, tasks

import config
import telemetry
from identity.permissions import is_creator
from reminders import sla
from reminders.store import ReminderStore
from reminders.timeparse import local_tz, next_occurrence
from reminders.tool import get_store, pending_alerts, tool_reminder, tool_sla_status

logger = logging.getLogger("orionXn.cogs.reminders")

SLA_ENABLED = os.getenv("SLA_ALERTS", "1").strip().lower() not in ("0", "false", "no", "off")
SLA_MINUTES = max(5.0, float(os.getenv("SLA_CHECK_MINUTES", "30") or 30))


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


class RemindersCog(commands.Cog, name="Recordatorios"):
    """Recordatorios por DM y vigilancia de SLA de proyectos."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._reminder_loop.start()
        if SLA_ENABLED:
            self._sla_loop.change_interval(minutes=SLA_MINUTES)
            self._sla_loop.start()
        logger.info(
            "[RemindersCog] Iniciado (SLA %s, cada %.0f min).", "activo" if SLA_ENABLED else "apagado", SLA_MINUTES
        )

    def cog_unload(self):
        self._reminder_loop.cancel()
        self._sla_loop.cancel()

    async def _send_long(self, target, text: str):
        for part in _chunks(text):
            await target.send(part)

    # =========================================================================
    # COMANDOS
    # =========================================================================
    @commands.command(name="recordatorios", aliases=["pendientes", "reminders"])
    async def cmd_recordatorios(self, ctx: commands.Context):
        """Tus recordatorios pendientes (por DM)."""
        level = 0 if is_creator(ctx.author.id) else 1
        out = await tool_reminder("list", user_id=ctx.author.id, permission_level=level)
        await self._send_long(ctx.author, out)
        if ctx.guild is not None:
            await ctx.send("📬 Te los mandé por DM.")

    @commands.command(name="sla")
    async def cmd_sla(self, ctx: commands.Context, *, opcion: str = ""):
        """SLA de proyectos del Vault. '!sla todos' incluye cumplidos y cerrados."""
        if not is_creator(ctx.author.id):
            await ctx.send("❌ Solo el Creador.")
            return
        with telemetry.span("command", "sla", caller="discord"):
            out = await tool_sla_status("list", show_all=opcion.strip().lower() in ("todos", "all"), permission_level=0)
        await self._send_long(ctx.author, out)
        if ctx.guild is not None:
            await ctx.send("📬 Te lo mandé por DM.")

    # =========================================================================
    # RECORDATORIOS
    # =========================================================================
    @tasks.loop(seconds=30)
    async def _reminder_loop(self):
        try:
            await self.deliver_due()
        except Exception:
            logger.exception("[RemindersCog] Error entregando recordatorios")

    async def deliver_due(self, store: ReminderStore = None) -> int:
        store = store or get_store()
        due = await asyncio.to_thread(store.due)
        sent = 0
        for r in due:
            text = f"⏰ **Recordatorio:** {r['text']}\n_Dime 'listo #{r['id']}' o 'pospón #{r['id']} 15 min'._"
            delivered = False
            try:
                user = self.bot.get_user(r["user_id"]) or await self.bot.fetch_user(r["user_id"])
                await user.send(text)
                delivered = True
            except (discord.Forbidden, discord.NotFound, discord.HTTPException) as e:
                logger.warning("[RemindersCog] DM a %s falló (%s); probando el canal de origen.", r["user_id"], e)
                channel = self.bot.get_channel(r.get("channel_id") or 0)
                if channel is not None:
                    try:
                        await channel.send(f"<@{r['user_id']}> {text}")
                        delivered = True
                    except discord.HTTPException:
                        pass
            if not delivered:
                continue
            nxt = None
            if r.get("repeat"):
                due_dt = datetime.fromtimestamp(r["due_at"], tz=local_tz())
                nd = next_occurrence(due_dt, r["repeat"])
                while nd and nd.timestamp() <= time.time():
                    nd = next_occurrence(nd, r["repeat"])
                nxt = nd.timestamp() if nd else None
            await asyncio.to_thread(store.mark_notified, r["id"], nxt)
            sent += 1
        if sent:
            logger.info("[RemindersCog] %d recordatorio(s) entregado(s).", sent)
        return sent

    @_reminder_loop.before_loop
    async def _before_reminders(self):
        await self.bot.wait_until_ready()

    # =========================================================================
    # SLA
    # =========================================================================
    @tasks.loop(minutes=30)
    async def _sla_loop(self):
        try:
            await self.check_sla_once()
        except Exception:
            logger.exception("[RemindersCog] Error revisando SLA")

    async def check_sla_once(self, store: ReminderStore = None) -> int:
        """Avisa al Creador de los SLA que pasaron a crítico o vencido. Devuelve cuántos avisó."""
        store = store or get_store()
        now = datetime.now(local_tz())
        states = await asyncio.to_thread(store.sla_states)
        first_run = "__init__" not in states
        with telemetry.span("job", "sla.check", caller="scheduler") as sp:
            items = await asyncio.to_thread(sla.scan, None, now, states)
            alerts = pending_alerts(items, states, now)
            sp.set(items=len(items), alerts=len(alerts), first_run=first_run)
        if not alerts:
            if first_run:
                await asyncio.to_thread(store.sla_set, "__init__", level="init", notified_at=time.time())
            return 0
        if first_run:
            header = (
                f"⏱️ **Revisé los SLA de tus notas: {len(alerts)} ya estaban vencidos o críticos.** "
                "Te los muestro una vez; desde ahora solo te aviso cuando uno cambie de estado."
            )
        else:
            header = "⏱️ **SLA que necesitan tu atención**"
        lines = [header] + [f"- {sla.format_item(it, now)}" for it in alerts[:15]]
        if len(alerts) > 15:
            lines.append(f"… y {len(alerts) - 15} más. Escribe `!sla` para verlos todos.")
        lines.append("_Para cerrar uno: 'cierra el SLA <id>'. Para posponer: 'pospón el SLA <id> hasta el lunes'._")
        try:
            creator = self.bot.get_user(config.CREATOR_ID) or await self.bot.fetch_user(config.CREATOR_ID)
            await self._send_long(creator, "\n".join(lines))
        except discord.HTTPException as e:
            logger.warning("[RemindersCog] No se pudo avisar de los SLA: %s", e)
            return 0
        ts = time.time()
        if first_run:
            await asyncio.to_thread(store.sla_set, "__init__", level="init", notified_at=ts)
        for it in alerts:
            await asyncio.to_thread(store.sla_set, it.item_id, level=it.level, notified_at=ts)
        return len(alerts)

    @_sla_loop.before_loop
    async def _before_sla(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(120)  # no competir con el arranque del bot


async def setup(bot: commands.Bot):
    """Punto de entrada para carga dinámica de Cog en OrionXn."""
    await bot.add_cog(RemindersCog(bot))
