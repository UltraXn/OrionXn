import asyncio
import logging
from datetime import datetime

import discord
from discord.ext import commands, tasks

import config
from dream_engine import dream_engine

logger = logging.getLogger("orionXn.cogs.dream")


class DreamCog(commands.Cog, name="Ciclo de Sueño & Consolidación"):
    """
    Cog responsable de la auto-curación, consolidación de memoria y poda de notas de Obsidian.
    Inspirado en la consolidación del sueño REM de los agentes de IA.
    """

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._last_dream_date = ""
        self.nightly_dream_scheduler.start()

    def cog_unload(self):
        self.nightly_dream_scheduler.cancel()

    @tasks.loop(minutes=30)
    async def nightly_dream_scheduler(self):
        """Disparador nocturno del ciclo de sueño a las 04:00 AM."""
        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        target_hour = getattr(config, "ORION_DREAM_HOUR", 4)  # 04:00 AM por defecto

        if now.hour != target_hour or self._last_dream_date == today_str:
            return

        self._last_dream_date = today_str
        logger.info("🌙 [Nightly Dream] Es hora de soñar (04:00 AM). Iniciando consolidación...")
        try:
            res = await asyncio.to_thread(asyncio.run, dream_engine.run_dream_cycle())
            logger.info(f"✨ [Nightly Dream] Ciclo nocturno completado con éxito: {res.get('elapsed_seconds')}s.")

            # Métricas y telemetría canalizadas a Dozzle (stdout)
            agy = res.get("agy_result", {})
            db = res.get("db_result", {})
            logger.info(
                f"🌙 [Nightly Dream Métricas] Duración: {res.get('elapsed_seconds')}s | "
                f"Tareas archivadas: {agy.get('archived_count', 0)} ({agy.get('saved_kb', 0)} KB) | "
                f"DB: {db.get('expired_facts_deactivated', 0)} hechos caducados (VACUUM aplicado) | "
                f"Grafo FTS5: {res.get('indexed_chunks', 0)} fragmentos re-indexados"
            )
        except Exception as e:
            logger.error(f"❌ Error en el ciclo nocturno de sueño: {e}")

    @nightly_dream_scheduler.before_loop
    async def before_nightly_scheduler(self):
        await self.bot.wait_until_ready()

    @commands.hybrid_command(
        name="dream", description="Ejecuta manualmente el ciclo de sueño y consolidación de memoria de OrionXn."
    )
    async def dream(self, ctx: commands.Context):
        """Ejecuta de forma inmediata el ciclo de sueño, poda de notas y saneamiento de SQLite."""
        user_id = ctx.author.id if ctx.author else ctx.interaction.user.id
        if user_id not in config.ADMIN_USER_IDS:
            msg = "❌ Solo los administradores pueden activar el ciclo de sueño y poda de memoria."
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)
            return

        if ctx.interaction:
            await ctx.interaction.response.defer(ephemeral=False)
            status_msg = None
        else:
            status_msg = await ctx.send(
                "🌙 *Orion entrando en ciclo de sueño... Podando tareas, saneando base de datos y re-indexando el Vault.*"
            )

        try:
            res = await asyncio.to_thread(asyncio.run, dream_engine.run_dream_cycle())
            agy = res.get("agy_result", {})
            db = res.get("db_result", {})

            embed = discord.Embed(
                title="✨ Ciclo de Sueño (Dream) Completado con Éxito", color=0x9B59B6, timestamp=datetime.utcnow()
            )
            embed.add_field(name="⏱️ Tiempo Transcurrido", value=f"`{res.get('elapsed_seconds')}s`", inline=True)
            embed.add_field(
                name="📦 Tareas Archivadas",
                value=f"`{agy.get('archived_count', 0)}` archivadas (`{agy.get('saved_kb', 0)} KB` ahorrados)",
                inline=True,
            )
            embed.add_field(
                name="📋 Tareas en Contexto", value=f"`{agy.get('kept_count', 0)}` tareas activas", inline=True
            )
            embed.add_field(
                name="🗄️ Base de Datos",
                value=f"VACUUM: ✅ | Hechos expirados: `{db.get('expired_facts_deactivated', 0)}`",
                inline=True,
            )
            embed.add_field(
                name="🧠 Grafo y FTS5", value=f"`{res.get('indexed_chunks', 0)}` fragmentos re-indexados", inline=True
            )
            embed.add_field(
                name="📄 Reporte en Vault", value="`Vault/30-Memoria-IA/Ultimo_Sueno_Orion.md`", inline=False
            )

            if ctx.interaction:
                await ctx.interaction.followup.send(embed=embed)
            else:
                await status_msg.edit(content="", embed=embed)
        except Exception as e:
            err_text = f"❌ Error ejecutando el ciclo de sueño: {e}"
            logger.error(err_text)
            if ctx.interaction:
                await ctx.interaction.followup.send(err_text)
            else:
                await status_msg.edit(content=err_text)


async def setup(bot: commands.Bot):
    await bot.add_cog(DreamCog(bot))
