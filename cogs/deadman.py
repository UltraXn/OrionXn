import logging

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
from deadman_sentinel import deadman_sentinel

logger = logging.getLogger("orionXn.cogs.deadman")


class DeadManCog(commands.Cog, name="Dead Man Sentinel"):
    """Centinela 24/7 de hombre muerto con alertas escalonadas y resguardo de infraestructura."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        if not self.dms_check_loop.is_running():
            self.dms_check_loop.start()

    def cog_unload(self):
        self.dms_check_loop.cancel()

    @tasks.loop(minutes=30)
    async def dms_check_loop(self):
        """Revisa periódicamente el estado del DMS y envía alertas escalonadas."""
        try:
            # Evaluar y disparar alertas escalonadas (25 días, 24 horas y protocolo a 30 días)
            await deadman_sentinel._check_deadman_timer(self.bot)
            status_summary = deadman_sentinel.get_status_summary()
            logger.debug(f"🛡️ [DMS Check] Estado actual: {status_summary}")
        except Exception as e:
            logger.error(f"Error en bucle de verificación DMS: {e}")

    @dms_check_loop.before_loop
    async def before_dms_check(self):
        await self.bot.wait_until_ready()

    @commands.hybrid_command(name="deadman", description="Gestiona o consulta el Centinela Dead Man's Switch 24/7.")
    @app_commands.describe(
        action="Acción a realizar (status, checkin, vacation, cancel, test)",
        days="Días de pausa si se elige vacation (por defecto 14)",
    )
    async def deadman(self, ctx: commands.Context, action: str = "status", days: int = 14):
        """Gestiona el Centinela Dead Man's Switch 24/7."""
        user_id = ctx.author.id if ctx.author else ctx.interaction.user.id
        act = action.strip().lower()

        if act in ["checkin", "alive", "latido"]:
            if user_id not in config.ADMIN_USER_IDS:
                msg = "❌ Solo el Creador (Nivel 0) puede registrar check-ins en el interruptor de hombre muerto."
                if ctx.interaction:
                    await ctx.interaction.response.send_message(msg, ephemeral=True)
                else:
                    await ctx.send(msg)
                return

            res = deadman_sentinel.record_heartbeat(user_id, source="discord_command")
            msg = (
                "💚 **Check-in exitoso:** Temporizador renovado a 30 días."
                if res
                else "❌ Error registrando el check-in."
            )
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)

        elif act in ["vacation", "vacaciones", "pausa"]:
            if user_id not in config.ADMIN_USER_IDS:
                msg = "❌ Solo el Creador (Nivel 0) puede activar el modo vacaciones."
                if ctx.interaction:
                    await ctx.interaction.response.send_message(msg, ephemeral=True)
                else:
                    await ctx.send(msg)
                return

            msg = deadman_sentinel.set_vacation(user_id, days=days)
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)

        elif act in ["cancel", "cancelar", "volvi"]:
            msg = deadman_sentinel.cancel_vacation(user_id)  # valida ADMIN_USER_IDS internamente
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)

        elif act in ["test", "dryrun", "simular"]:
            if user_id not in config.ADMIN_USER_IDS:
                msg = "❌ Solo el Creador (Nivel 0) puede ejecutar pruebas Dry-Run."
                if ctx.interaction:
                    await ctx.interaction.response.send_message(msg, ephemeral=True)
                else:
                    await ctx.send(msg)
                return

            if ctx.interaction:
                await ctx.interaction.response.defer(ephemeral=True)
                res = await deadman_sentinel.simulate_dry_run(self.bot, user_id)
                await ctx.interaction.followup.send(res, ephemeral=True)
            else:
                res = await deadman_sentinel.simulate_dry_run(self.bot, user_id)
                await ctx.send(res)

        else:
            status = deadman_sentinel.get_status_summary()
            embed = discord.Embed(
                title="🛡️ Centinela Dead Man's Switch (DMS 24/7)",
                description=f"**Estado del Temporizador:**\n`{status}`",
                color=0x2ECC71,
            )
            embed.add_field(
                name="Opciones de Uso",
                value="• `/deadman action:status` - Consulta tiempo restante.\n• `/deadman action:checkin` - Check-in manual (reinicia a 30 días).\n• `/deadman action:vacation days:14` - Pausa temporal por vacaciones.\n• `/deadman action:test` - Simulación Dry-Run al MD.",
                inline=False,
            )
            if ctx.interaction:
                await ctx.interaction.response.send_message(embed=embed)
            else:
                await ctx.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(DeadManCog(bot))
