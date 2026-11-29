"""
💼 OrionXn Career Copilot Cog
Radar periódico de ofertas laborales para el Creador: cada JOB_RADAR_HOURS busca en
GetOnBrd, Remotive y freehire con su perfil y le manda por DM las ofertas nuevas que
superan el umbral. LinkedIn nunca entra al radar automático (solo bajo demanda).

Postulaciones (careers/apply.py): cada oferta del radar trae botones. "Preparar" arma el
paquete (CV adaptado, carta, respuestas); "Que Rigel la llene" manda a Rigel a llenar el
formulario en el PC sin enviarlo; "Dale" la envía. Nada se envía sin ese botón.
Las ofertas con puntaje >= JOB_AUTO_PREPARE_MIN se preparan solas (JOB_AUTO_PREPARE_MIN=0 lo apaga).

Comandos (solo Creador): !trabajos [consulta], !perfil_laboral, !postulaciones
Variables: JOB_RADAR=0 lo apaga, JOB_RADAR_HOURS (default 6).
"""

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import discord
from discord.ext import commands, tasks

import config
import telemetry
from careers import apply as apply_mod
from careers import cv as cv_mod
from careers import radar
from careers.profile import load_profile
from careers.store import APP_OPEN
from careers.tool import get_store, tool_job_profile, tool_job_search
from identity.permissions import is_creator

logger = logging.getLogger("orionXn.cogs.careers")

RADAR_ENABLED = os.getenv("JOB_RADAR", "1").strip().lower() not in ("0", "false", "no", "off")
RADAR_HOURS = max(1.0, float(os.getenv("JOB_RADAR_HOURS", "6") or 6))
MAX_PER_ALERT = 5
AUTO_PREPARE_MIN = int(os.getenv("JOB_AUTO_PREPARE_MIN", "80") or 0)
AUTO_PREPARE_MAX = 2
BUTTON_PREFIX = "job:"


def _chunks(text: str, size: int = 1900) -> List[str]:
    try:
        from tools import smart_split_discord_message

        return smart_split_discord_message(text, max_chunk_size=size)
    except Exception:
        out, buf = [], ""
        for line in text.split("\n"):
            if len(buf) + len(line) + 1 > size and buf:
                out.append(buf)
                buf = ""
            buf += line + "\n"
        if buf.strip():
            out.append(buf)
        return out


def _view(*buttons) -> discord.ui.View:
    """Botones sin callback: los atiende on_interaction por custom_id, así siguen vivos tras un reinicio."""
    view = discord.ui.View(timeout=None)
    for label, custom_id, style, row in buttons:
        view.add_item(discord.ui.Button(label=label, custom_id=custom_id, style=style, row=row))
    return view


def radar_view(app_ids: List[int]) -> discord.ui.View:
    buttons = [
        (f"Preparar {i}", f"{BUTTON_PREFIX}prep:{a}", discord.ButtonStyle.primary, 0) for i, a in enumerate(app_ids, 1)
    ]
    buttons += [
        (f"Descartar {i}", f"{BUTTON_PREFIX}skip:{a}", discord.ButtonStyle.secondary, 1)
        for i, a in enumerate(app_ids, 1)
    ]
    return _view(*buttons)


def package_view(app_id: int, portal: str) -> discord.ui.View:
    buttons = []
    if portal in apply_mod.AUTOFILL_PORTALS:
        buttons.append(("Que Rigel la llene", f"{BUTTON_PREFIX}fill:{app_id}", discord.ButtonStyle.primary, 0))
    buttons.append(("Panel CV", f"{BUTTON_PREFIX}panel:{app_id}", discord.ButtonStyle.secondary, 0))
    buttons += [
        ("Ya postulé yo", f"{BUTTON_PREFIX}manual:{app_id}", discord.ButtonStyle.success, 0),
        ("Descartar", f"{BUTTON_PREFIX}skip:{app_id}", discord.ButtonStyle.secondary, 0),
    ]
    return _view(*buttons)


def review_view(app_id: int) -> discord.ui.View:
    return _view(
        ("Dale, enviar", f"{BUTTON_PREFIX}dale:{app_id}", discord.ButtonStyle.success, 0),
        ("Ya postulé yo", f"{BUTTON_PREFIX}manual:{app_id}", discord.ButtonStyle.secondary, 0),
        ("Cancelar", f"{BUTTON_PREFIX}cancel:{app_id}", discord.ButtonStyle.danger, 0),
    )


