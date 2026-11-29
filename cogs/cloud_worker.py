"""
🛰️ Orion Autonomous Cloud Worker Discord Cog
Control en vivo desde móvil (Discord) y observabilidad para el daemon de investigación
24/7 en OCI, reportando avances e hitos en tiempo real al canal #terminal-orion.
"""

import asyncio
import contextlib
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import discord
from discord import app_commands
from discord.ext import commands

import config
from coding_harness.safety import SecurityViolationError, redact_secrets
from coding_harness.tools_adapter import build_harness_task, get_shared_coding_worker
from identity.permissions import is_protected

logger = logging.getLogger("orionXn.cogs.cloud_worker")

# Fallback seguro para preset
try:
    from research.etsy_preset import ETSY_PRESET_NAME
except ImportError:
    ETSY_PRESET_NAME = "etsy_invitaciones"


def _render_progress_bar(completed: int, total: int, length: int = 10) -> str:
    """Renderiza una barra de progreso textual con bloques de alta visibilidad."""
    if total <= 0:
        return f"`{'░' * length}`"
    pct = max(0.0, min(1.0, completed / total))
    filled = round(pct * length)
    empty = max(0, length - filled)
    return f"`{'█' * filled}{'░' * empty}`"


def _format_elapsed_time(elapsed_sec: float) -> str:
    """Formatea segundos transcurridos en cadena legible HHh MMm SSs."""
    hrs = int(elapsed_sec // 3600)
    mins = int((elapsed_sec % 3600) // 60)
    secs = int(elapsed_sec % 60)
    return f"{hrs}h {mins}m {secs}s" if hrs > 0 else f"{mins}m {secs}s"


def _format_progress_text(completed: int, total: int) -> str:
    """Genera la barra gráfica de progreso y porcentaje."""
    bar = _render_progress_bar(completed, total)
    pct = (completed / total * 100) if total > 0 else 0.0
    return f"{bar} **{completed}/{total}** ({pct:.1f}%)"


def _safe_truncate(text: Any, max_len: int = 1000) -> str:
    """
    Trunca texto defensivamente para respetar los límites estrictos de Discord Embed.
    Garantiza que el resultado no supere max_len caracteres ni sea una cadena vacía.
    """
    if text is None:
        return "N/A"
    s = str(text).strip()
    if not s:
        return "N/A"
    if len(s) <= max_len:
        return s
    cut = 1000 if max_len == 1000 else max(0, max_len - 3)
    return f"{s[:cut]}..."


def format_status_embed(status_dict: Dict[str, Any]) -> discord.Embed:
    """
    Construye un Embed detallado con el estado actual de la investigación autónoma.
    Muestra barra de progreso, pasos completados/totales, paso actual, tokens,
    tiempo transcurrido, URLs verificadas y último checkpoint persistido.
    """
    job_id = _safe_truncate(status_dict.get("job_id", "desconocido"), 100)
    status = str(status_dict.get("status", "unknown")).lower()
    completed = int(status_dict.get("completed_steps", 0))
    total = int(status_dict.get("total_steps", 0))

    color_map = {
        "running": 0x00D2FF,
        "completed": 0x2ECC71,
        "paused": 0xF39C12,
        "aborted": 0xE74C3C,
        "failed": 0xE74C3C,
    }
    raw_goal = status_dict.get("goal", "Sin objetivo especificado")
    preset_suffix = f"\n**Preset:** `{status_dict['preset']}`" if status_dict.get("preset") else ""
    raw_desc = f"**Objetivo:** {raw_goal}{preset_suffix}"

    embed = discord.Embed(
        title=_safe_truncate(f"🛰️ Orion Cloud Worker • Estado [{job_id}]", 250),
        description=_safe_truncate(raw_desc, 4000),
        color=color_map.get(status, 0x7289DA),
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(
        name="📊 Progreso de Pasos",
        value=_safe_truncate(_format_progress_text(completed, total), 1000),
        inline=False,
    )
    current_step = _safe_truncate(status_dict.get("current_step", "N/A"), 990)
    embed.add_field(name="🎯 Paso Actual", value=f"`{current_step}`", inline=False)
    embed.add_field(name="⚡ Estado", value=_safe_truncate(f"`{status.upper()}`", 1000), inline=True)
    embed.add_field(
        name="⏱️ Tiempo",
        value=_safe_truncate(
            f"`{_format_elapsed_time(float(status_dict.get('elapsed_sec', 0.0)))}` / "
            f"`{float(status_dict.get('max_hours', 0.0)):.1f}h`",
            1000,
        ),
        inline=True,
    )
    embed.add_field(
        name="🧠 Tokens Consumidos",
        value=_safe_truncate(f"`{int(status_dict.get('tokens_used', 0)):,}`", 1000),
        inline=True,
    )
    embed.add_field(
        name="🔗 Fuentes Verificadas (HTTP 200)",
        value=_safe_truncate(f"`{int(status_dict.get('verified_urls_count', 0))}`", 1000),
        inline=True,
    )
    last_cp = _safe_truncate(status_dict.get("last_checkpoint", "N/A"), 990)
    embed.add_field(name="💾 Último Checkpoint", value=f"`{last_cp}`", inline=True)

    if err := status_dict.get("error_message") or status_dict.get("error"):
        embed.add_field(
            name="⚠️ Error / Detalle",
            value=f"```{_safe_truncate(err, 990)}```",
            inline=False,
        )

    embed.set_footer(text=_safe_truncate("Orion Autonomous Cloud Worker 24/7 • OCI", 2000))
    return embed


def format_milestone_embed(event: Dict[str, Any]) -> discord.Embed:
    """
    Construye un Embed para notificar la finalización de un hito o reporte
    generado por el Cloud Worker directamente en #terminal-orion.
    """
    event_type = event.get("type", "step_completed")
    job_id = _safe_truncate(event.get("job_id", "desconocido"), 100)
    step_code = _safe_truncate(event.get("step_code", "HITO"), 50)
    step_title = _safe_truncate(event.get("step_title", "Paso"), 100)

    if event_type == "job_completed":
        title, color = f"🏆 Orion Cloud Worker • Misión Finalizada [{job_id}]", 0x2ECC71
        default_desc = f"Hito alcanzado para el trabajo `{job_id}`."
    elif event_type == "job_started":
        title, color = f"🚀 Orion Cloud Worker • Investigación Iniciada [{job_id}]", 0x00D2FF
        default_desc = f"Investigación iniciada para el trabajo `{job_id}`."
    elif event_type == "job_paused_timeout":
        title, color = f"⏱️ Orion Cloud Worker • Pausado por Tiempo Máximo [{job_id}]", 0xF39C12
        default_desc = f"Trabajo `{job_id}` pausado por alcanzar el tiempo máximo."
    elif event_type == "job_failed":
        title, color = f"❌ Orion Cloud Worker • Error en Paso {step_code} [{job_id}]", 0xE74C3C
        default_desc = f"Fallo registrado en el trabajo `{job_id}`."
    else:
        title, color = f"🎯 Orion Cloud Worker • Hito {step_code}: {step_title}", 0x00E5FF
        default_desc = f"Hito alcanzado para el trabajo `{job_id}`."

    custom_desc = event.get("description")
    description = _safe_truncate(custom_desc or default_desc, 4000)

    embed = discord.Embed(
        title=_safe_truncate(title, 250),
        description=description,
        color=color,
        timestamp=datetime.now(timezone.utc),
    )
    target_file = _safe_truncate(event.get("target_file", "N/A"), 990)
    embed.add_field(name="📁 Archivo Generado", value=f"`{target_file}`", inline=False)

    if err := event.get("error_message") or event.get("error"):
        embed.add_field(
            name="⚠️ Causa del Error",
            value=f"```{_safe_truncate(err, 990)}```",
            inline=False,
        )

    completed = event.get("completed_steps", 0)
    total = event.get("total_steps", 0)
    embed.add_field(
        name="📊 Progreso",
        value=_safe_truncate(f"**{completed}/{total}** pasos", 1000),
        inline=True,
    )
    embed.add_field(
        name="🔗 Fuentes Verificadas (HTTP 200)",
        value=_safe_truncate(f"`{event.get('verified_sources', 0)}` fuentes", 1000),
        inline=True,
    )
    embed.add_field(name="🆔 Trabajo", value=_safe_truncate(f"`{job_id}`", 1000), inline=True)
    embed.set_footer(text=_safe_truncate("Orion Autonomous Cloud Worker 24/7 • OCI", 2000))
    return embed


def _resolve_research_preset_and_goal(prompt: str, preset: Optional[str] = None) -> Tuple[str, str]:
    """Normaliza el preset y objetivo de investigación."""
    clean = prompt.strip().lower()
    if clean in {"etsy", "etsy_invitaciones", "etsy invitaciones"} or preset == "etsy_invitaciones":
        return prompt, "etsy_invitaciones"
    return prompt, preset or ""


def _extract_channel_id(interaction: discord.Interaction) -> Optional[int]:
    """Extrae el channel_id de forma segura desde la interacción."""
    chan_id = getattr(interaction, "channel_id", None)
    if not isinstance(chan_id, int):
        chan = getattr(interaction, "channel", None)
        chan_id = getattr(chan, "id", None) if chan else None
    return chan_id if isinstance(chan_id, int) else None


class CloudWorkerCog(commands.Cog, name="Orion Autonomous Cloud Worker"):
    """Comandos y observabilidad de Discord para el Orion Autonomous Cloud Worker 24/7."""

    CREATOR_ID = config.CREATOR_ID

    orion_group = app_commands.Group(
        name="orion",
        description="Control del Orion Autonomous Cloud Worker 24/7 en OCI",
    )

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._worker: Optional[Any] = None
        self._running_tasks: Dict[str, asyncio.Task] = {}
        self._coding_job_channels: Dict[str, Optional[int]] = {}

    def _get_worker(self) -> Optional[Any]:
        """Obtiene o resuelve perezosamente la instancia compartida de OrionCloudWorker."""
        if self._worker is not None:
            return self._worker
        try:
            from orion_cloud_worker import get_shared_worker

            self._worker = get_shared_worker()
            return self._worker
        except Exception as e:
            logger.warning("orion_cloud_worker no disponible en este runtime: %s", e)
            return None

    def _is_authorized(self, user_id: int) -> bool:
        """Valida si el usuario es Creator (Nivel 0), Admin o Nivel 1 (Máxima Confianza)."""
        creator_id = getattr(config, "CREATOR_ID", self.CREATOR_ID)
        if user_id == creator_id:
            return True

        def _extract_ids(val: Any) -> List[int]:
            if isinstance(val, list | tuple | set):
                res = []
                for item in val:
                    with contextlib.suppress(ValueError, TypeError):
                        res.append(int(item))
                return res
            if isinstance(val, str):
                return [int(x.strip()) for x in val.split(",") if x.strip().isdigit()]
            return []

        admin_ids = _extract_ids(getattr(config, "ADMIN_USER_IDS", []))
        if user_id in admin_ids:
            return True

        level1_ids = _extract_ids(getattr(config, "LEVEL1_MAX_TRUST_USER_IDS", []))
        return user_id in level1_ids

    def _is_creator_level_zero(self, user_id: Any) -> bool:
        """Valida estrictamente Nivel 0 (Creador/Admin/Subagente Oficial), excluyendo Nivel 1+."""
        if isinstance(user_id, bool) or not isinstance(user_id, int):
            return False
        return bool(is_protected(user_id))

    def _get_coding_worker(self) -> Any:
        """Obtiene el CodingHarnessWorker compartido con puente de notificaciones hacia #terminal-orion."""
        return get_shared_coding_worker(notify_fn=self._on_coding_worker_event)

    def _track_coding_channel(self, job_id: str, channel_id: Optional[int]) -> None:
        """Registra el canal origen de un job acotado a un máximo de 200 entradas."""
        self._coding_job_channels.pop(job_id, None)
        self._coding_job_channels[job_id] = channel_id
        while len(self._coding_job_channels) > 200:
            oldest_key = next(iter(self._coding_job_channels))
            self._coding_job_channels.pop(oldest_key, None)

    async def _on_coding_worker_event(self, event_name: str, payload: Dict[str, Any]) -> None:
        """Traduce eventos de CodingHarnessWorker a embeds estándar en #terminal-orion."""
        job_id = str(payload.get("job_id") or "desconocido")
        channel_id = self._coding_job_channels.get(job_id)
        backend_name = str(payload.get("backend") or "native")

        event_type = "step_completed"
        step_code = event_name.upper()
        step_title = f"Coding Harness ({backend_name})"
        completed_steps = 0
        total_steps = 1
        description = redact_secrets(str(payload.get("message") or payload.get("summary") or payload.get("goal") or ""))
        error_msg = redact_secrets(str(payload.get("error"))) if payload.get("error") else None
        target_file = str(payload.get("commit_sha") or "coding_harness.db")

        if event_name == "job_queued":
            event_type = "job_started"
            step_code = "QUEUED"
            step_title = f"Coding Harness encolado ({backend_name})"
        elif event_name == "job_running":
            step_code = "RUNNING"
            step_title = f"Ejecutando en worktree aislado ({backend_name})"
        elif event_name == "event_verify_result":
            passed = bool((payload.get("payload") or {}).get("passed", True))
            event_type = "step_completed" if passed else "job_failed"
            step_code = "VERIFY"
            step_title = f"Verificación {'aprobada' if passed else 'fallida'}"
            if not passed and not error_msg:
                error_msg = description
        elif event_name in ("event_error", "job_abort_requested"):
            event_type = "job_failed"
            step_code = "ERROR" if event_name == "event_error" else "ABORT"
            if not error_msg:
                error_msg = description or "Abort requested"
            if event_name == "job_abort_requested":
                active_tasks = getattr(self._get_coding_worker(), "_active_tasks", None)
                active_task = active_tasks.get(job_id) if isinstance(active_tasks, dict) else None
                if active_task is None or active_task.done():
                    self._coding_job_channels.pop(job_id, None)
        elif event_name == "job_finished":
            status_val = str(payload.get("status") or "").lower()
            self._coding_job_channels.pop(job_id, None)
            if status_val == "completed":
                event_type = "job_completed"
                step_code = "COMPLETED"
                step_title = "Coding Harness completado"
                completed_steps = 1
            else:
                event_type = "job_failed"
                step_code = status_val.upper() or "FAILED"
                step_title = f"Coding Harness finalizó en estado {status_val}"
                if not error_msg:
                    error_msg = f"Final status: {status_val}"

        await self.notify_terminal_orion(
            {
                "type": event_type,
                "job_id": job_id,
                "channel_id": channel_id,
                "step_code": step_code,
                "step_title": step_title,
                "target_file": target_file,
                "completed_steps": completed_steps,
                "total_steps": total_steps,
                "verified_sources": 0,
                "description": description or None,
                "error": error_msg,
            }
        )

    async def cog_load(self):
        """Auto-reanuda trabajos incompletos en OCI al cargar el Cog y enlaza notificaciones."""
        worker = self._get_worker()
        if worker is None:
            return

        if hasattr(worker, "notify_fn"):
            orig_fn = worker.notify_fn

            async def _worker_notify(event: Dict[str, Any]):
                if orig_fn and callable(orig_fn):
                    try:
                        await orig_fn(event)
                    except Exception as ex:
                        logger.warning("Error en notify_fn previo: %s", ex)
                await self.notify_terminal_orion(event)

            worker.notify_fn = _worker_notify

        if hasattr(worker, "resume_incomplete_jobs"):
            try:
                task = asyncio.create_task(worker.resume_incomplete_jobs())
                self._running_tasks["__auto_resume__"] = task
                task.add_done_callback(lambda t: self._running_tasks.pop("__auto_resume__", None))
            except Exception as e:
                logger.warning("⚠️ [CloudWorkerCog] Error al programar reanudación de trabajos: %s", e)

    def cog_unload(self):
        """Cancela tareas asíncronas activas al descargar el cog."""
        for _jid, task in list(self._running_tasks.items()):
            if not task.done():
                task.cancel()
        self._running_tasks.clear()

    async def _resolve_channel_by_id(self, channel_id: Any) -> Optional[Any]:
        """Resuelve un canal por ID desde caché local o API de Discord."""
        if not channel_id:
            return None
        with contextlib.suppress(ValueError, TypeError):
            cid = int(str(channel_id).strip())
            ch = self.bot.get_channel(cid)
            if ch is not None:
                return ch
            if hasattr(self.bot, "fetch_channel"):
                with contextlib.suppress(Exception):
                    return await self.bot.fetch_channel(cid)
        return None

    def _find_terminal_channel_in_guilds(self) -> Optional[Any]:
        """Busca el canal de texto #terminal-orion en las guilds conectadas."""
        if not hasattr(self.bot, "guilds"):
            return None
        for guild in self.bot.guilds:
            for channel in getattr(guild, "text_channels", []):
                if getattr(channel, "name", "") == "terminal-orion":
                    return channel
        return None

    async def _send_creator_dm_fallback(self, embed: discord.Embed) -> bool:
        """Envía notificación directa al DM del Creador como último recurso."""
        creator_id = getattr(config, "CREATOR_ID", self.CREATOR_ID)
        if not creator_id:
            return False
        try:
            user = self.bot.get_user(creator_id)
            if user is None and hasattr(self.bot, "fetch_user"):
                with contextlib.suppress(Exception):
                    user = await self.bot.fetch_user(creator_id)
            if user is not None:
                await user.send(embed=embed)
                return True
        except Exception as ex:
            logger.warning("Fallo al enviar notificación DM al Creador: %s", ex)
        return False

    async def notify_terminal_orion(self, event: Dict[str, Any]) -> bool:
        """
        Enruta notificaciones de hito a #terminal-orion.
        Orden de resolución:
        1. ID en ORION_TERMINAL_CHANNEL_ID (env o config)
        2. Canal de texto con nombre 'terminal-orion' en guilds conectadas
        3. Fallback al canal originador de la petición (event['channel_id'])
        4. Fallback a DM directo con el Creador
        """
        try:
            embed = format_milestone_embed(event)

            # 1. ORION_TERMINAL_CHANNEL_ID
            env_cid = os.getenv("ORION_TERMINAL_CHANNEL_ID") or getattr(config, "ORION_TERMINAL_CHANNEL_ID", None)
            target = await self._resolve_channel_by_id(env_cid)

            # 2. Canal con nombre 'terminal-orion'
            if target is None:
                target = self._find_terminal_channel_in_guilds()

            # 3. Fallback a channel_id del evento
            if target is None:
                target = await self._resolve_channel_by_id(event.get("channel_id"))

            if target is not None:
                await target.send(embed=embed)
                return True

            # 4. Fallback a DM con Creator
            if await self._send_creator_dm_fallback(embed):
                return True

            logger.warning("No se pudo resolver canal para notificar evento de Orion Cloud Worker.")
            return False
        except Exception as e:
            logger.exception("Error en notify_terminal_orion: %s", e)
            return False

    # =========================================================================
    # SLASH COMMANDS (/orion ...)
    # =========================================================================

    def _launch_worker_background_job(self, worker: Any, job_id: str) -> None:
        """Lanza el trabajo en segundo plano y gestiona su ciclo de vida en _running_tasks."""
        task = asyncio.create_task(worker.run_job(job_id))
        self._running_tasks[job_id] = task

        def _on_done(t: asyncio.Task) -> None:
            self._running_tasks.pop(job_id, None)

        task.add_done_callback(_on_done)

    @orion_group.command(name="research", description="Inicia una investigación autónoma 24/7 en segundo plano")
    @app_commands.describe(
        prompt="Tema u objetivo de la investigación",
        max_hours="Tiempo máximo de ejecución en horas",
        preset="Preset opcional (ej. etsy_invitaciones)",
    )
    async def slash_research(
        self,
        interaction: discord.Interaction,
        prompt: str,
        max_hours: float = 6.0,
        preset: Optional[str] = None,
    ):
        if not self._is_authorized(interaction.user.id):
            await interaction.response.send_message(
                "❌ Acceso denegado. Solo el Creador, Administradores y Nivel 1 pueden iniciar investigaciones.",
                ephemeral=True,
            )
            return

        worker = self._get_worker()
        if worker is None:
            await interaction.response.send_message(
                "⚠️ El motor Orion Cloud Worker no está disponible en este nodo.",
                ephemeral=True,
            )
            return

        goal, resolved_preset = _resolve_research_preset_and_goal(prompt, preset)
        target_chan = _extract_channel_id(interaction)
        job_id = worker.create_job(
            goal=goal,
            max_hours=max_hours,
            preset=resolved_preset,
            requested_by=interaction.user.id,
            channel_id=target_chan,
        )
        self._launch_worker_background_job(worker, job_id)

        await self.notify_terminal_orion(
            {
                "type": "job_started",
                "job_id": job_id,
                "goal": goal,
                "preset": resolved_preset,
                "max_hours": max_hours,
                "channel_id": target_chan,
                "step_code": "INICIO",
                "step_title": f"Investigación autónoma iniciada: {goal[:80]}",
                "target_file": "worker_state.db",
                "completed_steps": 0,
                "total_steps": 7 if resolved_preset == "etsy_invitaciones" else 1,
                "verified_sources": 0,
            }
        )

        embed = discord.Embed(
            title="🛰️ Orion Cloud Worker • Investigación Encolada",
            description=_safe_truncate(f"Trabajo `{job_id}` iniciado exitosamente en OCI.", 4000),
            color=0x00D2FF,
        )
        embed.add_field(name="🎯 Objetivo", value=_safe_truncate(goal, 1000), inline=False)
        embed.add_field(name="⏱️ Límite", value=_safe_truncate(f"`{max_hours:.1f} horas`", 1000), inline=True)
        if resolved_preset:
            embed.add_field(name="🧬 Preset", value=_safe_truncate(f"`{resolved_preset}`", 1000), inline=True)
        embed.add_field(name="📢 Canal de Monitoreo", value="`#terminal-orion`", inline=True)
        embed.set_footer(text="Ejecución continua 24/7 en segundo plano")

        await interaction.response.send_message(embed=embed)

    @orion_group.command(
        name="status",
        description="Muestra el estado de la investigación activa o de un trabajo específico.",
    )
    @app_commands.describe(job_id="ID del trabajo a consultar (opcional, por defecto el activo)")
    async def slash_status(self, interaction: discord.Interaction, job_id: Optional[str] = None):
        worker = self._get_worker()
        if worker is None:
            await interaction.response.send_message(
                "⚠️ El motor Orion Cloud Worker no está disponible en este nodo.",
                ephemeral=True,
            )
            return

        status_data = worker.get_status(job_id)
        if not status_data or not status_data.get("job_id"):
            await interaction.response.send_message(
                "📋 No hay ninguna investigación activa o el ID no fue encontrado.",
                ephemeral=True,
            )
            return

        embed = format_status_embed(status_data)
        await interaction.response.send_message(embed=embed)

    @orion_group.command(
        name="pause",
        description="Pausa una investigación en curso y guarda un checkpoint seguro.",
    )
    @app_commands.describe(job_id="ID del trabajo a pausar (opcional)")
    async def slash_pause(self, interaction: discord.Interaction, job_id: Optional[str] = None):
        if not self._is_authorized(interaction.user.id):
            await interaction.response.send_message("❌ Acceso denegado.", ephemeral=True)
            return

        worker = self._get_worker()
        if worker is None:
            await interaction.response.send_message("⚠️ El motor Orion Cloud Worker no está disponible.", ephemeral=True)
            return

        if paused_id := worker.request_pause(job_id):
            await interaction.response.send_message(
                f"⏸️ Investigación `{paused_id}` pausada exitosamente. Checkpoint guardado en base de datos."
            )
        else:
            await interaction.response.send_message("⚠️ No hay ninguna investigación en curso para pausar.")

    @orion_group.command(
        name="resume",
        description="Reanuda una investigación pausada desde su último checkpoint.",
    )
    @app_commands.describe(job_id="ID del trabajo a reanudar (opcional)")
    async def slash_resume(self, interaction: discord.Interaction, job_id: Optional[str] = None):
        if not self._is_authorized(interaction.user.id):
            await interaction.response.send_message("❌ Acceso denegado.", ephemeral=True)
            return

        worker = self._get_worker()
        if worker is None:
            await interaction.response.send_message("⚠️ El motor Orion Cloud Worker no está disponible.", ephemeral=True)
            return

        resumed_id = worker.request_resume(job_id)
        if resumed_id:
            task = asyncio.create_task(worker.run_job(resumed_id))
            self._running_tasks[resumed_id] = task

            def _on_done(t: asyncio.Task):
                self._running_tasks.pop(resumed_id, None)

            task.add_done_callback(_on_done)
            await interaction.response.send_message(
                f"▶️ Investigación `{resumed_id}` reanudada. Continuando ejecución en segundo plano."
            )
        else:
            await interaction.response.send_message("⚠️ No hay investigación pausada pendiente para reanudar.")

    @orion_group.command(
        name="abort",
        description="Cancela y aborta una investigación activa.",
    )
    @app_commands.describe(job_id="ID del trabajo a abortar (opcional)")
    async def slash_abort(self, interaction: discord.Interaction, job_id: Optional[str] = None):
        if not self._is_authorized(interaction.user.id):
            await interaction.response.send_message("❌ Acceso denegado.", ephemeral=True)
            return

        worker = self._get_worker()
        if worker is None:
            await interaction.response.send_message("⚠️ El motor Orion Cloud Worker no está disponible.", ephemeral=True)
            return

        aborted_id = worker.request_abort(job_id)
        if aborted_id and aborted_id in self._running_tasks:
            task = self._running_tasks.pop(aborted_id)
            if not task.done():
                task.cancel()

        if aborted_id:
            await interaction.response.send_message(f"🛑 Investigación `{aborted_id}` abortada y cancelada.")
        else:
            await interaction.response.send_message("⚠️ No se encontró una investigación activa para abortar.")

    @orion_group.command(
        name="code",
        description="Ejecuta una tarea de programación autónoma en worktree Git aislado (solo Nivel 0)",
    )
    @app_commands.describe(
        goal="Objetivo técnico o tarea de programación a ejecutar",
        backend="Backend de ejecución (por defecto native)",
        repo_path="Ruta opcional del repositorio Git objetivo",
        auto_commit="Si es True, realiza commit automático en la rama del worktree tras aprobar verificación",
    )
    @app_commands.choices(
        backend=[
            app_commands.Choice(name="native", value="native"),
            app_commands.Choice(name="opencode", value="opencode"),
            app_commands.Choice(name="pi", value="pi"),
            app_commands.Choice(name="claude_code", value="claude_code"),
        ]
    )
    async def slash_code(
        self,
        interaction: discord.Interaction,
        goal: str,
        backend: Optional[app_commands.Choice[str]] = None,
        repo_path: Optional[str] = None,
        auto_commit: bool = False,
    ):
        if not self._is_creator_level_zero(interaction.user.id):
            await interaction.response.send_message(
                "❌ Acceso denegado. Solo el Creador (Nivel 0) puede ejecutar tareas del Coding Harness.",
                ephemeral=True,
            )
            return

        backend_val = (
            backend.value if isinstance(backend, app_commands.Choice) else (str(backend) if backend else "native")
        )
        try:
            task = build_harness_task(
                goal=goal,
                repo_path=repo_path,
                backend=backend_val,
                auto_commit=bool(auto_commit),
                permission_level=0,
                requester_id=interaction.user.id,
            )
        except (ValueError, SecurityViolationError) as exc:
            await interaction.response.send_message(
                f"⛔ Solicitud rechazada: {redact_secrets(str(exc))}",
                ephemeral=True,
            )
            return

        target_chan = _extract_channel_id(interaction)
        self._track_coding_channel(task.task_id, target_chan)
        coding_worker = self._get_coding_worker()
        try:
            job_id = await coding_worker.start_job(task)
        except Exception as exc:
            self._coding_job_channels.pop(task.task_id, None)
            await interaction.response.send_message(
                f"❌ Error encolando trabajo del Coding Harness: {redact_secrets(str(exc))}",
                ephemeral=True,
            )
            return

        safe_goal = redact_secrets(task.goal)
        embed = discord.Embed(
            title="💻 Orion Coding Harness • Trabajo Encolado",
            description=_safe_truncate(f"Trabajo `{job_id}` iniciado en worktree aislado.", 4000),
            color=0x00D2FF,
        )
        embed.add_field(name="🎯 Objetivo", value=_safe_truncate(safe_goal, 1000), inline=False)
        embed.add_field(name="⚙️ Backend", value=f"`{task.config.backend.value}`", inline=True)
        embed.add_field(name="🔒 Auto-Commit", value=f"`{task.config.auto_commit}`", inline=True)
        embed.add_field(name="📢 Canal de Monitoreo", value="`#terminal-orion`", inline=True)
        embed.set_footer(text="Solo Nivel 0 • Ejecución aislada en Git worktree")
        await interaction.response.send_message(embed=embed)

    # =========================================================================
    # COMANDOS CON PREFIJO (Fallback de Texto: !orion ...)
    # =========================================================================

    @commands.group(name="orion", invoke_without_command=True)
    async def cmd_orion(self, ctx: commands.Context):
        """Grupo de comandos de texto para el Orion Cloud Worker."""
        await ctx.send(
            "🛰️ **Orion Autonomous Cloud Worker**\n"
            "Comandos: `!orion research <prompt>`, `!orion code <objetivo>`, `!orion status [job_id]`, "
            "`!orion pause [job_id]`, `!orion resume [job_id]`, `!orion abort [job_id]`.\n"
            "También puedes usar los slash commands: `/orion research`, `/orion code`, `/orion status`, etc."
        )

    @cmd_orion.command(name="code")
    async def cmd_code(self, ctx: commands.Context, *, goal: str = ""):
        """Inicia una tarea del Coding Harness vía comando de texto (solo Nivel 0)."""
        if not self._is_creator_level_zero(ctx.author.id):
            await ctx.send("❌ Acceso denegado. Solo el Creador (Nivel 0) puede ejecutar tareas del Coding Harness.")
            return
        if not goal or not goal.strip():
            await ctx.send("⚠️ Debes proporcionar un objetivo técnico: `!orion code <objetivo>`")
            return
        try:
            task = build_harness_task(
                goal=goal,
                backend="native",
                permission_level=0,
                requester_id=ctx.author.id,
            )
        except (ValueError, SecurityViolationError) as exc:
            await ctx.send(f"⛔ Solicitud rechazada: {redact_secrets(str(exc))}")
            return

        chan_id = getattr(getattr(ctx, "channel", None), "id", None)
        self._track_coding_channel(task.task_id, chan_id if isinstance(chan_id, int) else None)
        coding_worker = self._get_coding_worker()
        try:
            job_id = await coding_worker.start_job(task)
        except Exception as exc:
            self._coding_job_channels.pop(task.task_id, None)
            await ctx.send(f"❌ Error encolando trabajo del Coding Harness: {redact_secrets(str(exc))}")
            return
        await ctx.send(
            f"💻 Trabajo de código `{job_id}` iniciado (backend=`{task.config.backend.value}`). "
            "Reportes en `#terminal-orion`."
        )

    @cmd_orion.command(name="research")
    async def cmd_research(self, ctx: commands.Context, *, prompt: str = ""):
        """Inicia una investigación vía comando de texto."""
        if not self._is_authorized(ctx.author.id):
            await ctx.send("❌ Acceso denegado.")
            return
        if not prompt:
            await ctx.send("⚠️ Debes proporcionar un tema u objetivo: `!orion research <tema>`")
            return

        clean_prompt = prompt.strip().lower()
        preset = "etsy_invitaciones" if clean_prompt in {"etsy", "etsy_invitaciones", "etsy invitaciones"} else ""

        worker = self._get_worker()
        if worker is None:
            await ctx.send("⚠️ Orion Cloud Worker no está disponible.")
            return

        job_id = worker.create_job(
            goal=prompt,
            max_hours=6.0,
            preset=preset,
            requested_by=ctx.author.id,
            channel_id=ctx.channel.id,
        )
        task = asyncio.create_task(worker.run_job(job_id))
        self._running_tasks[job_id] = task

        def _on_done(t: asyncio.Task):
            self._running_tasks.pop(job_id, None)

        task.add_done_callback(_on_done)
        await ctx.send(f"🛰️ Investigación iniciada con ID `{job_id}`. Reportes en `#terminal-orion`.")

    @cmd_orion.command(name="status")
    async def cmd_status(self, ctx: commands.Context, job_id: Optional[str] = None):
        """Consulta el estado vía comando de texto."""
        worker = self._get_worker()
        if worker is None:
            await ctx.send("⚠️ Orion Cloud Worker no está disponible.")
            return
        status_data = worker.get_status(job_id)
        if not status_data or not status_data.get("job_id"):
            await ctx.send("📋 No hay ninguna investigación activa o ID no encontrado.")
            return
        embed = format_status_embed(status_data)
        await ctx.send(embed=embed)

    @cmd_orion.command(name="pause")
    async def cmd_pause(self, ctx: commands.Context, job_id: Optional[str] = None):
        """Pausa una investigación vía comando de texto."""
        if not self._is_authorized(ctx.author.id):
            await ctx.send("❌ Acceso denegado.")
            return
        worker = self._get_worker()
        if worker is None:
            await ctx.send("⚠️ Orion Cloud Worker no disponible.")
            return
        if paused_id := worker.request_pause(job_id):
            await ctx.send(f"⏸️ Investigación `{paused_id}` pausada.")
        else:
            await ctx.send("⚠️ No hay investigación activa para pausar.")

    @cmd_orion.command(name="resume")
    async def cmd_resume(self, ctx: commands.Context, job_id: Optional[str] = None):
        """Reanuda una investigación vía comando de texto."""
        if not self._is_authorized(ctx.author.id):
            await ctx.send("❌ Acceso denegado.")
            return
        worker = self._get_worker()
        if worker is None:
            await ctx.send("⚠️ Orion Cloud Worker no disponible.")
            return
        resumed_id = worker.request_resume(job_id)
        if resumed_id:
            task = asyncio.create_task(worker.run_job(resumed_id))
            self._running_tasks[resumed_id] = task

            def _on_done(t: asyncio.Task):
                self._running_tasks.pop(resumed_id, None)

            task.add_done_callback(_on_done)
            await ctx.send(f"▶️ Investigación `{resumed_id}` reanudada.")
        else:
            await ctx.send("⚠️ No hay investigación pausada para reanudar.")

    @cmd_orion.command(name="abort")
    async def cmd_abort(self, ctx: commands.Context, job_id: Optional[str] = None):
        """Aborta una investigación vía comando de texto."""
        if not self._is_authorized(ctx.author.id):
            await ctx.send("❌ Acceso denegado.")
            return
        worker = self._get_worker()
        if worker is None:
            await ctx.send("⚠️ Orion Cloud Worker no disponible.")
            return
        aborted_id = worker.request_abort(job_id)
        if aborted_id and aborted_id in self._running_tasks:
            task = self._running_tasks.pop(aborted_id)
            if not task.done():
                task.cancel()
        if aborted_id:
            await ctx.send(f"🛑 Investigación `{aborted_id}` cancelada.")
        else:
            await ctx.send("⚠️ No se encontró investigación activa para abortar.")


async def setup(bot: commands.Bot):
    """Punto de entrada de Discord.py para cargar la extensión."""
    await bot.add_cog(CloudWorkerCog(bot))
