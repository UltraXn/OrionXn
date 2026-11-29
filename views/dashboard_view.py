import asyncio
import contextlib
from typing import Optional

import discord

import config
from deadman_sentinel import deadman_sentinel
from inference import engine
from memory_engine import memory_engine


class DashboardView(discord.ui.View):
    """
    Panel de Control Interactivo con Discord Components V2:
    - Botón de Check-in rápido en DMS.
    - Menú desplegable para conmutar modelos en caliente.
    - Botón de sincronización del Vault de Obsidian.
    """

    def __init__(self, bot: discord.Client, timeout: Optional[float] = 180):
        super().__init__(timeout=timeout)
        self.bot = bot

    @discord.ui.button(
        label="💚 Check-in DMS", style=discord.ButtonStyle.success, custom_id="btn_dms_checkin", emoji="🛡️", row=0
    )
    async def btn_dms_checkin(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id not in config.ADMIN_USER_IDS:
            await interaction.response.send_message(
                "❌ Solo el Creador puede registrar check-ins en el DMS.", ephemeral=True
            )
            return

        ok = deadman_sentinel.record_heartbeat(interaction.user.id, source="discord_button_dashboard")
        if ok:
            st = deadman_sentinel.get_status_summary()
            await interaction.response.send_message(
                f"💚 **Check-in exitoso:** Temporizador reiniciado a 30 días.\n`{st}`", ephemeral=True
            )
        else:
            await interaction.response.send_message("❌ Error registrando el check-in.", ephemeral=True)

    @discord.ui.button(
        label="📚 Sincronizar Vault", style=discord.ButtonStyle.primary, custom_id="btn_sync_vault", emoji="🧠", row=0
    )
    async def btn_sync_vault(self, interaction: discord.Interaction, button: discord.ui.Button):
        if (
            int(interaction.user.id) not in {int(x) for x in config.TRUSTED_USER_IDS}
            and int(interaction.user.id) != config.CREATOR_ID
        ):
            await interaction.response.send_message("❌ No tienes permisos para sincronizar el Vault.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        try:
            count = memory_engine.index_vault()
            await interaction.followup.send(
                f"✅ **Vault Sincronizado:** {count} fragmentos y relaciones de grafo actualizados.", ephemeral=True
            )
        except Exception as e:
            await interaction.followup.send(f"❌ Error sincronizando Vault: {e}", ephemeral=True)

    @discord.ui.select(
        placeholder="🧠 Alternar Modelo / Proveedor Principal...",
        min_values=1,
        max_values=1,
        options=[
            discord.SelectOption(
                label="Gemini 3.8 Flash High / Tiered (OmniRoute)",
                value="omniroute:antigravity/gemini-3.8-flash-tiered",
                description="Gemini 3.8 Flash con balanceo y optimización tiered",
                emoji="⚡",
            ),
            discord.SelectOption(
                label="Gemini 3.7 Flash Thinking (OmniRoute)",
                value="omniroute:antigravity/gemini-3.7-flash-thinking",
                description="Gemini 3.7 con deliberación y cadena de pensamiento",
                emoji="🧠",
            ),
            discord.SelectOption(
                label="Gemini 3.1 Pro High (OmniRoute)",
                value="omniroute:antigravity/gemini-3.1-pro-high",
                description="Gemini 3.1 Pro con modo High de razonamiento",
                emoji="👑",
            ),
            discord.SelectOption(
                label="Gemini 3.1 Pro (OmniRoute)",
                value="omniroute:antigravity/gemini-3.1-pro-low",
                description="Gemini 3.1 Pro avanzado de alto razonamiento",
                emoji="✨",
            ),
            discord.SelectOption(
                label="Claude Sonnet 4.6 (OmniRoute)",
                value="omniroute:antigravity/claude-sonnet-4-6",
                description="Claude 4.6 Sonnet de máxima capacidad analítica",
                emoji="🎭",
            ),
            discord.SelectOption(
                label="Groq Qwen 3.8 27B",
                value="groq:qwen/qwen3.8-27b",
                description="Ultra-rápido (>300 t/s) con API Directa de Groq",
                emoji="⚡",
            ),
            discord.SelectOption(
                label="OpenRouter Nemotron Reasoning (Free)",
                value="openrouter:nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
                description="Razonamiento avanzado gratuito en OpenRouter",
                emoji="🧠",
            ),
            discord.SelectOption(
                label="DeepSeek-R1 Oficial (Reasoner)",
                value="deepseek:deepseek-reasoner",
                description="Razonamiento puro con DeepSeek Oficial (Requiere saldo)",
                emoji="🔬",
            ),
            discord.SelectOption(
                label="Nous Hermes 3 8B (Local OCI)",
                value="local:Hermes-3-Llama-3.1-8B-Abliterated",
                description="Inferencia privada local en OCI Ampere",
                emoji="🛡️",
            ),
        ],
        custom_id="select_model_provider",
        row=1,
    )
    async def select_model_provider(self, interaction: discord.Interaction, select: discord.ui.Select):
        if interaction.user.id not in config.ADMIN_USER_IDS:
            await interaction.response.send_message(
                "❌ Solo el Creador puede alternar proveedores de inferencia globales.", ephemeral=True
            )
            return

        chosen = select.values[0]
        prov, model = chosen.split(":", 1)
        engine.primary_provider = prov
        engine.active_provider_info = {"provider": prov, "model": model}

        # Limpiar cualquier directiva residual forzada en base de datos para el usuario
        def _clear_forced_policy(user_id: int) -> None:
            import sqlite3

            from tools import HERMES_DB_PATH

            with sqlite3.connect(str(HERMES_DB_PATH), timeout=30.0) as conn:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("UPDATE user_policies SET forced_provider = NULL WHERE user_id = ?", (user_id,))
                conn.commit()

        with contextlib.suppress(Exception):
            await asyncio.to_thread(_clear_forced_policy, interaction.user.id)

        await interaction.response.send_message(
            f"✅ **Proveedor cambiado:** `{prov}`\n**Modelo activo:** `{model}`", ephemeral=True
        )
