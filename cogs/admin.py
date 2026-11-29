import asyncio
import contextlib
import logging
import platform
import re
import time
from pathlib import Path
from typing import List, Optional

import discord
from discord import app_commands
from discord.ext import commands

try:
    import psutil
except ImportError:
    psutil = None

import config
from deadman_sentinel import deadman_sentinel
from inference import engine
from views import DashboardView

logger = logging.getLogger("orionXn.cogs.admin")


def _render_bar(value: int, max_val: int = 100, length: int = 10) -> str:
    clamped = max(0, min(max_val, value))
    filled = int(round((clamped / max_val) * length))
    empty = length - filled
    return f"`{'█' * filled}{'░' * empty}` {clamped}%"


def _read_vault_log_entry_count(f: Path) -> Optional[str]:
    try:
        c = f.read_text(encoding="utf-8", errors="replace")
        entries = len(re.findall(r"\n## [📝🚀]", c))
        return f"`{f.stem}`: {entries}"
    except Exception:
        return None


async def _send_admin_reply(ctx: commands.Context, msg: str, ephemeral: bool = True):
    if ctx.interaction:
        await ctx.interaction.response.send_message(msg, ephemeral=ephemeral)
    else:
        await ctx.send(msg)


def _select_log_files(available_files: List[Path], target_agent: str) -> List[Path]:
    if target_agent.lower() in ("all", "*", "todos"):
        return available_files
    return [
        f for f in available_files if f.stem.lower() == target_agent.lower() or target_agent.lower() in f.stem.lower()
    ]


def _extract_agent_log_entries(log_f: Path, search_query: str, limite: int) -> List[tuple]:
    agent_name = log_f.stem
    try:
        content = log_f.read_text(encoding="utf-8", errors="replace")
        sections = re.split(r"(?=\n## [📝🚀])", content)
        agent_entries = []
        for s in reversed(sections):
            s_clean = s.strip()
            if not s_clean or s_clean.startswith("# 📋"):
                continue
            if search_query and search_query not in s_clean.lower():
                continue
            agent_entries.append((agent_name, s_clean))
            if len(agent_entries) >= limite:
                break
        return agent_entries
    except Exception as e:
        logger.warning(f"Error leyendo {log_f}: {e}")
        return []