class CareersCog(commands.Cog, name="Career Copilot"):
    """Radar de empleo y seguimiento de postulaciones del Creador."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._busy: set = set()
        from careers.tool import set_careers_cog, set_discord_bot

        set_discord_bot(bot)
        set_careers_cog(self)
        if RADAR_ENABLED:
            self._radar_loop.change_interval(hours=RADAR_HOURS)
            self._radar_loop.start()
        self._apps_loop.start()
        logger.info(
            "[CareersCog] Iniciado (radar %s, cada %.1f h).", "activo" if RADAR_ENABLED else "apagado", RADAR_HOURS
        )

    def cog_unload(self):
        from careers.tool import set_careers_cog

        set_careers_cog(None)
        self._radar_loop.cancel()
        self._apps_loop.cancel()

    async def _send_long(self, target, text: str, view: Optional[discord.ui.View] = None, files=None):
        parts = _chunks(text)
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            kwargs: Dict[str, Any] = {}
            if last and view is not None:
                kwargs["view"] = view
            if last and files:
                kwargs["files"] = files
            await target.send(part, **kwargs)

    async def _creator(self):
        return self.bot.get_user(config.CREATOR_ID) or await self.bot.fetch_user(config.CREATOR_ID)

    # =========================================================================
    # COMANDOS
    # =========================================================================
    @commands.command(name="trabajos", aliases=["pega", "empleos", "jobs"])
    async def cmd_trabajos(self, ctx: commands.Context, *, consulta: str = ""):
        """Busca ofertas ahora. Sin consulta usa tu perfil. Agrega 'linkedin' para incluirlo, o 'posts' para publicaciones de LinkedIn."""
        if not is_creator(ctx.author.id):
            await ctx.send("❌ El radar laboral es personal del Creador.")
            return
        words = consulta.split()
        post_tokens = {"posts", "post", "publicaciones", "linkedin_posts"}
        chile_tokens = {"chile", "cl", "santiago", "presencial", "chiletrabajos", "computrabajo"}
        only_posts = any(w.lower() in post_tokens for w in words)
        is_chile = any(w.lower() in chile_tokens for w in words)
        if only_posts:
            words_filtered = [w for w in words if w.lower() not in post_tokens and w.lower() != "linkedin"]
            query = " ".join(words_filtered)
            srcs = "linkedin_posts"
        elif is_chile:
            use_linkedin = any(w.lower() == "linkedin" for w in words)
            words_filtered = [w for w in words if w.lower() not in chile_tokens and w.lower() != "linkedin"]
            query = " ".join(words_filtered)
            srcs = "chiletrabajos,computrabajo,chile_startups,getonbrd"
            if use_linkedin:
                srcs += ",linkedin"
        else:
            use_linkedin = any(w.lower() == "linkedin" for w in words)
            query = " ".join(w for w in words if w.lower() != "linkedin")
            srcs = ",".join(radar.ALL_SOURCES if use_linkedin else radar.RADAR_SOURCES)
        async with ctx.typing():
            with telemetry.span("command", "trabajos", caller="discord"):
                out = await tool_job_search(
                    query=query.replace(" ", ",") if query else "", sources_=srcs, permission_level=0
                )
        # La ubicación/perfil del Creador no se expone en canales: respuesta por DM fuera de DMs
        target = ctx.author if ctx.guild is not None else ctx
        if target is ctx.author:
            await ctx.send("📬 Te mandé las ofertas por DM.")
        await self._send_long(target, out)

    @commands.command(name="publicaciones", aliases=["posts_linkedin", "li_posts"])
    async def cmd_publicaciones(self, ctx: commands.Context, *, consulta: str = ""):
        """Busca publicaciones de LinkedIn ahora y las manda con botones interactivos para el Hiring Panel."""
        if not is_creator(ctx.author.id):
            await ctx.send("❌ El radar laboral es personal del Creador.")
            return
        words = consulta.split()
        post_tokens = {"posts", "post", "publicaciones", "linkedin_posts", "linkedin"}
        query_words = [w for w in words if w.lower() not in post_tokens]
        query = " ".join(query_words)
        async with ctx.typing():
            with telemetry.span("command", "publicaciones", caller="discord"):
                profile = load_profile()
                store = get_store()
                from careers import posts as posts_mod

                queries = [query] if query else profile.queries[: posts_mod.POSTS_MAX_QUERIES]
                res = await radar.search_jobs(
                    queries,
                    profile,
                    source_names=["linkedin_posts"],
                    store=store,
                    fresh_posts=True,
                )
                visible = [j for j in res.jobs if j.gate != "FAIL" and j.score >= radar.MIN_SHOW_SCORE]
                top = visible[:MAX_PER_ALERT]

                target = ctx.author if ctx.guild is not None else ctx
                if not top:
                    msg = (
                        "🔍 No encontré publicaciones recientes en LinkedIn que pasen los filtros.\n"
                        f"Fuentes: {res.counts.get('linkedin_posts', 0)} revisadas."
                    )
                    if res.errors:
                        msg += f"\n⚠️ Errores: {res.errors}"
                    if target is ctx.author and ctx.guild is not None:
                        await ctx.send("📬 Te respondí por DM.")
                    await self._send_long(target, msg)
                    return

                apps = [await asyncio.to_thread(store.app_for_job, j.key) for j in top]
                app_ids = [int(a["id"]) for a in apps]

                header = f"💼 **Publicaciones de LinkedIn ({len(visible)} encontradas):**"
                lines = [header]
                lines += [radar.format_job_line(j, i) for i, j in enumerate(top, 1)]
                if len(visible) > len(top):
                    lines.append(f"… y {len(visible) - len(top)} más guardadas en store.")
                lines.append(
                    "_Toca **Preparar 1..N** para adaptar CV y carta, o **Panel CV** (`!panel_cv #id`) para auditarla._"
                )

                view = radar_view(app_ids)
                if target is ctx.author and ctx.guild is not None:
                    await ctx.send("📬 Te mandé las publicaciones de LinkedIn por DM con sus botones.")
                await self._send_long(target, "\n".join(lines), view=view)

    @commands.command(name="chile", aliases=["trabajos_chile", "pega_chile"])
    async def cmd_chile(self, ctx: commands.Context, *, consulta: str = ""):
        """Busca ofertas en portales de Chile (Chiletrabajos, Computrabajo, Startups CL, GetOnBrd) y las manda al DM con botones interactivos."""
        if not is_creator(ctx.author.id):
            await ctx.send("❌ El radar laboral es personal del Creador.")
            return
        words = consulta.split()
        chile_tokens = {"chile", "cl", "santiago", "presencial", "chiletrabajos", "computrabajo"}
        query_words = [w for w in words if w.lower() not in chile_tokens]
        query = " ".join(query_words)
        async with ctx.typing():
            with telemetry.span("command", "chile", caller="discord"):
                profile = load_profile()
                store = get_store()
                queries = [query] if query else profile.queries[:4]
                chile_sources = ["chiletrabajos", "computrabajo", "chile_startups", "getonbrd"]
                res = await radar.search_jobs(
                    queries,
                    profile,
                    source_names=chile_sources,
                    store=store,
                )
                visible = [j for j in res.jobs if j.gate != "FAIL" and j.score >= radar.MIN_SHOW_SCORE]
                top = visible[:MAX_PER_ALERT]

                target = ctx.author if ctx.guild is not None else ctx
                if not top:
                    msg = (
                        "🇨🇱 No encontré ofertas recientes en Chile que pasen los filtros.\n"
                        f"Fuentes: {', '.join(f'{k}: {v}' for k, v in res.counts.items())} revisadas."
                    )
                    if res.errors:
                        msg += f"\n⚠️ Errores: {res.errors}"
                    if target is ctx.author and ctx.guild is not None:
                        await ctx.send("📬 Te respondí por DM.")
                    await self._send_long(target, msg)
                    return

                apps = [await asyncio.to_thread(store.app_for_job, j.key) for j in top]
                app_ids = [int(a["id"]) for a in apps]

                header = f"🇨🇱 **Ofertas de Empleo en Chile ({len(visible)} encontradas):**"
                lines = [header]
                lines += [radar.format_job_line(j, i) for i, j in enumerate(top, 1)]
                if len(visible) > len(top):
                    lines.append(f"… y {len(visible) - len(top)} más guardadas en store.")
                lines.append("_Toca **Preparar 1..N** para adaptar CV y carta, o **Descartar 1..N**._")

                view = radar_view(app_ids)
                if target is ctx.author and ctx.guild is not None:
                    await ctx.send("📬 Te mandé las ofertas de Chile por DM con sus botones.")
                await self._send_long(target, "\n".join(lines), view=view)

    @commands.command(name="perfil_laboral", aliases=["perfil_pega"])
    async def cmd_perfil_laboral(self, ctx: commands.Context):
        """Muestra el perfil de búsqueda y las postulaciones en seguimiento (por DM)."""
        if not is_creator(ctx.author.id):
            await ctx.send("❌ Solo el Creador.")
            return
        out = await tool_job_profile("view", permission_level=0)
        out += "\n\n_Para cambiarlo pídemelo en lenguaje natural (ej: 'agrega golang a mis búsquedas')._"
        await self._send_long(ctx.author, out)
        if ctx.guild is not None:
            await ctx.send("📬 Te lo mandé por DM.")

    @commands.command(name="postulaciones", aliases=["postulacion", "apps"])
    async def cmd_postulaciones(self, ctx: commands.Context):
        """Postulaciones abiertas y enviadas (por DM)."""
        if not is_creator(ctx.author.id):
            await ctx.send("❌ Solo el Creador.")
            return
        await self._send_long(ctx.author, await asyncio.to_thread(self.applications_summary))
        if ctx.guild is not None:
            await ctx.send("📬 Te lo mandé por DM.")

    @commands.command(name="panel_cv", aliases=["panel", "hiring_panel"])
    async def cmd_panel_cv(self, ctx: commands.Context, *, ref: str = ""):
        """Ejecuta el Hiring Panel completo sobre una postulación (#id, URL/título o última abierta)."""
        if not is_creator(ctx.author.id):
            await ctx.send("❌ El panel de contratación es personal del Creador.")
            return
        app_id = None
        digits = ref.strip().lstrip("#")
        if digits.isdigit():
            app_id = int(digits)
        store = get_store()
        if app_id is None and ref.strip():
            row = await asyncio.to_thread(store.find, ref.strip())
            if row:
                app = await asyncio.to_thread(store.app_for_job, row["key"])
                app_id = int(app["id"])
        if app_id is None:
            open_apps = await asyncio.to_thread(store.apps_by_status, list(APP_OPEN), 1)
            if open_apps:
                app_id = int(open_apps[0]["id"])
        if app_id is None:
            await ctx.send("⚠️ No encontré una postulación para evaluar. Indica el número (ej: `!panel_cv #12`).")
            return
        async with ctx.typing():
            with telemetry.span("command", "panel_cv", caller="discord"):
                out = await self.run_panel_on_app(app_id, mode="full")
        target = ctx.author if ctx.guild is not None else ctx
        if target is ctx.author:
            await ctx.send(f"📬 Te mandé el reporte del Hiring Panel (#{app_id}) por DM.")
        await self._send_long(target, out)

    def applications_summary(self, limit: int = 15) -> str:
        rows = get_store().apps_by_status([*list(APP_OPEN), "enviada", "manual"], limit)
        if not rows:
            return "📋 No hay postulaciones todavía. Toca **Preparar** en una oferta del radar."
        lines = ["📋 **Postulaciones**"]
        lines.extend(f"#{r['id']} · **{r['status']}** · {r['title'] or r['key']} — {r['company'] or '?'}" for r in rows)
        return "\n".join(lines)

    # =========================================================================
    # RADAR PERIÓDICO
    # =========================================================================
    @tasks.loop(hours=6)
    async def _radar_loop(self):
        try:
            await self.run_radar_once()
        except Exception:
            logger.exception("[CareersCog] Error en el radar laboral")

    @staticmethod
    async def _filter_available_candidates(candidates: list, store) -> list:
        if os.getenv("JOB_VERIFY_LINKS", "1").strip().lower() in ("0", "false", "no"):
            return candidates[:MAX_PER_ALERT]

        from careers.link_verifier import check_job_availability

        valid_top = []
        for cand in candidates:
            if cand.url:
                avail, why = await check_job_availability(cand.url)
                if not avail:
                    logger.info("[CareersCog] Oferta %s descartada en radar (no disponible): %s", cand.key, why)
                    await asyncio.to_thread(store.set_status, cand.key, "cerrada", note=f"Cerrada/expirada: {why}")
                    continue
            valid_top.append(cand)
            if len(valid_top) >= MAX_PER_ALERT:
                break
        return valid_top

    async def run_radar_once(self) -> int:
        """Busca, guarda y avisa por DM. Devuelve cuántas ofertas se notificaron."""
        profile = load_profile()
        store = get_store()
        first_run = not await asyncio.to_thread(
            store.by_status, ["nueva", "interesa", "postulé", "entrevista", "oferta", "descartada", "cerrada"], 1
        )
        with telemetry.span("job", "careers.radar", caller="scheduler") as sp:
            res = await radar.search_jobs(profile.queries, profile, source_names=radar.RADAR_SOURCES, store=store)
            pending = await asyncio.to_thread(store.pending_alerts, res.new_keys, profile.alert_min_score)
            sp.set(found=len(res.jobs), new=len(res.new_keys), alert=len(pending), errors=len(res.errors))
        if not pending:
            if first_run and res.new_keys:
                await asyncio.to_thread(store.mark_notified, res.new_keys)
            return 0

        creator = await self._creator()
        by_key = {j.key: j for j in res.jobs}
        candidates = [by_key[r["key"]] for r in pending if r["key"] in by_key]

        top = await self._filter_available_candidates(candidates, store)
        if not top:
            await asyncio.to_thread(
                store.mark_notified, [r["key"] for r in pending] + (res.new_keys if first_run else [])
            )
            return 0

        apps = [await asyncio.to_thread(store.app_for_job, j.key) for j in top]
        header = (
            "💼 **Radar laboral: "
            + (f"{len(pending)} ofertas nuevas" if len(pending) != 1 else "1 oferta nueva")
            + "**"
        )
        if first_run:
            header += " (primera pasada: te muestro solo las mejores)"
        lines = [header]
        lines += [radar.format_job_line(j, i) for i, j in enumerate(top, 1)]
        if len(pending) > len(top):
            lines.append(f"… y {len(pending) - len(top)} más. Escribe `!trabajos` para verlas.")
        lines.append('_**Preparar** arma CV adaptado, carta y respuestas. Nada se envía sin tu "Dale"._')
        try:
            await self._send_long(creator, "\n".join(lines), view=radar_view([int(a["id"]) for a in apps]))
        except discord.Forbidden:
            logger.warning("[CareersCog] El Creador tiene los DMs cerrados; no se pudo avisar.")
            return 0
        # Todo lo de esta pasada queda como notificado para no acumular atraso
        await asyncio.to_thread(store.mark_notified, [r["key"] for r in pending] + (res.new_keys if first_run else []))
        logger.info(
            "[CareersCog] Radar: %d ofertas avisadas (%s)",
            len(top),
            datetime.now(timezone.utc).isoformat(timespec="minutes"),
        )
        await self._auto_prepare(top, apps)
        return len(top)

    async def _auto_prepare(self, jobs, apps) -> None:
        """Las ofertas muy buenas llegan con el paquete ya hecho (si el CV está completo)."""
        if AUTO_PREPARE_MIN <= 0:
            return
        done = 0
        for job, app in zip(jobs, apps, strict=False):
            if done >= AUTO_PREPARE_MAX or job.score < AUTO_PREPARE_MIN or app["status"] != "propuesta":
                continue
            try:
                res = await self.prepare(int(app["id"]), quiet_if_cv_incomplete=True)
                if not str(res).startswith("⚠️"):
                    done += 1
            except Exception:
                logger.exception("[CareersCog] No se pudo preparar sola la postulación #%s", app["id"])

    @_radar_loop.before_loop
    async def _before_radar(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(90)  # no competir con el arranque del bot

    # =========================================================================
    # POSTULACIONES
    # =========================================================================
    def _job_for(self, app) -> Dict[str, Any]:
        row = get_store().get(app["key"])
        return dict(row) if row else {"key": app["key"]}

    async def prepare(self, app_id: int, quiet_if_cv_incomplete: bool = False) -> str:
        """Arma el paquete y lo manda por DM con sus botones. Devuelve un resumen corto."""
        store = get_store()
        app = await asyncio.to_thread(store.app_get, app_id)
        if not app:
            return f"No existe la postulación #{app_id}."
        if app["status"] not in ("propuesta", "lista", "fallida"):
            return f"La postulación #{app_id} ya está en estado '{app['status']}'."
        job = self._job_for(app)
        await asyncio.to_thread(store.app_update, app_id, status="preparando")
        try:
            with telemetry.span("job", "careers.prepare", app=app_id):
                pkg = await apply_mod.build_package(store, app_id, job)
        except cv_mod.CVError as e:
            await asyncio.to_thread(store.app_update, app_id, status="propuesta")
            if quiet_if_cv_incomplete:
                return str(e)
            return f"⚠️ Tu CV maestro aún tiene datos por confirmar: {e}"
        except apply_mod.JobClosedError as e:
            logger.info("[CareersCog] Postulación #%s no preparada: %s", app_id, e)
            if quiet_if_cv_incomplete:
                return f"⚠️ {e}"
            return f"⚠️ Esta oferta ya no está disponible ({e}). Ha sido marcada como cerrada."
        except Exception as e:
            await asyncio.to_thread(store.app_update, app_id, status="fallida", result=str(e)[:300])
            logger.exception("[CareersCog] Falló el paquete de #%s", app_id)
            return f"❌ No pude preparar la postulación #{app_id}: {str(e)[:160]}"
        files = [discord.File(pkg.cv_pdf, filename=Path(pkg.cv_pdf).name)]
        # No adjuntamos carta_{app_id}.txt como archivo para evitar la previsualización
        # de código duplicada en Discord (la carta se muestra en el cuerpo del mensaje y
        # queda archivada localmente en apps_dir y la nota del Vault).
        await self._send_long(
            await self._creator(),
            apply_mod.format_package(pkg, job),
            view=package_view(app_id, pkg.portal),
            files=files,
        )
        return f"📝 Postulación #{app_id} lista, te la mandé por DM."

    @staticmethod
    def _apply_improved_bullets(tailored: dict, panel_res, master: dict, facts: dict, lang: str) -> int:
        from careers import panel as panel_mod

        bullets_tailored = 0
        for b_imp in panel_res.bullets_improved:
            orig = b_imp.get("original", "").strip()
            imp = b_imp.get("improved", "").strip()
            if not imp or panel_mod.bullet_problems(imp, master, facts):
                continue
            clean_imp = panel_mod.strip_add_markers(imp)
            matched = False
            for exp in tailored.get("experience", []):
                for b in exp.get("bullets", []):
                    b_text = cv_mod._t(b, lang)
                    if orig and (orig in b_text or b_text in orig or orig == b_text):
                        b[lang] = clean_imp
                        matched = True
                        bullets_tailored += 1
                        break
                if matched:
                    break
        return bullets_tailored

    async def run_panel_on_app(self, app_id: int, mode: str = "full") -> str:
        """Ejecuta el Hiring Panel completo sobre la postulación #app_id, regenera el PDF y envía el reporte."""
        store = get_store()
        app = await asyncio.to_thread(store.app_get, app_id)
        if not app:
            return f"No existe la postulación #{app_id}."
        job = self._job_for(app)
        master = cv_mod.load_master()
        raw_pkg = json.loads(app["package"] or "{}") if app["package"] else {}
        pkg = apply_mod.Package.from_dict(raw_pkg) if raw_pkg else None
        lang = pkg.lang if pkg else apply_mod.pick_lang(job)
        langs = master.get("langs") or list(cv_mod.LANGS)
        if lang not in langs:
            lang = langs[0]
        facts = apply_mod.applicant_facts(master, lang)

        job_text = " ".join(str(job.get(k) or "") for k in ("title", "company", "description"))
        tags = job.get("tags") or []
        if isinstance(tags, str):
            try:
                tags = json.loads(tags)
            except ValueError:
                tags = [t.strip() for t in tags.split(",")]
        tailored = cv_mod.tailor(master, job_text, tags)
        if pkg and pkg.summary_tailored and raw_pkg.get("tailored_summary"):
            tailored["summary"] = {**(tailored.get("summary") or {}), lang: raw_pkg["tailored_summary"]}
        cv_md = cv_mod.render_markdown(tailored, lang)

        from careers import panel as panel_mod

        try:
            with telemetry.span("job", "careers.panel", app=app_id):
                panel_res = await panel_mod.run_panel(cv_md, job, master, facts, lang, mode=mode)
        except Exception as e:
            logger.exception("[CareersCog] Falló run_panel en #%s", app_id)
            return f"❌ Falló la evaluación del Hiring Panel en #{app_id}: {str(e)[:160]}"

        # Aplicar summary mejorado si pasa anti-alucinación
        if panel_res.summary_improved and not apply_mod.summary_problems(panel_res.summary_improved, master, facts):
            tailored["summary"] = {**(tailored.get("summary") or {}), lang: panel_res.summary_improved}

        # Aplicar bullets mejorados válidos (sin [ADD:])
        bullets_tailored = self._apply_improved_bullets(tailored, panel_res, master, facts, lang)

        out = apply_mod.apps_dir(app_id)
        out.mkdir(parents=True, exist_ok=True)
        pdf_path = out / f"{cv_mod.file_stem(master, lang)}.pdf"
        await cv_mod.render_pdf(
            cv_mod.render_html(tailored, lang), pdf_path, executable_path=os.getenv("CV_CHROMIUM_PATH") or None
        )

        panel_file, resume_file = panel_mod.write_panel_artifacts(out, panel_res)

        if not pkg:
            pkg = apply_mod.Package(
                app_id=int(app_id),
                key=str(job.get("key") or ""),
                lang=lang,
                portal=apply_mod.detect_portal(str(job.get("url") or "")),
                cv_pdf=str(pdf_path),
                cover_letter="",
            )
        pkg.cv_pdf = str(pdf_path)
        pkg.panel_verdict = panel_res.verdict
        pkg.panel_flaws = panel_res.flaws
        pkg.add_questions = panel_res.add_questions
        pkg.panel_md = panel_res.panel_md
        pkg.resume_improved_md = panel_res.resume_improved_md
        pkg.bullets_tailored = bullets_tailored
        pkg_dict = pkg.to_dict()
        pkg_dict["tailored_summary"] = tailored.get("summary", {}).get(lang, "")
        (out / "package.json").write_text(json.dumps(pkg_dict, ensure_ascii=False, indent=2), encoding="utf-8")
        await asyncio.to_thread(store.app_update, app_id, package=pkg_dict)

        summary_text = panel_mod.format_panel_summary(panel_res, lang=lang)
        creator = await self._creator()
        files = [
            discord.File(str(pdf_path), filename=pdf_path.name),
            discord.File(str(resume_file), filename="RESUME-IMPROVED.md"),
        ]
        await self._send_long(
            creator,
            f"🎯 **Reporte Hiring Panel para #{app_id}: {job.get('title', '')} — {job.get('company', '')}**\n\n{summary_text}",
            view=package_view(app_id, pkg.portal),
            files=files,
        )
        return f"🎯 Hiring Panel completado para #{app_id}. Te envié el reporte y CV actualizado por DM."

    async def fill(self, app_id: int) -> str:
        """Manda a Rigel a llenar el formulario sin enviarlo."""
        store = get_store()
        app = await asyncio.to_thread(store.app_get, app_id)
        if not app or app["status"] not in ("lista", "revisar"):
            return "Primero hay que preparar el paquete." if app else f"No existe la postulación #{app_id}."
        pkg = apply_mod.Package.from_dict(json.loads(app["package"] or "{}"))
        if pkg.portal not in apply_mod.AUTOFILL_PORTALS:
            return "Ese portal no lo llena Rigel: postula con el paquete y toca **Ya postulé yo**."
        ok, why = await asyncio.to_thread(apply_mod.quota_check, store, pkg.portal)
        if not ok:
            return f"⏸️ Mejor mañana: {why}."
        job = self._job_for(app)
        payload = apply_mod.build_task(dict(app), job, pkg, "fill", cv_mod.load_master())
        if not await apply_mod.send_to_rigel(self.bot, payload):
            return "⚠️ No pude hablar con Rigel (¿PC apagado?). Prueba de nuevo cuando esté prendido."
        await asyncio.to_thread(
            store.app_update,
            app_id,
            status="llenando",
            task_id=payload["task_id"],
            task_phase="fill",
            task_sent_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        return f"🛰️ Rigel está llenando la postulación #{app_id}. Te aviso antes de enviar nada."

    async def submit(self, app_id: int) -> str:
        """El "Dale": Rigel envía el formulario que dejó listo."""
        store = get_store()
        app = await asyncio.to_thread(store.app_get, app_id)
        if not app or app["status"] != "revisar":
            return f"La postulación #{app_id} no está esperando tu confirmación."
        pkg = apply_mod.Package.from_dict(json.loads(app["package"] or "{}"))
        payload = apply_mod.build_task(dict(app), self._job_for(app), pkg, "submit", {})
        if not await apply_mod.send_to_rigel(self.bot, payload):
            return "⚠️ No pude hablar con Rigel. La postulación sigue lista para enviar."
        await asyncio.to_thread(
            store.app_update,
            app_id,
            status="enviando",
            task_id=payload["task_id"],
            task_phase="submit",
            task_sent_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        return f"🚀 Enviando la postulación #{app_id}…"

    async def mark_sent(self, app_id: int, manual: bool) -> str:
        store = get_store()
        app = await asyncio.to_thread(store.app_get, app_id)
        if not app:
            return f"No existe la postulación #{app_id}."
        job = self._job_for(app)
        reminder_id = await asyncio.to_thread(apply_mod.schedule_followup, config.CREATOR_ID, job)
        await asyncio.to_thread(
            store.app_update,
            app_id,
            status="manual" if manual else "enviada",
            sent_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            reminder_id=reminder_id,
        )
        await asyncio.to_thread(store.set_status, app["key"], "postulé")
        follow = f" Te recuerdo hacer seguimiento en {apply_mod.FOLLOWUP_DAYS} días." if reminder_id else ""
        return f"✅ Registré la postulación a {job.get('title', '')} en {job.get('company', '')}.{follow}"

    async def discard(self, app_id: int, cancel: bool = False) -> str:
        store = get_store()
        app = await asyncio.to_thread(store.app_get, app_id)
        if not app:
            return f"No existe la postulación #{app_id}."
        if app["status"] in ("enviada", "manual", "enviando"):
            return f"La postulación #{app_id} ya está '{app['status']}'."
        await asyncio.to_thread(store.app_update, app_id, status="cancelada" if cancel else "descartada")
        if not cancel:
            await asyncio.to_thread(store.set_status, app["key"], "descartada")
        return "🗑️ Descartada." if not cancel else "Cancelada, no se envió nada."

    async def handle_button(self, action: str, app_id: int) -> str:
        key = (action, app_id)
        if key in self._busy:
            return "⏳ Ya estoy en eso."
        self._busy.add(key)
        try:
            if action == "prep":
                return await self.prepare(app_id)
            if action == "panel":
                return await self.run_panel_on_app(app_id, mode="full")
            if action == "fill":
                return await self.fill(app_id)
            if action == "dale":
                return await self.submit(app_id)
            if action == "manual":
                return await self.mark_sent(app_id, manual=True)
            if action == "skip":
                return await self.discard(app_id)
            if action == "cancel":
                return await self.discard(app_id, cancel=True)
            return "Acción desconocida."
        finally:
            self._busy.discard(key)

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        custom_id = str((interaction.data or {}).get("custom_id") or "")
        if not custom_id.startswith(BUTTON_PREFIX):
            return
        if not is_creator(interaction.user.id):
            await interaction.response.send_message("❌ Solo el Creador.", ephemeral=True)
            return
        try:
            _, action, raw_id = custom_id.split(":", 2)
            app_id = int(raw_id)
        except ValueError:
            return
        slow = action in ("prep", "fill", "dale", "panel")
        await interaction.response.send_message("⏳ En eso…" if slow else "👌")
        try:
            msg = await self.handle_button(action, app_id)
        except Exception as e:
            logger.exception("[CareersCog] Error en el botón %s", custom_id)
            msg = f"❌ Algo falló: {str(e)[:150]}"
        try:
            await interaction.edit_original_response(content=msg)
        except discord.HTTPException:
            await interaction.user.send(msg)

    # =========================================================================
    # RESPUESTAS DE RIGEL
    # =========================================================================
    @tasks.loop(seconds=60)
    async def _apps_loop(self):
        try:
            await self.check_rigel_once()
        except Exception:
            logger.exception("[CareersCog] Error revisando respuestas de Rigel")

    async def check_rigel_once(self) -> int:
        store = get_store()
        rows = await asyncio.to_thread(store.apps_by_status, ["llenando", "enviando"])
        handled = 0
        for app in rows:
            output = await asyncio.to_thread(apply_mod.read_rigel_reply, app["task_id"])
            if output is None:
                if apply_mod.task_expired(app["task_sent_at"]):
                    await asyncio.to_thread(
                        store.app_update,
                        app["id"],
                        status="lista" if app["task_phase"] == "fill" else "revisar",
                        result="Rigel no respondió",
                    )
                    await (await self._creator()).send(
                        f"⌛ Rigel no respondió sobre la postulación #{app['id']} ({app['title']}). ¿El PC está prendido? "
                        "Puedes reintentar o postular tú con el paquete."
                    )
                    handled += 1
                continue
            reply = apply_mod.parse_reply(output)
            await self._on_rigel_reply(app, reply)
            handled += 1
        return handled

    async def _on_rigel_reply(self, app, reply: Dict[str, Any]) -> None:
        store = get_store()
        creator = await self._creator()
        status = str(reply.get("status", "error")).lower()
        title = f"{app['title']} — {app['company']}"
        note = str(reply.get("note") or "")[:300]
        if app["task_phase"] == "fill":
            if status == "ready":
                await asyncio.to_thread(
                    store.app_update, app["id"], status="revisar", result=json.dumps(reply, ensure_ascii=False)[:4000]
                )
                filled = [str(x) for x in reply.get("filled") or []][:12]
                missing = [str(x) for x in reply.get("missing") or []][:6]
                lines = [f"🧾 **Formulario listo, sin enviar: {title}** (#{app['id']})"]
                if filled:
                    lines += ["**Llené:**", *[f"• {x[:120]}" for x in filled]]
                if missing:
                    lines += ["**Quedó sin responder:**", *[f"• {x[:120]}" for x in missing]]
                lines.append("Puedes revisarlo en la pestaña abierta en tu PC. ¿Lo envío?")
                await self._send_long(creator, "\n".join(lines), view=review_view(int(app["id"])))
            else:
                await asyncio.to_thread(store.app_update, app["id"], status="lista", result=note)
                await self._send_long(
                    creator,
                    f"✋ Rigel se detuvo en {title} (#{app['id']}): {note or status}. "
                    "Puedes postular tú con el paquete.",
                    view=package_view(int(app["id"]), "other"),
                )
        else:
            if status == "sent":
                msg = await self.mark_sent(int(app["id"]), manual=False)
                conf = str(reply.get("confirmation") or "")[:200]
                await creator.send(f"📨 Enviada: {title}. {conf}\n{msg}")
            else:
                await asyncio.to_thread(store.app_update, app["id"], status="revisar", result=note)
                await self._send_long(
                    creator,
                    f"✋ No se envió {title} (#{app['id']}): {note or status}.",
                    view=review_view(int(app["id"])),
                )

    @_apps_loop.before_loop
    async def _before_apps(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    """Punto de entrada para carga dinámica de Cog en OrionXn."""
    await bot.add_cog(CareersCog(bot))
