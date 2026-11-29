"""OrionXn eRank Automated Reporter Cog.

Schedules periodic eRank keyword intelligence runs, syncs Markdown reports
into Google NotebookLM, delivers rich Embeds + attachments via DM to Nero
and Mochi, and exposes `/erank` slash commands to configure the schedule,
manage keywords, run on-demand reports, and query NotebookLM.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
from identity.permissions import static_level
from orion_tools import erank_reporter, notebooklm_bridge
from orion_tools.erank_client import ErankAuthError, ErankClient, ErankError, session_diagnostics

logger = logging.getLogger("orionXn.cogs.erank_reporter")

EMBED_COLOR_OK = 0x00C896
EMBED_COLOR_WARN = 0xFFAA00
EMBED_COLOR_INFO = 0x3B82F6

FREQUENCY_CHOICES = [
    app_commands.Choice(name="📅 Semanal (Recomendado)", value="weekly"),
    app_commands.Choice(name="☀️ Diario", value="daily"),
    app_commands.Choice(name="🔁 Cada N días", value="every_n_days"),
    app_commands.Choice(name="⏸️ Pausar envíos automáticos", value="pause"),
]

WEEKDAY_CHOICES = [
    app_commands.Choice(name=name, value=idx) for idx, name in enumerate(erank_reporter.WEEKDAY_NAMES_ES)
]

COUNTRY_CHOICES = [
    app_commands.Choice(name="🇺🇸 Estados Unidos (USA)", value="USA"),
    app_commands.Choice(name="🇬🇧 Reino Unido (GBR)", value="GBR"),
    app_commands.Choice(name="🇨🇦 Canadá (CAN)", value="CAN"),
    app_commands.Choice(name="🇦🇺 Australia (AUS)", value="AUS"),
    app_commands.Choice(name="🇪🇸 España (ESP)", value="ESP"),
]

KEYWORD_ACTION_CHOICES = [
    app_commands.Choice(name="📋 Ver lista actual", value="list"),
    app_commands.Choice(name="➕ Agregar keywords", value="add"),
    app_commands.Choice(name="➖ Quitar keywords", value="remove"),
    app_commands.Choice(name="🔄 Reemplazar lista completa", value="replace"),
]


def _is_authorized(user_id: int) -> bool:
    return static_level(user_id) in (0, 1)


def build_report_embed(run_data: Dict[str, Any], cfg: Dict[str, Any]) -> discord.Embed:
    """Build a scannable Discord Embed summarizing an eRank automated report."""
    date_label = run_data.get("date_label", "hoy")
    country = run_data.get("country", "USA")
    top_opps = run_data.get("top_opportunities", [])[:6]
    deltas = run_data.get("deltas", [])[:4]
    nlm_sync = run_data.get("notebooklm_sync") or {}
    quota = run_data.get("quota") or {}

    embed = discord.Embed(
        title=f"📊 Informe eRank Etsy Invitaciones — {date_label} ({country})",
        description=(
            f"Semillas analizadas: {', '.join(f'`{k}`' for k in run_data.get('seed_keywords', []))}\n"
            f"Programación actual: **{erank_reporter.describe_schedule(cfg)}**"
        ),
        color=EMBED_COLOR_OK,
    )

    if top_opps:
        opp_lines = []
        for idx, row in enumerate(top_opps, start=1):
            ctr_s = f"{row['ctr']}%" if row.get("ctr") else "N/D"
            opp_lines.append(
                f"**{idx}. `{row['keyword']}`**\n"
                f"   🔍 {row['searches']:,} búsq · 🖱️ {row['clicks']:,} clics ({ctr_s}) · ⚔️ {row['competition']:,} comp"
            )
        embed.add_field(
            name="💎 Top Oportunidades (Demanda vs Competencia)",
            value="\n".join(opp_lines)[:1024],
            inline=False,
        )
    else:
        embed.add_field(
            name="💎 Top Oportunidades",
            value="No se encontraron resultados con volumen suficiente en esta corrida.",
            inline=False,
        )

    if deltas:
        delta_lines = [
            f"• `{d['keyword']}`: {d['searches']:,} ({d['delta_searches']:+,} búsq) · {d['delta_competition']:+,} comp"
            for d in deltas
        ]
        embed.add_field(
            name="📈 Cambios vs Informe Anterior",
            value="\n".join(delta_lines)[:1024],
            inline=False,
        )

    nb_id = cfg.get("notebooklm_id", notebooklm_bridge.DEFAULT_ETSY_NOTEBOOK_ID)
    nb_url = notebooklm_bridge.notebook_url(nb_id)
    if nlm_sync.get("ok"):
        nlm_text = f"✅ Subido automáticamente como `{nlm_sync.get('title')}`\n[Abrir Cuaderno NotebookLM]({nb_url})"
    elif nlm_sync.get("skipped"):
        nlm_text = f"⏭️ Sincronización desactivada ([Abrir Cuaderno]({nb_url}))"
    else:
        nlm_text = (
            f"⚠️ Falló subida a NotebookLM: {str(nlm_sync.get('error', 'error'))[:160]}\n[Abrir Cuaderno]({nb_url})"
        )

    embed.add_field(name="📓 NotebookLM", value=nlm_text, inline=False)

    embed.add_field(name="💳 Cuota eRank", value=f"{erank_reporter.format_daily_quota(quota)} diarias", inline=True)
    embed.add_field(name="📁 CSVs guardados", value=str(len(run_data.get("csv_paths", []))), inline=True)

    embed.set_footer(
        text="Pregúntame en este chat por cualquier keyword o usa /erank ask para consultar todo el NotebookLM."
    )
    return embed


class ErankReporterCog(commands.Cog, name="eRankReporter"):
    """Informes periódicos de eRank por DM a Nero y Mochi + sincronización con NotebookLM."""

    erank_group = app_commands.Group(
        name="erank",
        description="Informes automáticos de eRank, schedule, keywords y consultas a NotebookLM.",
    )

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._run_lock = asyncio.Lock()
        self._auth_alert_sent = False
        self._scheduler_loop.start()
        self._keepalive_loop.start()
        logger.info("[ErankReporterCog] Iniciado (schedule cada 5 min · keep-alive sesión cada 45 min).")

    async def cog_unload(self):
        self._scheduler_loop.cancel()
        self._keepalive_loop.cancel()

    async def _send_report_to_recipients(
        self,
        run_data: Dict[str, Any],
        cfg: Dict[str, Any],
    ) -> List[str]:
        embed = build_report_embed(run_data, cfg)
        report_path = Path(run_data["report_path"]) if run_data.get("report_path") else None
        recipients = cfg.get("recipients") or [config.CREATOR_ID, erank_reporter.MOCHI_USER_ID]
        delivery_log: List[str] = []

        for uid in recipients:
            try:
                user = self.bot.get_user(int(uid)) or await self.bot.fetch_user(int(uid))
                if not user:
                    delivery_log.append(f"⚠️ Usuario {uid} no encontrado")
                    continue
                dm = user.dm_channel or await user.create_dm()
                files = (
                    [discord.File(str(report_path), filename=report_path.name)]
                    if report_path and report_path.is_file()
                    else []
                )
                await dm.send(embed=embed, files=files)
                delivery_log.append(f"✅ DM enviado a {user.name} (`{uid}`)")
            except discord.Forbidden:
                delivery_log.append(f"⚠️ DMs bloqueados para `{uid}`")
            except Exception as exc:
                logger.error("[ErankReporterCog] Error enviando DM a %s: %s", uid, exc)
                delivery_log.append(f"❌ Error DM `{uid}`: {exc}")
        return delivery_log

    async def _notify_auth_expired(self, detail: str) -> None:
        if self._auth_alert_sent:
            return
        try:
            creator = self.bot.get_user(config.CREATOR_ID) or await self.bot.fetch_user(config.CREATOR_ID)
            if not creator:
                return
            dm = creator.dm_channel or await creator.create_dm()
            embed = discord.Embed(
                title="⚠️ Sesión de eRank expirada",
                description=(
                    f"La sesión de eRank requiere renovación:\n`{detail[:300]}`\n\n"
                    "Cierra Opera GX 3 segundos y corre en Windows:\n"
                    "```bash\n.venv\\Scripts\\python.exe scripts/extract_erank_session.py --push-oci\n```"
                ),
                color=EMBED_COLOR_WARN,
            )
            await dm.send(embed=embed)
            self._auth_alert_sent = True
        except Exception as exc:
            logger.warning("[ErankReporterCog] No se pudo notificar expiración de sesión: %s", exc)

    async def execute_and_broadcast(self, force_sync_nlm: Optional[bool] = None) -> Dict[str, Any]:
        """Run the eRank batch pipeline once under lock and DM all recipients."""
        async with self._run_lock:
            cfg = erank_reporter.load_schedule_config()
            run_data = await erank_reporter.run_erank_report_pipeline(
                cfg,
                sync_notebooklm=force_sync_nlm,
            )
            refreshed_cfg = erank_reporter.load_schedule_config()
            delivery = await self._send_report_to_recipients(run_data, refreshed_cfg)
            run_data["delivery"] = delivery
            return run_data

    # =========================================================================
    # BACKGROUND SCHEDULER LOOP
    # =========================================================================

    @tasks.loop(minutes=5)
    async def _scheduler_loop(self):
        try:
            cfg = erank_reporter.load_schedule_config()
            if not erank_reporter.is_schedule_due(cfg):
                return
            logger.info(
                "[ErankReporterCog] Schedule vencido (%s). Iniciando informe eRank...",
                erank_reporter.describe_schedule(cfg),
            )
            run_data = await self.execute_and_broadcast()
            logger.info(
                "[ErankReporterCog] Informe completado: %s | Entregas: %s",
                run_data.get("report_path"),
                ", ".join(run_data.get("delivery", [])),
            )
        except ErankAuthError as auth_err:
            logger.warning("[ErankReporterCog] Sesión de eRank expirada: %s", auth_err)
            await self._notify_auth_expired(str(auth_err))
        except Exception as exc:
            logger.exception("[ErankReporterCog] Error inesperado en loop programado: %s", exc)

    @_scheduler_loop.before_loop
    async def _before_scheduler_loop(self):
        await self.bot.wait_until_ready()

    @tasks.loop(minutes=45)
    async def _keepalive_loop(self):
        """Mantiene viva la sesión de Laravel en eRank (0 gasto de cuota) y persiste cookies rotadas."""
        diag = session_diagnostics()
        if not (diag["has_sid"] and diag["has_xsrf"]):
            return
        try:
            client = ErankClient()
            res = await client.keep_alive()
            self._auth_alert_sent = False
            daily = res.get("daily", {}) if isinstance(res, dict) else {}
            logger.debug(
                "[ErankReporterCog] Keep-alive OK (cuota %s/%s · remember=%s).",
                daily.get("remaining", "?"),
                daily.get("limit", "?"),
                res.get("has_remember_cookie"),
            )
        except ErankAuthError as auth_err:
            logger.warning("[ErankReporterCog] Keep-alive detectó sesión expirada: %s", auth_err)
            await self._notify_auth_expired(str(auth_err))
        except Exception as exc:
            logger.warning("[ErankReporterCog] Keep-alive falló temporalmente: %s", exc)

    @_keepalive_loop.before_loop
    async def _before_keepalive_loop(self):
        await self.bot.wait_until_ready()

    # =========================================================================
    # SLASH COMMANDS (/erank ...)
    # =========================================================================

    @erank_group.command(
        name="schedule", description="Configura frecuencia, día, hora y NotebookLM del informe automático de eRank."
    )
    @app_commands.describe(
        frecuencia="Frecuencia de ejecución o pausar",
        hora="Hora de envío en formato HH:MM (hora Chile, ej: 10:00)",
        dia_semana="Día de la semana (solo aplica para frecuencia semanal)",
        cada_dias="Intervalo en días (1 a 60, solo aplica para 'Cada N días')",
        pais="Mercado Etsy a analizar",
        notebooklm="Subir automáticamente cada informe al NotebookLM de Etsy Invitaciones",
        exportar_csv="Guardar además los CSV individuales en el Vault",
    )
    @app_commands.choices(frecuencia=FREQUENCY_CHOICES, dia_semana=WEEKDAY_CHOICES, pais=COUNTRY_CHOICES)
    async def erank_schedule(
        self,
        interaction: discord.Interaction,
        frecuencia: Optional[app_commands.Choice[str]] = None,
        hora: Optional[str] = None,
        dia_semana: Optional[app_commands.Choice[int]] = None,
        cada_dias: Optional[app_commands.Range[int, 1, 60]] = None,
        pais: Optional[app_commands.Choice[str]] = None,
        notebooklm: Optional[bool] = None,
        exportar_csv: Optional[bool] = None,
    ):
        if not _is_authorized(interaction.user.id):
            await interaction.response.send_message(
                "⛔ Solo Nero y el círculo de confianza pueden configurar eRank.", ephemeral=True
            )
            return

        try:
            hour_val, min_val = (None, None)
            if hora is not None:
                hour_val, min_val = erank_reporter.parse_hhmm(hora)

            enabled_val: Optional[bool] = None
            freq_val: Optional[str] = None
            if frecuencia is not None:
                if frecuencia.value == "pause":
                    enabled_val = False
                else:
                    enabled_val = True
                    freq_val = frecuencia.value

            updated = erank_reporter.update_schedule_config(
                enabled=enabled_val,
                frequency=freq_val,
                weekday=dia_semana.value if dia_semana is not None else None,
                hour=hour_val,
                minute=min_val,
                interval_days=cada_dias,
                country=pais.value if pais is not None else None,
                sync_notebooklm=notebooklm,
                export_csv=exportar_csv,
            )
        except ValueError as err:
            await interaction.response.send_message(f"❌ {err}", ephemeral=True)
            return

        embed = discord.Embed(
            title="⚙️ Programación de eRank Actualizada",
            color=EMBED_COLOR_OK,
        )
        embed.add_field(name="Horario", value=erank_reporter.describe_schedule(updated), inline=False)
        embed.add_field(name="Mercado", value=updated["country"], inline=True)
        embed.add_field(
            name="NotebookLM Auto-Sync",
            value="✅ Activo" if updated["sync_notebooklm"] else "⏸️ Desactivado",
            inline=True,
        )
        embed.add_field(
            name="CSV al Vault", value="✅ Activo" if updated["export_csv"] else "⏸️ Desactivado", inline=True
        )
        embed.add_field(
            name="Keywords monitoreadas",
            value=", ".join(f"`{k}`" for k in updated.get("keywords", [])) or "_Ninguna_",
            inline=False,
        )
        await interaction.response.send_message(embed=embed)

    @erank_group.command(
        name="keywords", description="Ver, agregar, quitar o reemplazar las keywords monitoreadas por eRank."
    )
    @app_commands.describe(
        accion="Qué hacer con la lista de keywords",
        palabras="Keywords separadas por coma (ej: wedding invitation template, bilingual wedding invite)",
    )
    @app_commands.choices(accion=KEYWORD_ACTION_CHOICES)
    async def erank_keywords(
        self,
        interaction: discord.Interaction,
        accion: app_commands.Choice[str],
        palabras: Optional[str] = None,
    ):
        if not _is_authorized(interaction.user.id):
            await interaction.response.send_message("⛔ No autorizado.", ephemeral=True)
            return

        parsed_list = [p.strip() for p in (palabras or "").split(",") if p.strip()]
        if accion.value == "list":
            cfg = erank_reporter.load_schedule_config()
            kws = cfg.get("keywords", [])
            msg = "\n".join(f"{i}. `{k}`" for i, k in enumerate(kws, start=1)) or "_Sin keywords configuradas._"
            await interaction.response.send_message(f"### 🔑 Keywords monitoreadas ({len(kws)})\n{msg}")
            return

        if not parsed_list:
            await interaction.response.send_message(
                "❌ Debes ingresar al menos una palabra clave separada por coma.", ephemeral=True
            )
            return

        kwargs: Dict[str, Any] = {}
        if accion.value == "add":
            kwargs["add_keywords"] = parsed_list
        elif accion.value == "remove":
            kwargs["remove_keywords"] = parsed_list
        elif accion.value == "replace":
            kwargs["keywords"] = parsed_list

        updated = erank_reporter.update_schedule_config(**kwargs)
        kws = updated.get("keywords", [])
        formatted = ", ".join(f"`{k}`" for k in kws) or "_Ninguna_"
        await interaction.response.send_message(f"✅ Lista actualizada ({len(kws)} keywords): {formatted}")

    @erank_group.command(
        name="status", description="Muestra el schedule actual de eRank, cuota diaria y enlace a NotebookLM."
    )
    async def erank_status(self, interaction: discord.Interaction):
        if not _is_authorized(interaction.user.id):
            await interaction.response.send_message("⛔ No autorizado.", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        cfg = erank_reporter.load_schedule_config()

        quota_str = "No verificada"
        try:
            client = ErankClient()
            quota = await client.check_quota()
            quota_str = f"{erank_reporter.format_daily_quota(quota)} diarias"
        except ErankError as err:
            quota_str = f"⚠️ {err}"

        nb_id = cfg.get("notebooklm_id", notebooklm_bridge.DEFAULT_ETSY_NOTEBOOK_ID)
        nb_url = notebooklm_bridge.notebook_url(nb_id)
        recips = ", ".join(f"<@{uid}>" for uid in cfg.get("recipients", []))

        embed = discord.Embed(title="📡 Estado de eRank Automated Reporter", color=EMBED_COLOR_INFO)
        embed.add_field(name="Programación", value=erank_reporter.describe_schedule(cfg), inline=False)
        embed.add_field(name="Destinatarios DM", value=recips or "N/D", inline=True)
        embed.add_field(name="Mercado", value=cfg.get("country", "USA"), inline=True)
        embed.add_field(name="Cuota eRank", value=quota_str, inline=True)
        embed.add_field(
            name="Keywords semilla",
            value=", ".join(f"`{k}`" for k in cfg.get("keywords", [])) or "_Ninguna_",
            inline=False,
        )
        diag = session_diagnostics()
        remember_tag = "✅ `remember_web` activo" if diag["has_remember_cookie"] else "🔁 Keep-alive 45m"
        nlm_bin_ok = bool(notebooklm_bridge.resolve_notebooklm_executable())
        nlm_cli_tag = "✅ CLI listo" if nlm_bin_ok else "⚠️ CLI ausente"

        embed.add_field(
            name="Última corrida",
            value=cfg.get("last_run_at") or "Nunca ejecutado",
            inline=True,
        )
        embed.add_field(
            name="Sesión eRank",
            value=f"{remember_tag}\nKeep-alive: `{diag['last_keepalive_at'] or 'pendiente'}`",
            inline=True,
        )
        embed.add_field(
            name="NotebookLM",
            value=f"{'✅ Auto-Sync ON' if cfg.get('sync_notebooklm') else '⏸️ OFF'} ({nlm_cli_tag}) · [Abrir Cuaderno]({nb_url})",
            inline=False,
        )
        await interaction.followup.send(embed=embed)

    @erank_group.command(
        name="run",
        description="Ejecuta el informe de eRank ahora, lo sube a NotebookLM y lo envía por DM a Nero y Mochi.",
    )
    async def erank_run_now(self, interaction: discord.Interaction):
        if not _is_authorized(interaction.user.id):
            await interaction.response.send_message("⛔ No autorizado.", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        try:
            run_data = await self.execute_and_broadcast()
            self._auth_alert_sent = False
            cfg = erank_reporter.load_schedule_config()
            embed = build_report_embed(run_data, cfg)
            delivery_text = "\n".join(run_data.get("delivery", [])) or "Sin destinatarios"
            embed.add_field(name="📬 Entregas por DM", value=delivery_text, inline=False)
            await interaction.followup.send(embed=embed)
        except ErankAuthError as err:
            await interaction.followup.send(
                f"⚠️ **Sesión de eRank expirada:** `{err}`\n"
                "Cierra Opera GX 3 segundos y ejecuta `.venv\\Scripts\\python.exe scripts/extract_erank_session.py --push-oci`."
            )
        except Exception as exc:
            logger.exception("[ErankReporterCog] Error en /erank run")
            await interaction.followup.send(f"❌ Error ejecutando informe eRank: `{exc}`")

    @erank_group.command(
        name="ask",
        description="Pregunta al cuaderno NotebookLM de Etsy Invitaciones (incluye todos los informes de eRank).",
    )
    @app_commands.describe(pregunta="Pregunta sobre el mercado de Etsy, precios, comisiones o resultados de eRank")
    async def erank_ask(self, interaction: discord.Interaction, pregunta: str):
        if not _is_authorized(interaction.user.id):
            await interaction.response.send_message("⛔ No autorizado.", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        cfg = erank_reporter.load_schedule_config()
        nb_id = cfg.get("notebooklm_id", notebooklm_bridge.DEFAULT_ETSY_NOTEBOOK_ID)
        res = await notebooklm_bridge.ask_notebook(pregunta, notebook_id=nb_id)

        if not res.get("ok"):
            await interaction.followup.send(f"⚠️ No pude consultar NotebookLM: `{res.get('error')}`")
            return

        answer = res.get("answer") or "Sin respuesta."
        refs_count = len(res.get("references", []))
        embed = discord.Embed(
            title="📓 Respuesta de NotebookLM (Etsy Invitaciones)",
            description=answer[:4000],
            color=EMBED_COLOR_INFO,
            url=res.get("url"),
        )
        embed.set_footer(text=f"Fuentes citadas: {refs_count} · Cuaderno {nb_id[:8]}")
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(ErankReporterCog(bot))