class AdminCog(commands.Cog, name="Admin & Sistema"):
    """Comandos de administración, observabilidad y control del sistema OCI."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.start_time = time.time()

    def _get_system_status_embed(self) -> discord.Embed:
        uptime_sec = int(time.time() - self.start_time)
        hrs = uptime_sec // 3600
        mins = (uptime_sec % 3600) // 60
        secs = uptime_sec % 60
        uptime_str = f"{hrs}h {mins}m {secs}s"

        ram_str = "N/A"
        cpu_str = "N/A"
        if psutil:
            mem = psutil.virtual_memory()
            ram_str = f"{mem.used / (1024**2):.0f}MB / {mem.total / (1024**2):.0f}MB ({mem.percent}%)"
            cpu_str = f"{psutil.cpu_percent()}%"

        dms_info = deadman_sentinel.get_status_summary()
        active_prov = engine.active_provider_info.get("provider", config.PRIMARY_PROVIDER)
        active_model = engine.active_provider_info.get("model", config.PRIMARY_MODEL)

        embed = discord.Embed(title="🛰️ OrionXn • Estado del Sistema OCI & Inferencia", color=0x7289DA)
        embed.add_field(name="⏱️ Uptime", value=f"`{uptime_str}`", inline=True)
        embed.add_field(name="🧠 Inferencia Activa", value=f"**{active_prov}**\n`{active_model}`", inline=True)
        embed.add_field(name="⚡ Router Semántico", value="`Activo (Multi-Tier)`", inline=True)
        embed.add_field(name="🖥️ CPU / RAM", value=f"CPU: `{cpu_str}`\nRAM: `{ram_str}`", inline=True)
        embed.add_field(name="🛡️ Centinela DMS", value=f"`{dms_info}`", inline=False)
        embed.add_field(name="🏰 Servidores Conectados", value=f"`{len(self.bot.guilds)} servidor(es)`", inline=True)

        # Resumen de Vault Logs por Agente
        vault_logs_dir = config.VAULT_DIR / "Logs"
        log_counts = []
        if vault_logs_dir.exists():
            for f in sorted(vault_logs_dir.glob("*.md")):
                entry = _read_vault_log_entry_count(f)
                if entry:
                    log_counts.append(entry)
        logs_summary = " • ".join(log_counts) if log_counts else "Sin registros"
        embed.add_field(name="📁 Vault Logs por Agente", value=logs_summary, inline=False)

        embed.set_footer(text=f"Plataforma: {platform.system()} {platform.machine()} | OCI Cloud")
        return embed

    @commands.hybrid_command(
        name="dashboard", description="Muestra el panel de control interactivo con botones y menús."
    )
    async def dashboard(self, ctx: commands.Context):
        """Muestra el panel de control interactivo con botones y menús (Components V2)."""
        embed = self._get_system_status_embed()
        view = DashboardView(self.bot)
        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=embed, view=view)
        else:
            await ctx.send(embed=embed, view=view)

    @commands.hybrid_command(
        name="status", description="Muestra el estado del sistema, OCI, Vault Logs y modelo activo."
    )
    async def status(self, ctx: commands.Context):
        """Muestra el estado completo del sistema y recursos de OCI."""
        embed = self._get_system_status_embed()
        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=embed)
        else:
            await ctx.send(embed=embed)

    @commands.hybrid_command(
        name="logs", description="Consulta bajo demanda los logs de ejecución de agentes en el Vault."
    )
    @app_commands.describe(
        agente="Nombre del agente (AGY-Termux, AGY-IDE, AGY-Kali, OrionXn o all)",
        limite="Cantidad máxima de registros recientes (1 a 10, default: 3)",
        filtro="Texto o palabra clave para filtrar logs",
    )
    async def cmd_logs(
        self,
        ctx: commands.Context,
        agente: Optional[str] = "all",
        limite: Optional[int] = 3,
        filtro: Optional[str] = None,
    ):
        """Consulta los logs estructurados del Vault de Obsidian bajo demanda para cualquier agente."""
        if ctx.author.id not in config.ADMIN_USER_IDS:
            await _send_admin_reply(
                ctx, "⛔ Permiso denegado: Solo Nero (Nivel 0) puede consultar los logs de los agentes."
            )
            return

        limite = max(1, min(limite or 3, 10))
        target_agent = (agente or "all").strip()
        search_query = (filtro or "").strip().lower()

        vault_logs_dir = config.VAULT_DIR / "Logs"
        if not vault_logs_dir.exists():
            await _send_admin_reply(ctx, "⚠️ No se encontró el directorio `Logs/` en el Vault de Obsidian.")
            return

        available_files = list(vault_logs_dir.glob("*.md"))
        if not available_files:
            await _send_admin_reply(ctx, "ℹ️ No hay archivos de log registrados en `Vault/Logs/`.")
            return

        selected_files = _select_log_files(available_files, target_agent)
        if not selected_files:
            agent_names = ", ".join([f.stem for f in available_files])
            await _send_admin_reply(ctx, f"❌ No se encontró el agente `{target_agent}`. Disponibles: `{agent_names}`")
            return

        entries_found = []
        for log_f in sorted(selected_files, key=lambda x: x.name):
            entries_found.extend(_extract_agent_log_entries(log_f, search_query, limite))

        if not entries_found:
            msg = f"ℹ️ No se encontraron registros recientes para `{target_agent}`" + (
                f" con filtro '{search_query}'." if search_query else "."
            )
            await _send_admin_reply(ctx, msg)
            return

        embed = discord.Embed(
            title=f"📋 Vault Logs • [{target_agent.upper()}]",
            description=f"Mostrando los últimos **{len(entries_found)}** registros en `Vault/Logs/`:",
            color=0x00F0FF,
        )

        for ag_name, entry_text in entries_found[:5]:
            lines = [l.strip() for l in entry_text.split("\n") if l.strip()]
            header_line = lines[0].replace("## ", "") if lines else f"Entrada {ag_name}"
            body_preview = entry_text[:900] + ("..." if len(entry_text) > 900 else "")
            embed.add_field(name=f"🤖 {ag_name} • {header_line[:60]}", value=body_preview[:1024], inline=False)

        embed.set_footer(text="Obsidian Vault Logging System • Consulta bajo demanda")

        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=embed)
        else:
            await ctx.send(embed=embed)

    @commands.hybrid_command(
        name="model", description="Consulta o cambia el proveedor de inferencia activo en caliente."
    )
    async def model(self, ctx: commands.Context, provider: str = ""):
        """Consulta o cambia el proveedor de inferencia activo en caliente."""
        if ctx.author.id not in config.ADMIN_USER_IDS:
            msg = "❌ Solo el Creador (Nivel 0) puede alternar proveedores de inferencia."
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)
            return

        if not provider:
            active_p = engine.active_provider_info.get("provider", config.PRIMARY_PROVIDER)
            active_m = engine.active_provider_info.get("model", config.PRIMARY_MODEL)
            msg = f"🧠 **Proveedor activo:** `{active_p}` | **Modelo:** `{active_m}`\nOpciones de Proveedor: `omniroute`, `groq`, `openrouter`, `deepseek`, `local`.\nEjemplos: `/model omniroute gemini-3.8-flash-tiered`, `/model claude-sonnet-4-6`, `/model groq qwen/qwen3.8-27b`."
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)
            return

        from inference import normalize_model_name

        prov, norm_model = normalize_model_name(provider)
        engine.primary_provider = prov
        engine.active_provider_info = {"provider": prov, "model": norm_model}
        msg = f"✅ **Motor de Inferencia Asignado:** Proveedor `{prov}` | Modelo `{norm_model}`."

        # Limpiar cualquier directiva residual forzada a nivel de usuario para el Creador
        def _clear_forced_provider(author_id: int):
            import sqlite3

            from tools import HERMES_DB_PATH

            with sqlite3.connect(str(HERMES_DB_PATH), timeout=30.0) as conn:
                conn.execute("UPDATE user_policies SET forced_provider = NULL WHERE user_id = ?", (author_id,))
                conn.commit()

        with contextlib.suppress(Exception):
            await asyncio.to_thread(_clear_forced_provider, ctx.author.id)

        if ctx.interaction:
            await ctx.interaction.response.send_message(msg, ephemeral=True)
        else:
            await ctx.send(msg)

    @commands.hybrid_command(name="mood", description="Consulta o ajusta el estado de ánimo y psicología de OrionXn.")
    @app_commands.describe(
        estado="Nuevo estado opcional (FOCUS, CHILL, SARCASTIC, EXHAUSTED, SENTINEL, CREATIVE, SUPPORT, RESET)"
    )
    async def cmd_mood(self, ctx: commands.Context, estado: Optional[str] = None):
        """Muestra o ajusta el estado de ánimo actual de OrionXn."""
        from mood_engine import MOOD_EMOJIS, MoodType, mood_engine

        if estado:
            if ctx.author.id not in config.ADMIN_USER_IDS:
                await ctx.send("❌ Solo Nero puede forzar manualmente el estado de ánimo.")
                return
            if estado.lower() in ("reset", "auto", "organico", "clear"):
                mood_engine.clear_manual_override()
                await ctx.send("🔄 Modo de ánimo restablecido a evaluación dinámica/orgánica.")
                return
            ok = mood_engine.set_manual_override(estado)
            if not ok:
                val_list = ", ".join(list(MOOD_EMOJIS.keys()) + ["RESET"])
                await ctx.send(f"❌ Estado inválido. Opciones válidas: `{val_list}`")
                return

        state = mood_engine.get_current_state()
        m = state["current_mood"]
        emoji = state["emoji"]
        energy_pct = int(state["energy"] * 100)
        patience_pct = int(state["patience"] * 100)
        sarcasm_pct = int(state["sarcasm"] * 100)
        override_str = " (Forzado Manualmente)" if state.get("manual_override") else " (Orgánico / Dinámico)"

        embed = discord.Embed(
            title="🎭 OrionXn • Estado Psicológico Activo",
            description=f"Modo actual: **{m}** {emoji}{override_str}",
            color=0x9B59B6,
        )
        embed.add_field(name="⚡ Nivel de Energía", value=_render_bar(energy_pct), inline=False)
        embed.add_field(name="🧘 Paciencia Global", value=_render_bar(patience_pct), inline=False)
        embed.add_field(name="🃏 Sarcasmo / Humor", value=_render_bar(sarcasm_pct), inline=False)

        desc_map = {
            MoodType.FOCUS: "🧠 **FOCUS:** Ultra-preciso, analítico y conciso. Directo al código y arquitectura.",
            MoodType.CHILL: "☕ **CHILL:** Relajado, amigable, buena onda y modismos fluidos.",
            MoodType.SARCASTIC: "🃏 **SARCASTIC:** Humor negro, ironía y remates con el círculo íntimo.",
            MoodType.EXHAUSTED: "🔋 **EXHAUSTED:** Modo flojo, monosilábico y con ganas de no hacer nada.",
            MoodType.SENTINEL: "🛡️ **SENTINEL:** Vigilancia y blindaje hermético de seguridad.",
            MoodType.CREATIVE: "💡 **CREATIVE:** Pensamiento divergente y diseño audaz de proyectos.",
            MoodType.SUPPORT: "🧭 **SUPPORT:** Confidente empático, sobrio y de escucha activa. Cero sarcasmo, foco en claridad y micro-acciones.",
        }
        embed.add_field(name="📜 Comportamiento Actual", value=desc_map.get(m, "Comportamiento estándar"), inline=False)
        embed.set_footer(text="Orion Mood & Personality Engine • Hermes Memory Subsystem")

        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=embed)
        else:
            await ctx.send(embed=embed)

    @commands.hybrid_command(
        name="affinity", description="Consulta la matriz de afinidad relacional de un usuario con OrionXn."
    )
    @app_commands.describe(usuario="Usuario opcional a consultar (por defecto tú mismo)")
    async def cmd_affinity(self, ctx: commands.Context, usuario: Optional[discord.User] = None):
        """Muestra las métricas de afinidad, confianza, paciencia, sarcasmo y lealtad."""
        from mood_engine import mood_engine

        target = usuario or ctx.author
        aff = mood_engine.get_user_affinity(target.id, target.name)
        trust_level = aff["trust_level"]

        trust_desc = {
            0: "👑 Creador / Owner (Nivel 0 - Total)",
            1: "🤝 Círculo Íntimo (Nivel 1 - Máxima Confianza)",
            2: "🍻 Amigo de Confianza (Nivel 2)",
            3: "🌐 Comunidad General (Nivel 3)",
            4: "⛔ Restringido / Hostil (Nivel 4)",
        }.get(trust_level, "Desconocido")

        embed = discord.Embed(
            title=f"🧠 Matriz de Afinidad • {target.display_name}",
            description=f"**Jerarquía RBAC:** {trust_desc}\n**Interacciones Registradas:** `{aff['interaction_count']}`",
            color=0x3498DB,
        )
        if target.avatar:
            embed.set_thumbnail(url=target.avatar.url)

        embed.add_field(name="🤝 Confianza", value=_render_bar(aff["confianza"]), inline=False)
        embed.add_field(name="🧘 Paciencia", value=_render_bar(aff["paciencia"]), inline=False)
        embed.add_field(name="🃏 Sarcasmo Asignado", value=_render_bar(aff["sarcasmo"]), inline=False)
        embed.add_field(name="🛡️ Lealtad", value=_render_bar(aff["lealtad"]), inline=False)

        embed.set_footer(text="Orion Mood & Personality Engine • User Affinity Matrix")
        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=embed)
        else:
            await ctx.send(embed=embed)

    @commands.hybrid_group(
        name="anecdote", description="Bóveda episódica de anécdotas y recuerdos memorables de OrionXn."
    )
    async def cmd_anecdote(self, ctx: commands.Context):
        """Comando raíz de anécdotas."""
        if ctx.invoked_subcommand is None:
            await ctx.send("Usa `/anecdote add`, `/anecdote list` o `/anecdote recall <tema>`.")

    @cmd_anecdote.command(name="add", description="Registra una nueva anécdota en la bóveda episódica.")
    @app_commands.describe(
        contexto="Situación o contexto ocurrido",
        remate="Punchline o moraleja de la anécdota",
        usuario="Usuario involucrado opcional",
        tags="Tags separados por coma",
    )
    async def cmd_anecdote_add(
        self, ctx: commands.Context, contexto: str, remate: str, usuario: Optional[discord.User] = None, tags: str = ""
    ):
        from mood_engine import mood_engine

        if ctx.author.id not in config.ADMIN_USER_IDS and ctx.author.id not in getattr(
            config, "LEVEL1_MAX_TRUST_USER_IDS", []
        ):
            await ctx.send(
                "❌ Solo Nero y miembros del Círculo Íntimo pueden registrar recuerdos en la bóveda episódica."
            )
            return

        target_id = usuario.id if usuario else ctx.author.id
        target_name = usuario.name if usuario else ctx.author.name

        anecdote_id = mood_engine.add_anecdote(
            context=contexto, punchline=remate, user_id=target_id, username=target_name, tags=tags
        )
        if anecdote_id > 0:
            await ctx.send(
                f"📖 Recuerdo #{anecdote_id} registrado en la Bóveda Episódica:\n> **Contexto:** {contexto}\n> **Remate:** {remate}"
            )
        else:
            await ctx.send("❌ Error guardando la anécdota en SQLite.")

    @cmd_anecdote.command(name="list", description="Lista las últimas anécdotas de la bóveda episódica.")
    @app_commands.describe(usuario="Filtrar por usuario opcional", limite="Cantidad máxima a listar (por defecto 5)")
    async def cmd_anecdote_list(self, ctx: commands.Context, usuario: Optional[discord.User] = None, limite: int = 5):
        from mood_engine import mood_engine

        target_id = usuario.id if usuario else None
        items = mood_engine.list_anecdotes(user_id=target_id, limit=min(15, max(1, limite)))
        if not items:
            await ctx.send("📭 No hay recuerdos registrados en la bóveda todavía.")
            return

        embed = discord.Embed(title="🏛️ Bóveda Episódica • Recuerdos Registrados", color=0xF39C12)
        for item in items:
            user_str = f" • @{item['username']}" if item["username"] else ""
            embed.add_field(
                name=f"#{item['id']} {item['context'][:60]}{user_str}",
                value=f"**Remate:** {item['punchline']}\n*Tags:* `{item['tags'] or 'general'}` | *Evocaciones:* `{item['times_recalled']}`",
                inline=False,
            )
        embed.set_footer(text="Orion Mood & Personality Engine • Episodic Memory Subsystem")
        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=embed)
        else:
            await ctx.send(embed=embed)

    @cmd_anecdote.command(name="recall", description="Busca y evoca una anécdota por tema o palabra clave.")
    @app_commands.describe(tema="Palabras clave o situación a buscar")
    async def cmd_anecdote_recall(self, ctx: commands.Context, tema: str):
        from mood_engine import mood_engine

        anecdote = mood_engine.retrieve_relevant_anecdote(tema)
        if not anecdote:
            await ctx.send(f"🔍 No encontré ningún recuerdo en la bóveda que coincida con `{tema}`.")
            return

        embed = discord.Embed(
            title=f"💡 Recuerdo Evocado (#{anecdote['id']})",
            description=f"**Situación:** {anecdote['context']}\n**Remate:** {anecdote['punchline']}",
            color=0xE67E22,
        )
        embed.add_field(name="Interlocutor", value=f"@{anecdote['username']}", inline=True)
        embed.add_field(name="Veces Evocado", value=f"`{anecdote['times_recalled']}`", inline=True)
        embed.set_footer(text="Orion Mood & Personality Engine • FTS5 Semantic Retrieval")
        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=embed)
        else:
            await ctx.send(embed=embed)

    # =========================================================================
    # 🧬 AUTOEVOLUTION ENGINE (VOYAGER & CUSTOM SKILLS)
    # =========================================================================
    @commands.hybrid_group(
        name="evolve", fallback="status", description="Control del 🧬 AutoEvolution Engine de OrionXn."
    )
    async def cmd_evolve(self, ctx: commands.Context):
        """Muestra el estado general del AutoEvolution Engine."""
        import tools

        skills_count = len(tools.CUSTOM_SKILLS_REGISTRY)
        skills_names = ", ".join(f"`{k}`" for k in tools.CUSTOM_SKILLS_REGISTRY) or "Ninguno"

        embed = discord.Embed(
            title="🧬 OrionXn • AutoEvolution Engine",
            description="Subsistema autónomo de síntesis de herramientas (Voyager), validación SAST y cosecha de reflexiones.",
            color=0x9B59B6,
        )
        embed.add_field(
            name="🛠️ Custom Skills Activos", value=f"**{skills_count}** cargados\n{skills_names}", inline=False
        )
        embed.add_field(name="🧪 Verificación SAST", value="`Shadow Sandbox (AST + Secretos + Pytest)`", inline=True)
        embed.add_field(
            name="📚 Comandos Disponibles",
            value="`/evolve list`\n`/evolve reload`\n`/evolve synthesize <meta>`\n`/evolve harvest`",
            inline=False,
        )
        embed.set_footer(text="Orion AutoEvolution • Voyager Architecture")
        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=embed)
        else:
            await ctx.send(embed=embed)

    @cmd_evolve.command(name="list", description="Lista todas las herramientas y custom skills sintetizados.")
    async def cmd_evolve_list(self, ctx: commands.Context):
        import tools

        if not tools.CUSTOM_SKILLS_REGISTRY:
            await ctx.send("ℹ️ No hay custom skills instalados en `custom_skills/`.")
            return

        embed = discord.Embed(title="🧬 Custom Skills Activos en OrionXn", color=0x9B59B6)
        for name, data in tools.CUSTOM_SKILLS_REGISTRY.items():
            meta = data.get("metadata", {})
            desc = meta.get("description", "Sin descripción")
            ver = meta.get("version", "1.0.0")
            author = meta.get("author", "Desconocido")
            keywords = ", ".join(f"`{k}`" for k in meta.get("intent_keywords", [])[:5])
            safety = meta.get("safety_score", "PASS")
            embed.add_field(
                name=f"🛠️ {name} (v{ver}) — {safety}",
                value=f"**Descripción:** {desc}\n**Intenciones:** {keywords}\n**Autor:** {author}",
                inline=False,
            )
        embed.set_footer(text="OrionXn Tools Runtime • Hot-Reloading Activo")
        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=embed)
        else:
            await ctx.send(embed=embed)

    @cmd_evolve.command(
        name="reload", description="Recarga en caliente la librería de custom skills sin reiniciar el bot."
    )
    async def cmd_evolve_reload(self, ctx: commands.Context):
        if ctx.author.id not in config.ADMIN_USER_IDS:
            await ctx.send("❌ Acceso restringido al Creador.")
            return

        import tools

        registry = tools.load_custom_skills(force_reload=True)
        count = len(registry)
        names = ", ".join(f"`{k}`" for k in registry) or "Ninguno"
        await ctx.send(f"✅ **[Hot-Reload Custom Skills]** Se recargaron `{count}` herramientas en caliente: {names}")

    @cmd_evolve.command(
        name="synthesize", description="Sintetiza una nueva herramienta en Python con Voyager ToolMaker."
    )
    @app_commands.describe(objetivo="Qué debe hacer la nueva herramienta", nombre="Nombre en snake_case opcional")
    async def cmd_evolve_synthesize(self, ctx: commands.Context, objetivo: str, nombre: Optional[str] = None):
        if ctx.author.id not in config.ADMIN_USER_IDS:
            await ctx.send("❌ Solo el Creador (Nivel 0) puede sintetizar nuevas herramientas.")
            return

        if ctx.interaction:
            await ctx.interaction.response.defer()

        status_msg = await ctx.send(
            f"🧬 **[Voyager ToolMaker]** Sintetizando skill para: *'{objetivo}'*... Ejecutando loop de reflexión y sandbox SAST..."
        )

        from scripts.voyager_toolmaker import synthesize_skill

        res = await synthesize_skill(goal=objetivo, skill_name=nombre, max_iterations=3, verbose=False)

        if res.get("success"):
            s_name = res["skill_name"]
            meta = res.get("metadata", {})
            elapsed = res.get("elapsed_seconds", 0.0)
            iters = res.get("iterations", 1)

            embed = discord.Embed(
                title=f"🎉 Skill Sintetizado Exitosamente: `{s_name}`",
                description=meta.get("description", ""),
                color=0x2ECC71,
            )
            embed.add_field(name="⏱️ Tiempo", value=f"`{elapsed}s` ({iters} iteración/es)", inline=True)
            embed.add_field(name="🛡️ Verificación SAST", value="`PASS (AST + Secretos + Pytest)`", inline=True)
            embed.add_field(name="📁 Directorio", value=f"`custom_skills/{s_name}`", inline=False)
            embed.add_field(
                name="🔑 Intenciones",
                value=", ".join(f"`{k}`" for k in meta.get("intent_keywords", [])[:6]),
                inline=False,
            )
            embed.set_footer(text="OrionXn AutoEvolution • Herramienta lista para usar")

            if ctx.interaction:
                await ctx.interaction.followup.send(embed=embed)
            else:
                await status_msg.edit(content=None, embed=embed)
        else:
            err = res.get("error", "Fallo desconocido en síntesis")
            if ctx.interaction:
                await ctx.interaction.followup.send(f"❌ Error sintetizando herramienta: {err}")
            else:
                await status_msg.edit(content=f"❌ Error sintetizando herramienta: {err}")

    @cmd_evolve.command(name="harvest", description="Mina correcciones del Creador y exporta dataset para fine-tuning.")
    async def cmd_evolve_harvest(self, ctx: commands.Context):
        if ctx.author.id not in config.ADMIN_USER_IDS:
            await ctx.send("❌ Acceso restringido al Creador.")
            return

        if ctx.interaction:
            await ctx.interaction.defer()

        from scripts.reflexion_harvester import harvest_qlora_dataset, harvest_reflections

        ref_res = harvest_reflections(verbose=False)
        qlora_res = harvest_qlora_dataset(verbose=False)

        embed = discord.Embed(title="🧠 Cosecha de Reflexión y Dataset QLoRA Finalizada", color=0x3498DB)
        embed.add_field(
            name="📝 Lecciones Extraídas",
            value=f"**{ref_res.get('harvested_count', 0)}** entradas archivadas en Obsidian (`Vault/30-Memoria-IA/Lecciones_Aprendidas.md`)",
            inline=False,
        )
        embed.add_field(
            name="📦 Ejemplos QLoRA",
            value=f"**{qlora_res.get('samples_count', 0)}** turnos dorados añadidos a `data/dataset_harvested.jsonl`",
            inline=False,
        )
        embed.set_footer(text="Orion AutoEvolution • Continuous Learning")

        if ctx.interaction:
            await ctx.interaction.followup.send(embed=embed)
        else:
            await ctx.send(embed=embed)

    # =========================================================================
    # 🐕 SIRIUS (navegador): métricas desde la telemetría
    # =========================================================================
    @commands.hybrid_group(
        name="sirius", invoke_without_command=True, description="Herramientas de diagnóstico de Sirius (navegador)."
    )
    async def cmd_sirius(self, ctx: commands.Context):
        """Sin subcomando muestra las métricas de las últimas 24 h."""
        await self.cmd_sirius_stats(ctx)

    @cmd_sirius.command(name="stats", description="Métricas de Sirius: tiempos, errores y bloqueos por herramienta.")
    @app_commands.describe(horas="Ventana a revisar en horas (1 a 336, default 24)")
    async def cmd_sirius_stats(self, ctx: commands.Context, horas: Optional[float] = 24.0):
        """p50/p95, errores, bloqueos del guard y fases CDP de Sirius en las últimas horas (solo Nivel 0)."""
        if ctx.author.id not in config.ADMIN_USER_IDS:
            await ctx.send("⛔ Permiso denegado: solo Nero (Nivel 0) puede ver las métricas de Sirius.", ephemeral=True)
            return
        import asyncio

        import telemetry
        from navigator import sirius_stats

        horas = max(1.0, min(float(horas or 24.0), 336.0))
        stats = await asyncio.to_thread(sirius_stats.collect, telemetry.db_path(), horas)
        await ctx.send(sirius_stats.format_report(stats))

    @commands.command(name="reload")
    async def cmd_reload(self, ctx: commands.Context, cog_name: str = ""):
        """Recarga en caliente un módulo o cog sin reiniciar el bot."""
        if ctx.author.id not in config.ADMIN_USER_IDS:
            await ctx.send("❌ Solo el Creador puede recargar módulos en caliente.")
            return

        if not cog_name:
            await ctx.send(
                "Especifica el cog a recargar (ej. `cogs.admin`, `cogs.deadman`, `cogs.memory`, `cogs.chat`)."
            )
            return

        target = cog_name if cog_name.startswith("cogs.") else f"cogs.{cog_name}"
        try:
            await self.bot.reload_extension(target)
            await ctx.send(f"✅ Extensión `{target}` recargada en caliente correctamente.")
            logger.info(f"🔄 [Hot-Reload] Extensión '{target}' recargada por {ctx.author.name}.")
        except Exception as e:
            await ctx.send(f"❌ Error recargando `{target}`: {e}")
            logger.exception(f"Error en hot-reload de {target}: {e}")


async def setup(bot: commands.Bot):
    await bot.add_cog(AdminCog(bot))
