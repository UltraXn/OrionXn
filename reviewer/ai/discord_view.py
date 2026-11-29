"""Componentes de interfaz interactiva de Discord para feedback (§8.2 y §10.1 de docs/judgment_day_ai_design.md).

Proporciona botones interactivos persistentes (✅ Acepto / ❌ Rechazo) y modal de
retroalimentación para comentarios critical/major en los hilos de revisión.
Verifica que solo Nero (ADMIN_USER_IDS) pueda emitir veredictos.
"""

from __future__ import annotations

import asyncio

import discord

try:
    import config

    DEFAULT_ADMIN_IDS = getattr(config, "ADMIN_USER_IDS", [])
except ImportError:
    config = None  # type: ignore
    DEFAULT_ADMIN_IDS = []

from .feedback import FeedbackDB


class RejectModal(discord.ui.Modal, title="Rechazar hallazgo (Falso Positivo)"):
    reason_input = discord.ui.TextInput(
        label="Motivo del rechazo / aprendizaje",
        style=discord.TextStyle.paragraph,
        placeholder="Ej: En este repo los cogs ya validan permisos en la tool...",
        required=True,
        max_length=500,
    )

    def __init__(self, comment_id: str, feedback_db: FeedbackDB, parent_view: ReviewFeedbackView):
        super().__init__()
        self.comment_id = comment_id
        self.feedback_db = feedback_db
        self.parent_view = parent_view

    async def on_submit(self, interaction: discord.Interaction):
        if not self.parent_view._is_admin(interaction.user.id):
            await interaction.response.send_message(
                "❌ Solo Nero puede aceptar o rechazar hallazgos de revisión.",
                ephemeral=True,
            )
            return

        reason = self.reason_input.value.strip()
        await asyncio.to_thread(
            self.feedback_db.record_feedback,
            comment_id=self.comment_id,
            state="rejected",
            reason=reason,
            responder=interaction.user.name,
        )

        for item in self.parent_view.children:
            item.disabled = True

        msg = f"❌ **Hallazgo rechazado por {interaction.user.name}**\n*Motivo:* {reason}\n*(Aprendizaje registrado en el sistema)*"
        await interaction.response.edit_message(content=msg, view=self.parent_view)


class ReviewFeedbackView(discord.ui.View):
    """Vista interactiva con botones para aceptar o rechazar un hallazgo en Discord."""

    def __init__(
        self,
        comment_id: str,
        feedback_db: FeedbackDB | None = None,
        admin_user_ids: list[int | str] | None = None,
    ):
        super().__init__(timeout=None)
        self.comment_id = comment_id
        self.feedback_db = feedback_db or FeedbackDB()
        if admin_user_ids is not None:
            self.admin_user_ids = list(admin_user_ids)
        elif config is not None and hasattr(config, "ADMIN_USER_IDS"):
            self.admin_user_ids = list(config.ADMIN_USER_IDS)
        else:
            self.admin_user_ids = list(DEFAULT_ADMIN_IDS)

        # Configurar botones
        self.btn_accept = discord.ui.Button(
            label="✅ Acepto",
            style=discord.ButtonStyle.success,
            custom_id=f"jd_acc_{comment_id}",
        )
        self.btn_accept.callback = self.accept_callback
        self.add_item(self.btn_accept)

        self.btn_reject = discord.ui.Button(
            label="❌ Rechazo",
            style=discord.ButtonStyle.danger,
            custom_id=f"jd_rej_{comment_id}",
        )
        self.btn_reject.callback = self.reject_callback
        self.add_item(self.btn_reject)

    def _is_admin(self, user_id: int | str) -> bool:
        """Verifica si user_id está en la lista de administradores (soporta int y str)."""
        uid_str = str(user_id)
        return any(str(admin_id) == uid_str for admin_id in self.admin_user_ids)

    async def accept_callback(self, interaction: discord.Interaction):
        """Manejador para el botón de aceptación."""
        if not self._is_admin(interaction.user.id):
            await interaction.response.send_message(
                "❌ Solo Nero puede aceptar o rechazar hallazgos de revisión.",
                ephemeral=True,
            )
            return

        await asyncio.to_thread(
            self.feedback_db.record_feedback,
            comment_id=self.comment_id,
            state="accepted",
            reason="Aceptado desde Discord",
            responder=interaction.user.name,
        )

        for item in self.children:
            item.disabled = True

        msg = f"✅ **Hallazgo aceptado por {interaction.user.name}**."
        if not interaction.response.is_done():
            await interaction.response.edit_message(content=msg, view=self)
        else:
            await interaction.followup.send(msg, ephemeral=True)

    async def reject_callback(self, interaction: discord.Interaction):
        """Manejador para el botón de rechazo (abre Modal de motivo)."""
        if not self._is_admin(interaction.user.id):
            await interaction.response.send_message(
                "❌ Solo Nero puede aceptar o rechazar hallazgos de revisión.",
                ephemeral=True,
            )
            return

        modal = RejectModal(
            comment_id=self.comment_id,
            feedback_db=self.feedback_db,
            parent_view=self,
        )
        await interaction.response.send_modal(modal)
