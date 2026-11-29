"""
OrionXn Discord Activity & Embedded App SDK Cog
100% Oficial, Legal y Conforme a los Términos de Servicio (ToS) de Discord.
Permite lanzar Discord Activities (Salas de Anime, Cine y Watch Parties sincronizadas en llamadas de voz).
"""

import logging
from typing import Dict, Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

import config

logger = logging.getLogger("orionXn.cogs.activity")

# Actividades de Visualización Oficiales de Discord
KNOWN_ACTIVITIES: Dict[str, Dict[str, str]] = {
    "orion_voice": {
        "id": getattr(config, "DISCORD_APPLICATION_ID", None) or "466739420553281565",
        "name": "OrionXn Voice Sanctuary",
        "emoji": "🔮",
        "desc": "Santuario interactivo de voz en tiempo real con Orbe reactivo y perfiles acústicos sensuales.",
    },
    "orion_custom": {
        "id": getattr(config, "DISCORD_APPLICATION_ID", None) or "466739420553281565",
        "name": "OrionXn Cinema & Anime Studio",
        "emoji": "🛰️",
        "desc": "Sala de visualización sincronizada de Anime y Películas en HD con React & Embedded SDK.",
    },
    "watch_together": {
        "id": "755600276941176913",
        "name": "YouTube Watch Together",
        "emoji": "📺",
        "desc": "Mira videos y trailers de YouTube sincronizados con todos en la llamada.",
    },
}

WATCH_TOGETHER_ID = "755600276941176913"


async def create_activity_invite(channel_id: int, application_id: str, bot_token: str) -> Optional[str]:
    """Crea una invitación oficial a una Embedded Application (Discord Activity) vía REST API v10."""
    url = f"https://discord.com/api/v10/channels/{channel_id}/invites"
    headers = {"Authorization": f"Bot {bot_token}", "Content-Type": "application/json"}

    target_app = application_id or WATCH_TOGETHER_ID

    for app_attempt in [target_app, WATCH_TOGETHER_ID]:
        payload = {
            "max_age": 21600,  # 6 horas (21600s)
            "max_uses": 0,  # Usos ilimitados
            "target_type": 2,  # 2 = EMBEDDED_APPLICATION
            "target_application_id": str(app_attempt),
        }

        async with aiohttp.ClientSession() as session:
            try:
                async with session.post(
                    url, json=payload, headers=headers, timeout=aiohttp.ClientTimeout(total=8.0)
                ) as resp:
                    if resp.status in (200, 201):
                        data = await resp.json()
                        code = data.get("code")
                        if code:
                            return f"https://discord.gg/{code}"
                    else:
                        err_text = await resp.text()
                        logger.warning(f"Intento con app {app_attempt} falló ({resp.status}): {err_text}")
            except Exception as e:
                logger.error(f"Excepción creando actividad de Discord: {e}")

        if app_attempt == WATCH_TOGETHER_ID:
            break

    return None


class ActivityLaunchView(discord.ui.View):
    def __init__(self, invite_url: str, activity_name: str, emoji: str):
        super().__init__(timeout=86400)
        self.add_item(
            discord.ui.Button(
                label=f"🚀 Entrar a {activity_name}", url=invite_url, style=discord.ButtonStyle.link, emoji=emoji
            )
        )


class ActivityCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    activity_group = app_commands.Group(
        name="activity", description="Salas de Anime y Cine sincronizadas con Discord Embedded App SDK"
    )

    @activity_group.command(name="launch", description="Inicia una Actividad interactiva en tu canal de voz.")
    @app_commands.describe(tipo="Tipo de actividad a iniciar")
    @app_commands.choices(
        tipo=[
            app_commands.Choice(name="🔮 OrionXn Voice Sanctuary (Orbe & Voz)", value="orion_voice"),
            app_commands.Choice(name="🌸 OrionXn Anime & Cinema Studio", value="orion_custom"),
            app_commands.Choice(name="📺 YouTube Watch Together", value="watch_together"),
        ]
    )
    async def activity_launch(self, interaction: discord.Interaction, tipo: Optional[str] = "orion_voice"):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message(
                "❌ Debes estar en un canal de voz para iniciar una Actividad.", ephemeral=True
            )
            return

        voice_channel = interaction.user.voice.channel
        act_info = KNOWN_ACTIVITIES.get(tipo, KNOWN_ACTIVITIES["orion_custom"])

        app_id = act_info["id"]
        if not app_id:
            app_id = str(self.bot.user.id)

        await interaction.response.defer()

        bot_token = getattr(config, "DISCORD_TOKEN", "") or getattr(config, "DISCORD_BOT_TOKEN", "")
        invite_url = await create_activity_invite(voice_channel.id, app_id, bot_token)

        if invite_url:
            embed = discord.Embed(
                title=f"{act_info['emoji']} {act_info['name']} — Sala Lista",
                description=(
                    f"Se ha creado la sala de visualización para **<#{voice_channel.id}>**.\n\n"
                    f"ℹ️ **Modo:** {act_info['desc']}\n"
                    f"🛡️ **Sincronización:** Discord Embedded App SDK Oficial."
                ),
                color=0xE91E63 if "Anime" in act_info["name"] else 0x5865F2,
            )
            embed.set_footer(text=f"Iniciado por {interaction.user.display_name} • Haz clic en el botón para entrar")

            view = ActivityLaunchView(invite_url, act_info["name"], act_info["emoji"])
            await interaction.followup.send(
                content=f"🚀 **Entrar a la Actividad:** {invite_url}", embed=embed, view=view
            )
        else:
            await interaction.followup.send(
                "⚠️ No se pudo generar la invitación a la Actividad.\n"
                "Verifica que el bot tenga el permiso `Crear Invitación Instantánea` en el canal de voz."
            )

    @activity_group.command(
        name="status", description="Muestra el estado del soporte de Discord Activities y Embedded App SDK."
    )
    async def activity_status(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="🛰️ OrionXn Anime & Voice Core",
            description=(
                "**OrionXn Media Core** opera en modo 100% oficial:\n\n"
                "🌸 **Anime Streaming & Watch Parties:** `/anime play <nombre>` o `/activity launch`\n"
                '🎙️ **Conversación de Voz en Tiempo Real:** `/join` y di *"Orion, [tu mensaje]"*\n'
                "🗣️ **Síntesis Neuronal:** EdgeTTS HD Multi-Región\n"
                "🛡️ **Seguridad:** Cero riesgo de baneo, 100% ToS-Compliant."
            ),
            color=0xE91E63,
        )
        embed.set_footer(text="OrionXn v2.1 • Sovereign & Legal")
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(ActivityCog(bot))
