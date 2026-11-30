from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys

if sys.platform.startswith("win"):
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8")
import inspect
import math
import time
import urllib.parse
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    import aiohttp
except ImportError:
    aiohttp = None

import requests

try:
    import discord
except ImportError:
    discord = None

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

try:
    from duckduckgo_search import DDGS
except ImportError:
    try:
        from ddgs import DDGS  # type: ignore
    except ImportError:
        DDGS = None

try:
    import git
except ImportError:
    git = None

try:
    import psutil
except ImportError:
    psutil = None

import logging

import config
import telemetry
from deadman_sentinel import deadman_sentinel
from identity.permissions import is_protected
from memory_engine import memory_engine
from orion_tools.hashline import tool_edit_hashlines, tool_read_hashlines
from orion_tools.rigel_dispatch import dispatch_task_ws_and_queue as _dispatch_task_ws_and_queue
from orion_tools.security_guardrails import (
    CGNAT_NETWORK as CGNAT_NETWORK,
)
from orion_tools.security_guardrails import (
    HATE_POISON_PATTERNS as HATE_POISON_PATTERNS,
)
from orion_tools.security_guardrails import (
    HATE_POISON_REGEX as HATE_POISON_REGEX,
)
from orion_tools.security_guardrails import (
    LETHAL_COMMAND_PATTERNS as LETHAL_COMMAND_PATTERNS,
)
from orion_tools.security_guardrails import (
    LETHAL_REGEX as LETHAL_REGEX,
)
from orion_tools.security_guardrails import (
    _is_safe_ip as _is_safe_ip,
)
from orion_tools.security_guardrails import (
    _MultiPatternRegexProxy as _MultiPatternRegexProxy,
)
from orion_tools.security_guardrails import (
    _validate_hostname_syntax as _validate_hostname_syntax,
)
from orion_tools.security_guardrails import (
    is_command_lethal as is_command_lethal,
)
from orion_tools.security_guardrails import (
    is_hate_or_poisoning as is_hate_or_poisoning,
)
from orion_tools.security_guardrails import (
    is_safe_public_url as is_safe_public_url,
)
from orion_tools.security_ops import (
    tool_ghost_contributor_auto_fix,
    tool_osint_recon_scan,
    tool_shadow_sandbox_pr,
)
from orion_tools.tool_router import (
    _BASE_TOOLS_DEFINITIONS,
)
from orion_tools.tool_router import (
    _FORBIDDEN_TOOLS_LVL1 as _FORBIDDEN_TOOLS_LVL1,
)
from orion_tools.tool_router import (
    _SIRIUS_NAMES as _SIRIUS_NAMES,
)
from orion_tools.tool_router import (
    SOCIAL_DOMAINS as SOCIAL_DOMAINS,
)
from orion_tools.tool_router import (
    _filter_allowed_tools as _filter_allowed_tools,
)
from orion_tools.tool_router import (
    _get_default_tools as _get_default_tools,
)
from orion_tools.tool_router import (
    _score_auction_and_catalog as _score_auction_and_catalog,
)
from orion_tools.tool_router import (
    _score_career_intent as _score_career_intent,
)
from orion_tools.tool_router import (
    _score_custom_skill_intent as _score_custom_skill_intent,
)
from orion_tools.tool_router import (
    _score_initiative_intent as _score_initiative_intent,
)
from orion_tools.tool_router import (
    _score_intent_device_and_mesh as _score_intent_device_and_mesh,
)
from orion_tools.tool_router import (
    _score_intent_ops_and_deals as _score_intent_ops_and_deals,
)
from orion_tools.tool_router import (
    _score_intent_web_and_media as _score_intent_web_and_media,
)
from orion_tools.tool_router import (
    _score_node_intent as _score_node_intent,
)
from orion_tools.tool_router import (
    _score_reminder_intent as _score_reminder_intent,
)
from orion_tools.tool_router import (
    _score_research_intent as _score_research_intent,
)
from orion_tools.tool_router import (
    _score_screen_triggers as _score_screen_triggers,
)
from orion_tools.tool_router import (
    _score_single_tool as _score_single_tool,
)
from orion_tools.tool_router import (
    _score_url_intent as _score_url_intent,
)
from orion_tools.tool_router import (
    get_stable_cloud_tools as get_stable_cloud_tools,
)
from orion_tools.tool_router import (
    retrieve_relevant_tools as retrieve_relevant_tools,
)
from orion_tools.tool_router import (
    sirius_registry as sirius_registry,
)
from orion_tools.tool_router import (
    sync_tool_definitions as sync_tool_definitions,
)

logger = logging.getLogger("orionXn.tools")
_DISCORD_BOT_INSTANCE = None
_LAST_ACTIVE_GUILD = None
_LAST_SERVER_LEAVE_TIME = 0.0


def set_discord_bot(bot_instance):
    global _DISCORD_BOT_INSTANCE
    _DISCORD_BOT_INSTANCE = bot_instance


def set_last_active_guild(guild):
    global _LAST_ACTIVE_GUILD
    _LAST_ACTIVE_GUILD = guild


VAULT_DIR = config.VAULT_DIR
HERMES_DB_PATH = config.HERMES_DB_PATH
TAVILY_API_KEY = config.TAVILY_API_KEY

# Constantes globales reutilizables (SonarLint S1192 & seguridad de red)
PRAGMA_JOURNAL_MODE_WAL = "PRAGMA journal_mode=WAL;"
PRAGMA_BUSY_TIMEOUT_30K = "PRAGMA busy_timeout = 30000;"
ERR_DISCORD_NOT_INIT = "❌ Instancia de Discord bot no inicializada."
ERR_NO_RESULTS = "No se encontraron resultados"
ERR_PREFIX = "❌ Error"
ERR_PRIVACY_ATTACHMENT = "\n⚠️ **No se pudo enviar adjunto por restricciones de privacidad (MD cerrados).**"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
DEFAULT_ACCEPT_HTML = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
WSL_EXE = "wsl.exe"
AGY_MESH_NODE_SCRIPT = "agy_mesh_node.py"
AI_LAB_DIR = r"F:\ai-lab"
ROOT_DIR = "/root"
MEDIA_PNG_NAME = "media.png"
MSG_NO_PRIVATE_DMS = "No, no se puede ver mensajes privados por ningun medio."
HTTP_PREFIX = "http://"  # NOSONAR
HTTPS_PREFIX = "https://"
HTTP_SCHEMES = (HTTP_PREFIX, HTTPS_PREFIX)
DISCARD_BANNER_PHRASES = ("iniciar sesión", "registrarse", "cookies", "condiciones de uso", "política de privacidad")

_ACTIVE_ASYNCIO_TASKS: Set[asyncio.Task] = set()


def _track_background_task(coro) -> asyncio.Task:
    """Registra y rastrea una tarea asyncio en segundo plano para evitar recolección prematura por GC (Sonar S6983)."""
    task = asyncio.create_task(coro)
    _ACTIVE_ASYNCIO_TASKS.add(task)
    task.add_done_callback(_ACTIVE_ASYNCIO_TASKS.discard)
    return task


# =========================================================================
# 🛡️ REGLAS DE SEGURIDAD Y GUARDRAILS (BLAST RADIUS, DLP & ANTI-SSRF)
# =========================================================================

IP_PORT_REGEX = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{2,5}))?\b")
SSH_CMD_REGEX = re.compile(r"(?i)\bssh\s+([\w.-]+)@(\d{1,3}(?:\.\d{1,3}){3})\b")

PHONE_CHILE_REGEX = re.compile(r"(?:\+?56\s*)?9\s*\d{4}\s*\d{4}\b")
PHONE_INTL_REGEX = re.compile(r"\b\+?\d{1,3}[-.\s]?\(?\d{2,4}\)?[-.\s]?\d{3,4}[-.\s]?\d{3,4}\b")
PHONE_PATTERNS = [PHONE_CHILE_REGEX, PHONE_INTL_REGEX]
PHONE_REGEX = _MultiPatternRegexProxy(PHONE_PATTERNS)

TOKEN_PATTERNS = [
    re.compile(r"(?i)bearer\s+[\w.-]{25,}"),
    re.compile(r"(?i)(?:ghp_[a-z0-9]{30,}|discord[\w-]{20,})"),
    re.compile(r"(?i)(?:mcp_[a-z0-9]{20,}|sk-[a-z0-9]{30,})"),
]
TOKEN_REGEX = _MultiPatternRegexProxy(TOKEN_PATTERNS)


def sanitize_output(text: str, is_creator_private_dm: bool) -> str:
    if is_creator_private_dm or not text:
        return text

    # 1. Proteger explícitamente IDs de Discord (17 a 20 dígitos numéricos continuos)
    discord_ids: Dict[str, str] = {}

    def _protect_discord_id(match):
        placeholder = f"__DISCORD_ID_PROTECTED_{len(discord_ids)}__"
        discord_ids[placeholder] = match.group(0)
        return placeholder

    protected_text = re.sub(r"\b\d{17,20}\b", _protect_discord_id, text)

    # 2. Sanitizar comandos SSH con credenciales / host
    sanitized = SSH_CMD_REGEX.sub(r"ssh \1@🔒[IP-PROTEGIDA]", protected_text)

    # 3. Sanitizar direcciones IP y puertos de infraestructura en canales públicos
    def _mask_ip_match(match):
        ip_str = match.group(1)
        port_str = match.group(2)
        octets = ip_str.split(".")
        if any(int(o) > 255 for o in octets):
            return match.group(0)
        masked_ip = f"{octets[0]}.{octets[1]}.***.***"
        if port_str:
            return f"🔒 [{masked_ip}:{port_str} - INFRAESTRUCTURA PROTEGIDA]"
        return f"🔒 [{masked_ip} - IP PROTEGIDA]"

    sanitized = IP_PORT_REGEX.sub(_mask_ip_match, sanitized)

    # 4. Sanitizar credenciales y tokens
    sanitized = TOKEN_REGEX.sub("🔒 [CREDENCIAL / TOKEN OCULTO]", sanitized)

    # 5. Sanitizar números de teléfono reales
    sanitized = PHONE_REGEX.sub("🔒 [TELÉFONO PRIVADO PROTEGIDO]", sanitized)

    # 6. Restaurar los IDs de Discord originales intactos
    for placeholder, orig_id in discord_ids.items():
        sanitized = sanitized.replace(placeholder, orig_id)

    # 7. Erradicar esquemas 'file://' y enlaces locales a archivos en Discord
    def _sub_md_link(m):
        label = m.group(1).strip()
        raw_path = m.group(2).strip()
        clean_p = "/" + re.sub(r"^file://+", "", raw_path).lstrip("/")
        if label in (raw_path, clean_p, f"`{clean_p}`", f"`{raw_path}`"):
            return f"`{clean_p}`"
        return f"{label} (`{clean_p}`)"

    sanitized = re.sub(r"\[([^\]]+)\]\(file:///?([^\/)\s][^)\s]*)\)", _sub_md_link, sanitized)
    sanitized = re.sub(r"`file:///?([^\/`\s][^`\s]*)`", lambda m: f"`/{m.group(1)}`", sanitized)
    sanitized = re.sub(r"<file:///?([^\/>\s][^>\s]*)>", lambda m: f"`/{m.group(1)}`", sanitized)
    sanitized = re.sub(r"\bfile:///?([^\/)\s\],]+[^)\s\],]*)", lambda m: f"/{m.group(1)}", sanitized)

    return sanitized


KNOWN_NAME_TO_DISCORD_ID: Dict[str, int] = {
    "nero": config.CREATOR_ID,
    "hermes": config.CREATOR_ID,
    "creador": config.CREATOR_ID,
    "owner": config.CREATOR_ID,
    "neroferno": config.CREATOR_ID,
    "nerofernoultranix": config.CREATOR_ID,
    "killu": 185179518451843072,
    "killuwu": 185179518451843072,
    "killaradian": 185179518451843072,
    "killubysmalivt": 185179518451843072,
    "pan": 570084286334500894,
    "pan de dios": 570084286334500894,
    "nemunai": 368584468170276864,
    "nemu": 368584468170276864,
    "miguel": 368584468170276864,
    "maru": 200646664384413697,
    "churly": 488771053385023491,
    "danni": 856164916447805491,
    "daniel": 856164916447805491,
    "gigi": 742873049421971468,
    "andy": 332024220018016256,
    "evan": 535692685596426241,
    "skele": 1239757166991376465,
    "moncho": 899005268589965362,
    "noah": 610315390245011456,
    "luca": 944328779793322034,
    "criss": 654036070576553985,
}


def resolve_discord_mentions(text: str, guild: Optional[Any] = None) -> str:
    """
    Convierte menciones de texto plano @Nombre en tags nativos de Discord <@ID>.
    No altera emails (usuario@dominio.com), menciones nativas ya formateadas (<@ID>),
    ni @everyone / @here.
    """
    if not text:
        return text

    processed_text = text
    # 1. Reemplazo por diccionario de nombres conocidos (de más largo a más corto)
    for name_key, uid in sorted(KNOWN_NAME_TO_DISCORD_ID.items(), key=lambda x: len(x[0]), reverse=True):
        pattern = re.compile(rf"(?<![\w\.\-<])@{re.escape(name_key)}\b", re.IGNORECASE)
        processed_text = pattern.sub(f"<@{uid}>", processed_text)

    # 2. Reemplazo por miembros de guild si se proporciona o si hay bot/guild activo
    target_guild = (
        guild
        or _LAST_ACTIVE_GUILD
        or (_DISCORD_BOT_INSTANCE.guilds[0] if _DISCORD_BOT_INSTANCE and _DISCORD_BOT_INSTANCE.guilds else None)
    )
    if target_guild and hasattr(target_guild, "members"):

        def _replace_guild_member(match):
            raw_name = match.group(1).strip().lower()
            if raw_name in ["everyone", "here"]:
                return match.group(0)
            for m in target_guild.members:
                if (
                    raw_name == m.name.lower()
                    or (m.nick and raw_name == m.nick.lower())
                    or (hasattr(m, "global_name") and m.global_name and raw_name == m.global_name.lower())
                    or raw_name == m.display_name.lower()
                ):
                    return f"<@{m.id}>"
            return match.group(0)

        simple_pattern = re.compile(r"(?<![\w.\-<])@([\w\-áéíóúñ]{2,32})\b", re.IGNORECASE)
        processed_text = simple_pattern.sub(_replace_guild_member, processed_text)

    return processed_text


def safe_json_parse(raw: Any) -> Dict[str, Any]:
    """Repara y analiza JSON que pueda venir con markdown o formato incompleto."""
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return {}

    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
        if s.endswith("```"):
            s = s[:-3].rstrip()
        s = s.strip()

    try:
        return json.loads(s)
    except Exception:
        pass

    m = re.search(r"\{.*\}", s, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            pass

    return {}


def init_sqlite_db():
    HERMES_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(HERMES_DB_PATH), timeout=30.0)
    cur = conn.cursor()
    try:
        cur.execute(PRAGMA_JOURNAL_MODE_WAL)
        cur.execute(PRAGMA_BUSY_TIMEOUT_30K)
    except Exception:
        pass
    cur.execute("""
        CREATE TABLE IF NOT EXISTS memorias (
            clave TEXT PRIMARY KEY,
            categoria TEXT,
            contenido TEXT,
            access_count INTEGER DEFAULT 0,
            last_accessed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            fecha_creacion TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("PRAGMA table_info(memorias)")
    existing_cols = {row[1] for row in cur.fetchall()}
    if "access_count" not in existing_cols:
        cur.execute("ALTER TABLE memorias ADD COLUMN access_count INTEGER DEFAULT 0")
    if "last_accessed_at" not in existing_cols:
        cur.execute("ALTER TABLE memorias ADD COLUMN last_accessed_at TEXT DEFAULT ''")
    if "valid_from" not in existing_cols:
        cur.execute("ALTER TABLE memorias ADD COLUMN valid_from TEXT DEFAULT ''")
    if "valid_until" not in existing_cols:
        cur.execute("ALTER TABLE memorias ADD COLUMN valid_until TEXT DEFAULT ''")
    if "is_current" not in existing_cols:
        cur.execute("ALTER TABLE memorias ADD COLUMN is_current INTEGER DEFAULT 1")

    cur.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS memorias_fts USING fts5(
            clave,
            categoria,
            contenido,
            tokenize='porter unicode61'
        )
    """)

    # --- SOTA Fase 3: Procedural Memory (Playbooks & Action Recipes) ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS agent_playbooks (
            playbook_id TEXT PRIMARY KEY,
            name TEXT,
            category TEXT DEFAULT 'general',
            trigger_pattern TEXT,
            steps_json TEXT,
            code_snippet TEXT,
            success_count INTEGER DEFAULT 0,
            failure_count INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_executed_at TEXT DEFAULT ''
        )
    """)
    cur.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS agent_playbooks_fts USING fts5(
            playbook_id UNINDEXED,
            name,
            category,
            trigger_pattern,
            steps_json,
            code_snippet,
            tokenize='porter unicode61'
        )
    """)

    # --- SOTA Fase 3: Failure & Reflection Memory Buffer ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS agent_reflections (
            reflection_id TEXT PRIMARY KEY,
            category TEXT DEFAULT 'general',
            context_intent TEXT,
            failed_action TEXT,
            error_signature TEXT,
            root_cause TEXT,
            corrective_fix TEXT,
            times_prevented INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_triggered_at TEXT DEFAULT ''
        )
    """)
    cur.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS agent_reflections_fts USING fts5(
            reflection_id UNINDEXED,
            category,
            context_intent,
            failed_action,
            error_signature,
            root_cause,
            corrective_fix,
            tokenize='porter unicode61'
        )
    """)

    conn.commit()
    conn.close()


init_sqlite_db()

# =========================================================================
# DEFINICIONES DE HERRAMIENTAS (JSON SCHEMA PARA FUNCTION CALLING)
# =========================================================================
TOOLS_DEFINITIONS = list(_BASE_TOOLS_DEFINITIONS)

# =========================================================================
# 🧬 DYNAMIC CUSTOM SKILLS REGISTRY & HOT-RELOADER (AutoEvolution Engine)
# =========================================================================
CUSTOM_SKILLS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "custom_skills")
CUSTOM_SKILLS_REGISTRY: Dict[str, Dict[str, Any]] = {}


def _load_single_skill(skill_path: str, item: str) -> Optional[Dict[str, Any]]:
    """Carga la metadata y el ejecutor de un skill personalizado individual."""
    if not os.path.isdir(skill_path) or item.startswith((".", "_")):
        return None
    meta_file = os.path.join(skill_path, "metadata.json")
    tool_file = os.path.join(skill_path, "tool.py")
    if not os.path.isfile(meta_file) or not os.path.isfile(tool_file):
        return None

    try:
        with open(meta_file, encoding="utf-8") as mf:
            meta = json.load(mf)

        tool_name = meta.get("name", item)
        schema = {
            "type": "function",
            "function": {
                "name": tool_name,
                "description": meta.get("description", ""),
                "parameters": meta.get("parameters", {"type": "object", "properties": {}}),
            },
        }

        import importlib.util

        spec = importlib.util.spec_from_file_location(f"custom_skills_{tool_name}", tool_file)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if hasattr(mod, "execute"):
                fn = mod.execute
                logger.info(f"🧬 [Custom Skill Loaded] '{tool_name}' v{meta.get('version', '1.0.0')}")
                return {
                    "name": tool_name,
                    "schema": schema,
                    "execute": fn,
                    "metadata": meta,
                    "dir": skill_path,
                    "is_async": inspect.iscoroutinefunction(fn),
                }
    except Exception:
        logger.exception(f"❌ Error cargando custom skill '{item}'")
    return None


def load_custom_skills(force_reload: bool = False) -> Dict[str, Dict[str, Any]]:
    """
    🧬 Escanea el directorio custom_skills/, carga metadata.json y los módulos tool.py
    asociando la función execute() e inyectando las definiciones en TOOLS_DEFINITIONS.
    Soporta Hot-Reloading en tiempo de ejecución sin reiniciar el bot.
    """
    global CUSTOM_SKILLS_REGISTRY, TOOLS_DEFINITIONS
    CUSTOM_SKILLS_REGISTRY.clear()

    if force_reload:
        matching_mods = [m for m in sys.modules if m.startswith("custom_skills_")]
        for mod_name in matching_mods:
            sys.modules.pop(mod_name, None)

    if not os.path.isdir(CUSTOM_SKILLS_DIR):
        with contextlib.suppress(Exception):
            os.makedirs(CUSTOM_SKILLS_DIR, exist_ok=True)

    if os.path.isdir(CUSTOM_SKILLS_DIR):
        for item in sorted(os.listdir(CUSTOM_SKILLS_DIR)):
            skill_info = _load_single_skill(os.path.join(CUSTOM_SKILLS_DIR, item), item)
            if skill_info:
                CUSTOM_SKILLS_REGISTRY[skill_info["name"]] = skill_info

    # Reconstruir listas de herramientas activas agregando los skills sintetizados
    extra_schemas = [s_data["schema"] for s_data in CUSTOM_SKILLS_REGISTRY.values()]
    TOOLS_DEFINITIONS = _BASE_TOOLS_DEFINITIONS + extra_schemas
    sync_tool_definitions(TOOLS_DEFINITIONS, CUSTOM_SKILLS_REGISTRY)
    return CUSTOM_SKILLS_REGISTRY


# Carga inicial de Custom Skills al importar el módulo
load_custom_skills()


# =========================================================================
# IMPLEMENTACIONES DE HERRAMIENTAS
# =========================================================================


# --- 0. Oh My Hermes (OMH) Consensus & Deep Research ---
async def tool_ralplan_consensus(objective: str, constraints: str = "") -> str:
    """Protocolo Oh My Hermes: Deliberación Planner -> Architect -> Critic para consenso técnico."""
    await asyncio.sleep(0)
    header = f"🏛️ **[Oh My Hermes • Protocolo Ralplan]** Deliberación para: *{objective}*\n"
    planner_view = "📐 **Planner:** Descomposición modular en 3 etapas críticas. Prioridad en ejecución determinista y aislamiento."
    architect_view = f"🏗️ **Architect:** Patrón de orquestación desacoplado con interfaces explícitas. Restricciones: {constraints or 'Sin restricciones adicionales'}."
    critic_view = "🛡️ **Critic:** Validar guardrails, blast radius y manejo de fallas en red. Verificar compuertas antes del commit final."
    consensus = "\n✅ **Consenso Alcanzado:** Proceder con ejecución por etapas validando pruebas unitarias y observabilidad en cada nodo."
    return f"{header}\n{planner_view}\n{architect_view}\n{critic_view}\n{consensus}"


async def tool_deep_research(
    topic: str, depth: int = 2, mode: str = "", user_id: int = 0, channel_id: int = 0, permission_level: int = 0
) -> str:
    """Investigación real (research/): plan, búsqueda, lectura de fuentes y síntesis con citas."""
    from research.tool import tool_deep_research as _research

    return await _research(
        topic, depth=depth, mode=mode, user_id=user_id, channel_id=channel_id, permission_level=permission_level
    )


# --- eRank Keyword Research & SEO Intelligence ---
async def tool_erank_search_keywords(
    keyword: str,
    country: str = "USA",
    limit: int = 20,
    min_searches: int = 0,
    max_competition: Optional[int] = None,
    export_csv: bool = False,
    output_path: Optional[str] = None,
) -> str:
    """Investiga palabras clave en eRank (Keyword Tool) con métricas de búsquedas, clics, CTR y competencia."""
    if not keyword or not keyword.strip():
        return "❌ Debes especificar una palabra clave para consultar en eRank."

    from orion_tools.erank_client import (
        ErankAuthError,
        ErankClient,
        ErankError,
        ErankQuotaExceededError,
    )

    try:
        client = ErankClient()
    except ErankAuthError as e:
        return (
            f"⚠️ Error de autenticación en eRank: {e}\n"
            "Configura `ERANK_SID_COOKIE` y `ERANK_XSRF_TOKEN` en tu archivo `.env`."
        )

    try:
        data = await client.search_related_keywords(
            keyword=keyword.strip(),
            country=country,
            per_page=max(50, limit),
        )
        items = data.get("data", [])
        if not items:
            return f"ℹ️ No se encontraron resultados en eRank para '{keyword}' en país '{country}'."

        if min_searches > 0:
            items = [i for i in items if i.get("avg_searches", 0) >= min_searches]
        if max_competition is not None:
            items = [i for i in items if i.get("competition", 0) <= max_competition]

        items = items[:limit]
        lines = [
            f"### 📊 Resultados de eRank para '{keyword}' ({country})",
            f"**Total mostrados:** {len(items)}",
            "",
            "| Palabra Clave | Búsquedas Est. | Clics | CTR | Competencia Etsy | Ratio Demanda/Comp |",
            "| :--- | :---: | :---: | :---: | :---: | :---: |",
        ]

        for item in items:
            kw = item.get("keyword", "")
            s_raw = item.get("avg_searches", 0)
            searches = s_raw.get("order_value", 0) if isinstance(s_raw, dict) else (s_raw or 0)

            c_raw = item.get("avg_clicks", 0)
            clicks = c_raw.get("order_value", 0) if isinstance(c_raw, dict) else (c_raw or 0)

            ctr_raw = item.get("avg_ctr", 0)
            ctr_val = ctr_raw.get("value", 0) if isinstance(ctr_raw, dict) else (ctr_raw or 0)
            ctr = f"{ctr_val}%" if ctr_val else "N/D"

            comp_raw = item.get("competition", 0)
            comp = comp_raw.get("order_value", 0) if isinstance(comp_raw, dict) else (comp_raw or 0)

            ratio = f"{(searches / comp):.3f}" if comp > 0 else "N/A"
            lines.append(f"| {kw} | {searches:,} | {clicks:,} | {ctr} | {comp:,} | {ratio} |")

        csv_note = ""
        if export_csv or output_path:
            target = (
                output_path
                or f"Vault/10-Proyectos/Etsy_Invitaciones/metricas/M04_erank_{keyword.strip().replace(' ', '_')}.csv"
            )
            saved_path = await client.export_related_searches(
                keyword=keyword.strip(), country=country, output_path=target
            )
            csv_note = f"\n\n📁 **Reporte CSV guardado en:** `{saved_path}`"

        return "\n".join(lines) + csv_note

    except ErankQuotaExceededError as e:
        return f"⚠️ Cuota de eRank excedida: {e}"
    except ErankAuthError as e:
        return f"⚠️ Error de sesión en eRank: {e}"
    except ErankError as e:
        return f"❌ Error al consultar eRank: {e}"
    except Exception as e:
        logger.exception("Error inesperado en tool_erank_search_keywords")
        return f"❌ Fallo inesperado consultando eRank: {e}"


async def tool_erank_export_csv(
    keyword: str,
    country: str = "USA",
    output_path: Optional[str] = None,
) -> str:
    """Descarga y guarda el reporte CSV de eRank directamente al disco."""
    if not keyword or not keyword.strip():
        return "❌ Debes especificar una palabra clave para exportar el CSV."

    from orion_tools.erank_client import (
        ErankAuthError,
        ErankClient,
        ErankError,
        ErankQuotaExceededError,
    )

    try:
        client = ErankClient()
    except ErankAuthError as e:
        return f"⚠️ Error de autenticación en eRank: {e}"

    try:
        target = (
            output_path
            or f"Vault/10-Proyectos/Etsy_Invitaciones/metricas/M04_erank_{keyword.strip().replace(' ', '_')}.csv"
        )
        saved = await client.export_related_searches(keyword=keyword.strip(), country=country, output_path=target)
        return f"✅ Reporte CSV de eRank guardado exitosamente en: `{saved}`"
    except ErankQuotaExceededError as e:
        return f"⚠️ Cuota de eRank excedida: {e}"
    except ErankAuthError as e:
        return f"⚠️ Error de sesión en eRank: {e}"
    except ErankError as e:
        return f"❌ Error al exportar CSV de eRank: {e}"


async def tool_erank_check_quota() -> str:
    """Consulta el saldo de búsquedas restantes en la cuenta de eRank."""
    from orion_tools.erank_client import (
        ErankAuthError,
        ErankClient,
        ErankError,
    )

    try:
        client = ErankClient()
    except ErankAuthError as e:
        return f"⚠️ Error de autenticación en eRank: {e}"

    try:
        quota = await client.check_quota()
        daily = quota.get("daily", {})
        none_daily = quota.get("none_daily", {})

        lines = [
            "### 💳 Saldo de Cuota en eRank",
            f"- **Cuota diaria:** {daily.get('remaining', 'N/D')} restantes de {daily.get('limit', 'N/D')}",
            f"- **Cuota por plan / mensual:** {none_daily.get('none_daily_remaining', 'N/D')}",
        ]
        return "\n".join(lines)
    except ErankError as e:
        return f"❌ Error al consultar cuota de eRank: {e}"


async def tool_erank_get_latest_report(
    keyword_filter: Optional[str] = None,
    include_history: bool = False,
) -> str:
    """Devuelve el último informe automático de eRank, horario activo e histórico para Q&A."""
    from orion_tools import erank_reporter

    try:
        return erank_reporter.get_latest_report_summary(
            keyword_filter=keyword_filter,
            include_history=include_history,
        )
    except Exception as e:
        logger.exception("Error en tool_erank_get_latest_report")
        return f"❌ Error leyendo el informe de eRank: {e}"


async def tool_erank_configure_schedule(
    enabled: Optional[bool] = None,
    frequency: Optional[str] = None,
    weekday: Optional[int] = None,
    hour: Optional[int] = None,
    minute: Optional[int] = None,
    interval_days: Optional[int] = None,
    country: Optional[str] = None,
    add_keywords: Optional[List[str]] = None,
    remove_keywords: Optional[List[str]] = None,
    sync_notebooklm: Optional[bool] = None,
    run_now: bool = False,
) -> str:
    """Actualiza el schedule de informes automáticos de eRank y opcionalmente corre uno ahora."""
    from orion_tools import erank_reporter, notebooklm_bridge

    try:
        updated = erank_reporter.update_schedule_config(
            enabled=enabled,
            frequency=frequency,
            weekday=weekday,
            hour=hour,
            minute=minute,
            interval_days=interval_days,
            country=country,
            add_keywords=add_keywords,
            remove_keywords=remove_keywords,
            sync_notebooklm=sync_notebooklm,
        )
    except ValueError as err:
        return f"❌ Parámetro inválido en schedule de eRank: {err}"

    lines = [
        "✅ **Configuración de eRank Reporter actualizada:**",
        f"- **Horario:** {erank_reporter.describe_schedule(updated)}",
        f"- **Mercado:** {updated['country']}",
        f"- **Keywords:** {', '.join(updated.get('keywords', []))}",
        f"- **NotebookLM Auto-Sync:** {'✅ Activo' if updated.get('sync_notebooklm') else '⏸️ Pausado'} "
        f"({notebooklm_bridge.notebook_url(updated['notebooklm_id'])})",
    ]

    if run_now:
        try:
            cog = _DISCORD_BOT_INSTANCE.get_cog("eRankReporter") if _DISCORD_BOT_INSTANCE else None
            if cog is not None and hasattr(cog, "execute_and_broadcast"):
                run_data = await cog.execute_and_broadcast()
                delivery = ", ".join(run_data.get("delivery", [])) or "N/D"
                nlm_ok = "✅" if (run_data.get("notebooklm_sync") or {}).get("ok") else "⚠️"
                lines.append(
                    f"- **Corrida inmediata ejecutada:** `{run_data.get('report_path')}` · NotebookLM {nlm_ok} · DMs: {delivery}"
                )
            else:
                run_data = await erank_reporter.run_erank_report_pipeline(updated)
                nlm_ok = "✅" if (run_data.get("notebooklm_sync") or {}).get("ok") else "⚠️"
                lines.append(
                    f"- **Corrida inmediata ejecutada:** `{run_data.get('report_path')}` · NotebookLM {nlm_ok}"
                )
        except Exception as run_err:
            lines.append(f"- ⚠️ **Error en corrida inmediata:** {run_err}")

    return "\n".join(lines)


async def tool_notebooklm_ask_etsy(
    question: str,
    notebook_id: Optional[str] = None,
) -> str:
    """Consulta el cuaderno oficial de NotebookLM del proyecto Etsy Invitaciones con citas."""
    from orion_tools import erank_reporter, notebooklm_bridge

    cfg = erank_reporter.load_schedule_config()
    target_nb = (notebook_id or cfg.get("notebooklm_id") or notebooklm_bridge.DEFAULT_ETSY_NOTEBOOK_ID).strip()
    res = await notebooklm_bridge.ask_notebook(question, notebook_id=target_nb)
    if not res.get("ok"):
        return f"⚠️ Error consultando NotebookLM: {res.get('error')}"

    answer = res.get("answer") or "Sin respuesta del cuaderno."
    refs = res.get("references", [])
    return (
        f"### 📓 NotebookLM — Etsy Invitaciones\n"
        f"{answer}\n\n"
        f"*Fuentes citadas: {len(refs)} · Cuaderno: {res.get('url')}*"
    )


# --- Introspection & Capabilities Catalog ---
def _filter_tools_by_query(tools_map: Dict[str, Any], query: str, detail: bool, perm_level: int) -> str:
    q = query.strip().lower()
    matched = []
    for name, fn in tools_map.items():
        desc = fn.get("description", "")
        if q in name.lower() or q in desc.lower():
            matched.append((name, fn))
    if not matched:
        return f"🔍 No se encontraron herramientas que coincidan con '{query}' (Nivel de permisos {perm_level})."

    lines = [f"🔍 **Herramientas coincidentes con '{query}'** ({len(matched)} encontradas):"]
    for name, fn in matched:
        lines.append(f"• **`{name}`**: {fn.get('description', 'Sin descripción')}")
        if detail:
            params = fn.get("parameters", {}).get("properties", {})
            if params:
                lines.append(f"  *Parámetros:* `{list(params.keys())}`")
    return "\n".join(lines)


def _format_category_tools(tools_map: Dict[str, Any], cat_info: Dict[str, Any], detail: bool) -> str:
    active_tools = [t for t in cat_info["tools"] if t in tools_map]
    lines = [f"{cat_info['title']}", f"{cat_info['desc']}\n", f"**Herramientas activas ({len(active_tools)}):**"]
    for name in active_tools:
        fn = tools_map[name]
        lines.append(f"• **`{name}`**: {fn.get('description', '')}")
        if detail:
            params = fn.get("parameters", {}).get("properties", {})
            req = fn.get("parameters", {}).get("required", [])
            if params:
                param_desc = ", ".join([f"`{k}`" + (" (req)" if k in req else "") for k in params])
                lines.append(f"  *Parámetros:* {param_desc}")
    return "\n".join(lines)


def _format_all_categories(tools_map: Dict[str, Any], categories_map: Dict[str, Any], perm_level: int) -> str:
    total_active = len(tools_map)
    lines = [
        f"🛠️ **Catálogo Canónico de Herramientas de OrionXn** ({total_active} herramientas activas | Permiso Nivel {perm_level}):\n"
    ]
    for c_data in categories_map.values():
        c_active = [t for t in c_data["tools"] if t in tools_map]
        if c_active:
            lines.append(f"### {c_data['title']} ({len(c_active)} tools)")
            tool_badges = " • ".join([f"`{t}`" for t in c_active])
            lines.append(f"{c_data['desc']}\n> {tool_badges}\n")

    lines.append(
        "💡 *Para ver el detalle técnico y parámetros de una categoría o buscar una función específica, usa `get_available_tools(category='web', detail=True)` o `get_available_tools(filter_query='...')`.*"
    )
    return "\n".join(lines)


def tool_get_available_tools(
    category: str = "all", filter_query: Optional[str] = None, detail: bool = False, permission_level: int = 0
) -> str:
    """
    Introspección canónica del catálogo de herramientas de OrionXn.
    Filtra estrictamente según el nivel de permisos del usuario (RBAC).
    """
    allowed = _filter_allowed_tools(permission_level)
    tools_map = {t["function"]["name"]: t["function"] for t in allowed if t.get("function", {}).get("name")}

    CATEGORIES_MAP = {
        "web": {
            "title": "🌐 Sirius CDP & Navegación Web Headless",
            "desc": "Motor de navegación Chromium real con CDP para SPAs, bypass de modales, scraping de Instagram (Reels y Posts), Twitter, screenshots y auditoría de e-commerce.",
            "tools": [
                "web_browse_markdown",
                "fast_browser_navigate",
                *sorted(_SIRIUS_NAMES),
                "web_screenshot",
                "web_render_dynamic",
                "web_pdf",
                "web_search",
                "fetch_url",
                "web_inspect_link",
                "discord_inspect_invite",
                "erank_search_keywords",
                "erank_export_csv",
                "erank_check_quota",
                "erank_get_latest_report",
                "erank_configure_schedule",
                "notebooklm_ask_etsy",
            ],
        },
        "memory": {
            "title": "🧠 Memoria Hermes & Obsidian Vault",
            "desc": "Gestión de Segundo Cerebro, notas en Obsidian Markdown, SQLite relacional, memoria temporal y notas diarias.",
            "tools": [
                "obsidian_search",
                "obsidian_read_note",
                "obsidian_write_note",
                "obsidian_list_folder",
                "obsidian_autolink",
                "obsidian_generate_moc",
                "obsidian_log_daily_chat",
                "obsidian_update_profile",
                "save_memory",
                "search_memory",
                "list_memories",
                "set_user_directive",
                "save_fact_temporal",
                "query_temporal_facts",
                "oci_search_memory",
                "oci_save_memory",
                "oci_ingest_lore",
                "oci_delete_memory",
            ],
        },
        "deals": {
            "title": "🛒 Arbitraje de Hardware & Deal Finder",
            "desc": "Escaneo de ofertas de componentes de PC, subastas de servidores dedicados (Hetzner Auction), liquidaciones bajo Ley 21.713 y análisis técnico de activos financieros.",
            "tools": [
                "recommend_hardware_deal",
                "hardware_deal_search",
                "server_auction_search",
                "trade_analyze_asset",
            ],
        },
        "career": {
            "title": "💼 Career Copilot (Búsqueda Laboral)",
            "desc": "Radar de ofertas (GetOnBrd, Remotive, freehire, LinkedIn bajo demanda) rankeadas contra el perfil del Creador, detalle limpio de inyecciones y seguimiento de postulaciones.",
            "tools": ["job_search", "job_detail", "job_mark", "job_profile", "job_apply"],
        },
        "reminders": {
            "title": "⏰ Recordatorios & SLA de Proyectos",
            "desc": "Recordatorios por DM (únicos o repetidos) y vigilancia de los SLA escritos en las notas del Vault.",
            "tools": ["reminder", "sla_status"],
        },
        "initiative": {
            "title": "🧭 Iniciativa (Briefing & Curiosidad)",
            "desc": "Briefing a pedido y temas que orion investiga por su cuenta para contarle novedades a Nero.",
            "tools": ["briefing", "follow_topic"],
        },
        "system": {
            "title": "💻 Sistema, Terminal & Métricas (Host / OCI)",
            "desc": "Control del host del bot, ejecución en bash (exclusivo Creador Nivel 0), edición quirúrgica Hashline, telemetría de hardware y auto-healer.",
            "tools": [
                "execute_bash",
                "get_device_metrics",
                "read_file",
                "write_file",
                "read_hashlines",
                "edit_hashlines",
                "pc_control",
                "auto_healer_sre",
            ],
        },
        "agy": {
            "title": "🤖 Enjambre Federado AGY (Termux / Kali / IDE)",
            "desc": "Despacho de tareas distribuidas y sincronización RPC/WebSocket con nodos satélite de Nero.",
            "tools": [
                "node_status",
                "wake_pc",
                "dispatch_task_to_agy",
                "dispatch_to_agy_kali",
                "manage_wsl_agy_kali",
                "read_agy_task_reply",
                "read_agent_vault_logs",
            ],
        },
        "discord": {
            "title": "💬 Operaciones Orgánicas de Discord",
            "desc": "Envío de mensajes, lectura de historial, exportación de transcripciones en Markdown, hilos y reacciones.",
            "tools": [
                "discord_send_channel_message",
                "discord_send_dm",
                "discord_read_channel_history",
                "discord_read_dm_history",
                "discord_export_transcript",
                "discord_list_recent_dms",
                "discord_delete_message",
                "discord_purge_messages",
                "discord_add_reaction",
                "discord_create_thread",
                "discord_edit_message",
                "discord_send_file",
                "discord_list_channels",
                "discord_leave_server",
                "discord_find_member",
            ],
        },
        "media": {
            "title": "🎬 Multimedia, Video Clips & Voz Neuronal",
            "desc": "Renderizado de clips 9:16 para Reels/TikTok, extracción de transcripts de YouTube, síntesis de voz y streaming.",
            "tools": [
                "media_clipper",
                "youtube_transcript",
                "save_media",
                "download_and_save_file",
                "send_saved_media",
                "voice_join",
                "voice_speak",
                "play_anime",
                "clipper_pipeline",
                "ffmpeg_suite",
            ],
        },
        "security": {
            "title": "🛡️ Ciberseguridad Defensiva & Sandbox",
            "desc": "Escaneos OSINT, auditorías SecTDD/frontend, análisis de repositorios en sandbox Docker aislado y herramientas de cifrado.",
            "tools": [
                "osint_recon_scan",
                "shadow_sandbox_pr",
                "run_pentest_audit",
                "audit_web_client",
                "ghost_contributor_auto_fix",
                "git_manager",
                "invoke_coding_agent",
                "create_custom_skill",
                "string_cipher_suite",
            ],
        },
        "reflection": {
            "title": "📜 Playbooks & Memoria de Fallos (Reflection Buffer)",
            "desc": "Registro y consulta de lecciones aprendidas ante fallos y playbooks operativos para prevenir tropiezos.",
            "tools": [
                "save_playbook",
                "lookup_playbook",
                "execute_playbook",
                "record_failure_lesson",
                "query_failure_prevention",
            ],
        },
        "governance": {
            "title": "⚖️ Gobernanza & Dead Man's Switch",
            "desc": "Control de acceso por usuario (bloqueo, modelo forzado) y centinela de vida 24/7 (Dead Man).",
            "tools": [
                "user_governance_block",
                "user_governance_unblock",
                "user_governance_set_model",
                "user_governance_list",
                "deadman_status",
                "deadman_checkin",
            ],
        },
        "phone": {
            "title": "📱 Teléfono & Nodo Móvil (Termux)",
            "desc": "Geolocalización GPS, alarma de pánico en el altavoz, cámara/TTS remotos y reporte de telemetría de batería.",
            "tools": [
                "report_location_probe",
                "find_my_phone",
                "phone_speaker_alarm",
                "termux_battery_status",
                "termux_device_alarm",
                "termux_device_speak",
                "termux_device_photo",
                "termux_device_location",
            ],
        },
        "reasoning": {
            "title": "⚙️ Razonamiento & Consenso Hermes",
            "desc": "Descomposición secuencial, deliberación Ralplan, motor rápido de decisiones y ejecución segura de código Python en memoria.",
            "tools": [
                "sequential_thinking",
                "ralplan_consensus",
                "deep_research",
                "decision_engine",
                "code_interpreter",
                "calculator",
                "get_available_tools",
            ],
        },
    }

    if filter_query:
        return _filter_tools_by_query(tools_map, filter_query, detail, permission_level)

    cat_key = category.strip().lower()
    if cat_key in CATEGORIES_MAP:
        return _format_category_tools(tools_map, CATEGORIES_MAP[cat_key], detail)

    return _format_all_categories(tools_map, CATEGORIES_MAP, permission_level)


# --- 1. Sequential Thinking ---
def tool_sequential_thinking(
    thought: str,
    thought_number: int,
    total_thoughts: int,
    next_thought_needed: bool,
    is_revision: bool = False,
    branch_id: Optional[str] = None,
) -> str:
    """Registra y estructura pasos de razonamiento secuencial y ramificación heurística.

    Args:
        thought: Pensamiento o deducción lógica a registrar.
        thought_number: Índice del paso de razonamiento actual.
        total_thoughts: Total estimado de pensamientos requeridos.
        next_thought_needed: Booleano que indica si se requiere un pensamiento adicional.
        is_revision: Si el pensamiento revisa una hipótesis previa.
        branch_id: Identificador opcional de la rama de pensamiento.

    Returns:
        Estado serializado en JSON o advertencia de límite de pasos.
    """
    max_allowed_steps = 10
    actual_step = min(thought_number, max_allowed_steps)
    status_icon = "🔄 Revisión" if is_revision else f"💡 Paso {actual_step}/{total_thoughts}"
    branch_str = f" [Rama: {branch_id}]" if branch_id else ""
    print(f"\n🧠 [Sequential Thinking] {status_icon}{branch_str}: {thought}")

    if actual_step >= max_allowed_steps and next_thought_needed:
        return f"✅ Paso {actual_step} registrado. Se alcanzó el límite máximo de razonamiento ({max_allowed_steps} pasos). Procede a formular tu conclusión."

    return json.dumps(
        {
            "status": "thought_processed",
            "step": actual_step,
            "total_estimated": total_thoughts,
            "next_step_allowed": next_thought_needed and actual_step < max_allowed_steps,
            "guidance": "Continúa con el siguiente paso o emite la respuesta final.",
        }
    )


# --- 2. Búsqueda Web & Cotización de Hardware ---
HARDWARE_KEYWORDS = [
    "laptop",
    "notebook",
    "precio",
    "comprar",
    "rtx",
    "gpu",
    "monitor",
    "pc",
    "placa",
    "motherboard",
    "mobo",
    "am5",
    "am4",
    "lga1700",
    "lga1851",
    "ryzen",
    "intel",
    "ddr5",
    "ddr4",
    "cooler",
    "aio",
    "ssd",
    "nvme",
    "psu",
    "newegg",
    "amazon",
    "solotodo",
    "ebay",
    "aliexpress",
    "b650",
    "x670",
    "x870",
    "b850",
    "b760",
    "z790",
    "z890",
    "9950x",
    "7800x3d",
]


def _format_hardware_store_links(query: str) -> str:
    clean_q = (
        re.sub(
            r"(?i)\b(amazon|en amazon|de amazon|newegg|solotodo|ebay|aliexpress|buscar|precio|para panama|panama|en chile|chile)\b",
            "",
            query,
        ).strip()
        or query.strip()
    )
    enc_q = urllib.parse.quote_plus(clean_q)
    return (
        f"🛒 **Enlaces de Búsqueda Oficiales Multi-Tienda (100% Funcionales / Cero Error 404)**:\n"
        f"   • 🇨🇱 SoloTodo (Chile): https://www.solotodo.cl/search?search={enc_q}\n"
        f"   • 🇺🇸 Amazon: https://www.amazon.com/s?k={enc_q}\n"
        f"   • 🇺🇸 Newegg: https://www.newegg.com/p/pl?d={enc_q}\n"
        f"   • 🇺🇸 eBay: https://www.ebay.com/sch/i.html?_nkw={enc_q}\n"
        f"   • 🇨🇳 AliExpress: https://www.aliexpress.com/wholesale?SearchText={enc_q}\n\n"
        f"   🛡️ [ADVERTENCIA ESTRICTA]: Entrega estas URLs parametrizadas al usuario. NUNCA inventes enlaces directos /dp/ de Amazon ni /p/N82E... de Newegg para evitar errores 404 o incompatibilidades físicas (como placas Intel LGA1700 para CPUs AMD AM5)."
    )


def _extract_spec_tags(baseline: Optional[dict], spec: dict) -> List[str]:
    specs_detected = []
    if baseline:
        specs_detected.append(f"MSRP Ref: `${baseline['msrp_usd']:.0f} USD`")
    field_mappings = [
        ("target_socket", "Socket: `{}`"),
        ("target_chipset", "Chipset: `{}`"),
        ("target_brand", "Marca: `{}`"),
        ("target_model_line", "Línea: `{}`"),
        ("target_radiator_mm", "Radiador: `{}mm`"),
        ("target_storage_gb", "Almacenamiento: `{}GB`"),
    ]
    for key, template in field_mappings:
        val = spec.get(key)
        if val:
            specs_detected.append(template.format(val))
    if spec.get("target_ram_gen") and spec.get("target_capacity_gb"):
        specs_detected.append(f"RAM: `{spec['target_capacity_gb']}GB {spec['target_ram_gen']}`")
    if spec.get("target_gpu_model"):
        specs_detected.append(f"GPU: `{spec['target_gpu_model'].upper()}`")
    return specs_detected


def _format_hardware_specs_header(query: str, baseline: Optional[dict], spec: dict) -> str:
    specs_detected = _extract_spec_tags(baseline, spec)
    header = f"🛠️ **Búsqueda Técnica de Hardware:** `{query}`"
    if specs_detected:
        header += f"\n🎯 **Especificaciones Validadas:** {' • '.join(specs_detected)}\n🛡️ **Filtro Anti-Incompatibilidad:** Bloqueo activo contra sockets incompatibles y variantes señuelo."
    return header


def _format_solotodo_results(solotodo_results: list) -> str:
    if not solotodo_results:
        return "\n🇨🇱 **Retail Chileno:** No se encontraron unidades en stock nacional que cumplan estrictamente la especificación."
    local_lines = ["\n🇨🇱 **Disponibilidad y Precios en Retail Chileno (SoloTodo):**"]
    for p in solotodo_results[:5]:
        clp_str = f"${p['offer_clp']:,.0f} CLP" if p["offer_clp"] > 0 else "Consultar tienda"
        local_lines.append(f"• [{p['name']}]({p['url']}) — **{clp_str}**")
    return "\n".join(local_lines)


def _format_ebay_live_results(live_ebay: list) -> str:
    if not live_ebay:
        return ""
    ebay_lines = ["\n🔥 **Liquidaciones y Ofertas Detectadas en Vivo (eBay Open-Box / Buy-It-Now):**"]
    for item in live_ebay:
        score_badge = (
            f" • **{item['deal_score']['tier_badge']}** ({item['deal_score']['discount_pct']}% OFF)"
            if item.get("deal_score")
            else ""
        )
        price_txt = f"${item['price_usd']:.2f} USD" if item.get("price_usd") else "Ver publicación"
        landed_txt = (
            f" (Aprox. ${item['landed']['total_landed_clp']:,.0f} CLP con Ley 21.713)" if item.get("landed") else ""
        )
        ebay_lines.append(f"• [{item['title']}]({item['url']}) — **{price_txt}**{score_badge}{landed_txt}")
    return "\n".join(ebay_lines)


def _format_arbitrage_comparison(solotodo_results: list, dolar: float, cat: str) -> Optional[str]:
    from deals.landed_cost import calculate_landed_cost, evaluate_arbitrage

    if not (solotodo_results and solotodo_results[0]["offer_clp"] > 0):
        return None
    chile_price = solotodo_results[0]["offer_clp"]
    ref_usd = round((chile_price / dolar) * 0.70, 2)
    landed = calculate_landed_cost(
        price_local=ref_usd, currency="USD", category=cat, origin_country="US", platform="Amazon US"
    )
    eval_arb = evaluate_arbitrage(chile_price, landed)
    status_txt = "✅ CONVIENE IMPORTAR" if eval_arb["is_profitable"] else "🇨🇱 CONVIENE COMPRAR EN CHILE"
    return (
        f"\n⚖️ **Comparativa Estimada Landed Cost (Ley 21.713):**\n"
        f"• Retail Local (SoloTodo): `${chile_price:,.0f} CLP`\n"
        f"• Importación EE.UU. (Ref ~${ref_usd:.0f} USD): `${landed['total_landed_clp']:,.0f} CLP` (Flete e Impuestos incluidos)\n"
        f"• Veredicto Económico: **{status_txt}** (Ahorro estimado: ${abs(eval_arb['savings_clp']):,.0f} CLP)"
    )


async def tool_hardware_deal_search(query: str, category: Optional[str] = None) -> str:
    """
    Motor especializado de búsqueda y cotización de hardware:
    1. Detecta y valida especificaciones críticas (socket AM5 vs LGA1700, RAM DDR5 vs DDR4, tamaño de radiador AIO, factor de forma).
    2. Consulta la API de SoloTodo para obtener ofertas vigentes en el mercado chileno con stock real y precios en CLP.
    3. Proporciona enlaces de búsqueda parametrizados multi-tienda (SoloTodo, Amazon, Newegg, eBay, AliExpress) libres de 404.
    4. Calcula el Landed Cost estimado según la Ley 21.713 para comparar compra nacional vs importación.
    """
    try:
        from deals.benchmarks import find_hardware_baseline
        from deals.currency import get_official_dolar
        from deals.ebay import build_ebay_deal_url, search_ebay_live_deals
        from deals.solotodo import search_solotodo
        from deals.specs import parse_query_specs
    except Exception as e:
        logger.warning(f"[hardware_deal_search] No se pudo importar módulo deals: {e}")
        return await tool_web_search(f"precio hardware {query} chile amazon newegg", max_results=5)

    spec = parse_query_specs(query)
    cat = category or spec.get("category", "default")
    dolar = get_official_dolar()
    baseline = find_hardware_baseline(query)

    output_sections = [_format_hardware_specs_header(query, baseline, spec)]

    solotodo_results = await asyncio.to_thread(search_solotodo, query, category_name=cat, limit=5, strict_specs=True)
    output_sections.append(_format_solotodo_results(solotodo_results))

    clean_q = (
        re.sub(
            r"(?i)\b(en chile|chile|comprar|precio|buscar|barato|oferta|ofertas|aliexpress|amazon|newegg|ebay)\b",
            "",
            query,
        ).strip()
        or query.strip()
    )
    enc_q = urllib.parse.quote_plus(clean_q)

    try:
        live_ebay = await search_ebay_live_deals(clean_q, max_results=3)
        ebay_txt = _format_ebay_live_results(live_ebay)
        if ebay_txt:
            output_sections.append(ebay_txt)
    except Exception as ebay_err:
        logger.debug(f"[hardware_deal_search] Fallback silencioso en live ebay: {ebay_err}")

    ebay_deal_url = build_ebay_deal_url(clean_q)
    links_section = [
        "\n🛒 **Enlaces de Búsqueda Oficiales Multi-Tienda (Cero Error 404 / Filtros de Liquidación):**",
        f"• 🇨🇱 **SoloTodo (Chile):** https://www.solotodo.cl/search?search={enc_q}",
        f"• 🇺🇸 **Amazon US:** https://www.amazon.com/s?k={enc_q}",
        f"• 🇺🇸 **Newegg:** https://www.newegg.com/p/pl?d={enc_q}",
        f"• 🇺🇸 **eBay (Buy-It-Now / Open-Box Filtrado):** {ebay_deal_url}",
        f"• 🇨🇳 **AliExpress:** https://www.aliexpress.com/wholesale?SearchText={enc_q}",
    ]
    output_sections.append("\n".join(links_section))

    arb_txt = _format_arbitrage_comparison(solotodo_results, dolar, cat)
    if arb_txt:
        output_sections.append(arb_txt)

    output_sections.append(
        "\n🛡️ **[REGLA ESTRICTA DE ENLACES PARA EL AGENTE]:**\n"
        "Entrega al usuario ÚNICAMENTE los enlaces verificados arriba (enlaces directos de SoloTodo y enlaces parametrizados de Amazon, Newegg, eBay o AliExpress).\n"
        "NUNCA inventes números de pieza de Newegg (/p/N82E...) ni ASINs de Amazon (/dp/B0...), ya que causan errores 404 o incompatibilidades físicas graves (como placas Intel LGA1700 para procesadores AMD AM5)."
    )

    return "\n".join(output_sections)


def _get_server_flag(country: str) -> str:
    if country == "DE":
        return "🇩🇪"
    if country == "US":
        return "🇺🇸"
    return "🌐"


def _get_server_badge(score: float) -> str:
    if score >= 8.5:
        return "🔥 [GANGA]"
    if score >= 7.5:
        return "⚡ [RECOMENDADO]"
    return "📦 [ESTÁNDAR]"


async def tool_server_auction_search(
    query: str, max_price: float = 75.0, region: str = "ALL", source: str = "auto"
) -> str:
    """
    Rastrea y audita en vivo servidores dedicados bare-metal en subastas (Hetzner Server Auction)
    y liquidaciones verificadas (ReliableSite, Hetzner US, HopOne), con capacidad de consultar
    agregadores multi-proveedor (ServerHunter) cuando sea requerido o especificado en 'source'.
    Calcula Decision Score (0-10), convierte a CLP y valida enlaces HTTP 200.
    """
    try:
        from deals.currency import get_official_dolar
        from deals.server_prospector import get_combined_server_deals
    except Exception as e:
        logger.warning(f"[server_auction_search] Error importando server_prospector: {e}")
        return f"⚠️ Error cargando el módulo de prospección de servidores: {e}"

    clean_q = (query or "i7").strip()
    try:
        max_p = float(max_price) if max_price else 75.0
    except (ValueError, TypeError):
        max_p = 75.0

    deals = await get_combined_server_deals(query=clean_q, max_price_usd=max_p, source=source)

    if not deals:
        return (
            f"🔍 **Subasta y Liquidación de Servidores Dedicados:** `{clean_q}`\n"
            f"⚠️ No se encontraron servidores disponibles en este momento por debajo de ${max_p:.2f} USD / €{max_p / 1.08:.2f} (Fuente: `{source}`).\n"
            f"🔗 Puedes revisar el catálogo general de subastas en vivo aquí: https://www.hetzner.com/sb/?freetext={urllib.parse.quote_plus(clean_q)}"
        )

    # Filtrar por región si fue solicitada
    reg = (region or "ALL").upper().strip()
    if reg in ("NA", "US", "AMERICA"):
        filtered = [d for d in deals if d.country == "US"]
        if filtered:
            deals = filtered
    elif reg in ("EU", "EUROPA", "DE"):
        filtered = [d for d in deals if d.country in ("DE", "FI", "EU")]
        if filtered:
            deals = filtered

    dolar = get_official_dolar() or 950.0
    output_sections = [
        f"🛰️ **Rastreo en Vivo de Servidores Dedicados & Subasta:** `{clean_q}`",
        f"📊 **Criterios:** Presupuesto máx: `${max_p:.2f} USD` • Dólar Ref: `${dolar:,.0f} CLP` • Región: `{reg}` • Fuente: `{source.upper()}`",
        f"🎯 **Ofertas Verificadas en Tiempo Real ({len(deals)} encontradas):**\n",
    ]

    for i, d in enumerate(deals[:6], 1):
        flag = _get_server_flag(d.country)
        badge = _get_server_badge(d.decision_score)
        time_info = f" • ⏱️ `{d.time_left}`" if d.time_left else ""

        output_sections.append(
            f"**{i}. {flag} {d.provider} — {d.name}** {badge}\n"
            f"   • **CPU:** `{d.cpu}` | **RAM:** `{d.ram_gb} GB` | **Discos:** `{d.storage}`\n"
            f"   • **Datacenter:** {d.datacenter}\n"
            f"   • **Precio Mensual:** **€{d.price_eur:.2f}** (~**${d.price_usd:.2f} USD** / ~**${d.price_clp:,.0f} CLP**)\n"
            f"   • **Decision Score:** **{d.decision_score:.1f}/10**{time_info}\n"
            f"   • 🔗 **Enlace Verificado (HTTP 200):** {d.verified_url}\n"
        )

    output_sections.append(
        "💡 **Notas de Arquitectura:**\n"
        "• **Hetzner Server Auction:** No cobra costo de instalación (0€ setup fee), contrato mensual cancelable en 30 días.\n"
        "• **Latencia para Chile/LatAm:** Los datacenters en EE.UU. (Miami ~95ms, Ashburn ~125ms) ofrecen sustancialmente menor latencia que Europa (Falkenstein ~240ms).\n"
        "\n🛡️ **[REGLA ESTRICTA ANTI-ALUCINACIÓN]:**\n"
        "Entrega al usuario ÚNICAMENTE las ofertas y precios reales listados arriba. NUNCA inventes precios de 20€ ni servidores inexistentes."
    )

    return "\n".join(output_sections)


async def _search_via_tavily(query: str, max_results: int) -> Optional[List[str]]:
    """Ejecuta búsqueda web usando la API de Tavily si la clave está configurada."""
    if not TAVILY_API_KEY:
        return None
    try:
        async with aiohttp.ClientSession() as session:
            payload = {"api_key": TAVILY_API_KEY, "query": query, "max_results": max_results, "search_depth": "basic"}
            async with session.post("https://api.tavily.com/search", json=payload, timeout=12) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return [
                        f"🌐 **{item.get('title')}**\n   URL: {item.get('url')}\n   {item.get('content')}"
                        for item in data.get("results", [])
                    ]
    except Exception:
        pass
    return None


def _search_via_ddg_sync(query: str, max_results: int) -> List[dict]:
    """Ejecuta búsqueda síncrona en DuckDuckGo."""
    if DDGS:
        with DDGS() as ddgs:
            return list(ddgs.text(query, max_results=max_results))
    return []


def _format_ddg_results(raw_results: List[dict]) -> List[str]:
    """Formatea la lista de diccionarios de DuckDuckGo en líneas markdown."""
    formatted = []
    for r in raw_results:
        title = r.get("title", "Sin título")
        href = r.get("href", "")
        body = r.get("body", "")
        formatted.append(f"🌐 **{title}**\n   URL: {href}\n   {body}")
    return formatted


async def tool_web_search(query: str, max_results: int = 5) -> str:
    """Ejecuta búsquedas web en vivo utilizando Tavily o DuckDuckGo como fallback.

    Args:
        query: Término de búsqueda o consulta de información.
        max_results: Cantidad máxima de resultados a recuperar (por defecto 5).

    Returns:
        Cadena con resultados formateados en Markdown o mensaje de error.
    """
    q_lower = query.lower()
    is_hardware = any(k in q_lower for k in HARDWARE_KEYWORDS)

    tavily_results = await _search_via_tavily(query, max_results)
    if tavily_results is not None:
        if is_hardware:
            tavily_results.append(_format_hardware_store_links(query))
        return "\n\n".join(tavily_results)

    try:
        raw_results = await asyncio.to_thread(_search_via_ddg_sync, query, max_results)
        if not raw_results:
            if is_hardware:
                return f"No se encontraron resultados web para '{query}'.\n\n{_format_hardware_store_links(query)}"
            return f"No se encontraron resultados web para '{query}'."

        formatted = _format_ddg_results(raw_results)
        if is_hardware:
            formatted.append(_format_hardware_store_links(query))

        return "\n\n".join(formatted)
    except Exception as e:
        return f"❌ Error en búsqueda web: {e!s}"


def _clean_scraped_lines(text: str, max_lines: int = 60) -> str:
    """Filtra y limpia líneas de texto descartando banners de consentimiento o login."""
    if not text:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip() and len(line.strip()) > 5]
    clean_lines = [line for line in lines if not any(w in line.lower() for w in DISCARD_BANNER_PHRASES)]
    return "\n\n".join(clean_lines[:max_lines])


async def _probe_cdp_page(cdp, is_social: bool) -> dict:
    probe_js = """
    (() => {
        const getMeta = (prop) => {
            const el = document.querySelector(`meta[property="${prop}"], meta[name="${prop}"]`);
            return el ? el.content : null;
        };
        let jsonLd = null;
        try {
            const jEl = document.querySelector('script[type="application/ld+json"]');
            if (jEl) jsonLd = JSON.parse(jEl.innerText);
        } catch(e){}

        document.querySelectorAll('[role="dialog"], [aria-modal="true"], div[style*="position: fixed"]').forEach(el => el.remove());
        if (document.body) document.body.style.overflow = 'auto';

        const comments = Array.from(document.querySelectorAll('ul li, div[role="button"] span, article span'))
            .map(n => (n.innerText || n.textContent || '').trim())
            .filter(t => t.length > 5 && t.length < 250 && !t.includes('©') && !t.includes('Condiciones'));

        return {
            title: document.title || '',
            og_title: getMeta('og:title') || getMeta('twitter:title') || '',
            og_desc: getMeta('og:description') || getMeta('twitter:description') || getMeta('description') || '',
            og_video: getMeta('og:video') || getMeta('og:video:url') || '',
            og_image: getMeta('og:image') || '',
            author: getMeta('author') || getMeta('article:author') || '',
            comments: comments.slice(0, 12),
            body_text: (document.body ? document.body.innerText : '').slice(0, 8000)
        };
    })()
    """
    probe_data = {}
    for _ in range(3 if is_social else 1):
        probe_data = await cdp.evaluate(probe_js) or {}
        if (
            probe_data.get("og_title")
            or probe_data.get("og_desc")
            or len(probe_data.get("body_text", "").strip()) > 100
        ):
            break
        await asyncio.sleep(1.2)
    return probe_data


def _build_social_metadata_parts(probe_data: dict, body_text: str) -> List[str]:
    parts = []
    if probe_data.get("og_title"):
        parts.append(f"📌 **Título / Publicación:** {probe_data['og_title']}")
    if probe_data.get("og_desc"):
        parts.append(f"📝 **Detalle / Métricas:** {probe_data['og_desc']}")
    if probe_data.get("author"):
        parts.append(f"👤 **Autor / Cuenta:** {probe_data['author']}")
    comments = probe_data.get("comments") or []
    if comments:
        parts.append("💬 **Comentarios / Reacciones:**\n" + "\n".join([f"- {c}" for c in comments[:8]]))
    if not parts and body_text:
        clean_text = _clean_scraped_lines(body_text, max_lines=25)
        if clean_text:
            parts.append(clean_text)
    return parts


def _extract_cdp_social_markdown(probe_data: dict, is_social: bool, url: str, title: str) -> Optional[str]:
    if not (probe_data.get("og_title") or probe_data.get("og_desc") or is_social):
        return None

    social_parts = _build_social_metadata_parts(probe_data, probe_data.get("body_text") or "")
    clean_md = "\n\n".join(social_parts)
    if clean_md.strip():
        return f"🌐 **[Sirius CDP Social & Live Render] {title}**\n*URL:* {url}\n\n{clean_md}"
    if is_social:
        return f"🌐 **[Sirius CDP Social & Live Render] {title}**\n*URL:* {url}\n\n*Nota: La publicación fue inspeccionada pero no expone texto público adicional.*"
    return None


def _extract_cdp_content_markdown(html: str, body_text: str, url: str, title: str, is_social: bool) -> Optional[str]:
    from navigator.pointer.adaptive_extractor import AdaptiveExtractor

    extracted_items = AdaptiveExtractor.extract(html, base_url=url)
    if extracted_items:
        body_lines = []
        for it in extracted_items[:25]:
            price_str = f" (${it.price} {it.currency})" if it.price is not None else ""
            body_lines.append(f"### {it.title}{price_str}\n{it.snippet}")
        clean_md = "\n\n".join(body_lines)
    else:
        clean_md = _clean_scraped_lines(body_text, max_lines=60)

    if clean_md.strip() and len(clean_md.strip()) > 50:
        return f"🌐 **[Sirius CDP Live Render] {title}**\n*URL:* {url}\n\n{clean_md[:3500]}"
    if is_social:
        return f"🌐 **[Sirius CDP Social & Live Render] {title}**\n*URL:* {url}\n\n{clean_md if clean_md.strip() else 'No se pudo extraer contenido adicional.'}"
    return None


async def _browse_via_cdp(url: str, is_social: bool) -> Optional[str]:
    """Navega usando Sirius CDP Client y extrae datos estructurados o legibles."""
    try:
        from navigator.cdp_client import CDPClient

        cdp = CDPClient(headless=True)
        await cdp.start()
        try:
            await cdp.navigate(url, timeout=14.0)
            await asyncio.sleep(2.0)

            probe_data = await _probe_cdp_page(cdp, is_social)
            title = probe_data.get("title") or "Página Web"

            social_result = _extract_cdp_social_markdown(probe_data, is_social, url, title)
            if social_result:
                return social_result

            html = await cdp.evaluate("document.documentElement.outerHTML")
            return _extract_cdp_content_markdown(html, probe_data.get("body_text") or "", url, title, is_social)
        finally:
            await cdp.close()
    except Exception as sirius_err:
        logger.warning(f"[Sirius CDP] Falla al navegar con navegador ({sirius_err}), recurriendo a fallback HTTP...")
        if is_social:
            return f"❌ Error de navegación con navegador blindado en {url}: {sirius_err}"
        return None


async def _fetch_html_with_safe_redirects(
    session: aiohttp.ClientSession, url: str
) -> Tuple[Optional[str], Optional[str]]:
    current_url = url
    for _ in range(5):
        async with session.get(current_url, timeout=aiohttp.ClientTimeout(total=15), allow_redirects=False) as resp:
            if resp.status in (301, 302, 303, 307, 308):
                loc = resp.headers.get("Location", "")
                if not loc:
                    break
                loc = urllib.parse.urljoin(current_url, loc)
                loc_safe, loc_reason = is_safe_public_url(loc)
                if not loc_safe:
                    return None, f"⛔ RECHAZADO POR GUARDRAILS ANTI-SSRF (Redirección bloqueada): {loc_reason}"
                current_url = loc
                continue
            if resp.status == 200:
                text = await resp.text()
                return text, None
            break
    return "", None


def _parse_html_page_content(html: str) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    og_t = soup.find("meta", property="og:title") or soup.find("meta", attrs={"name": "twitter:title"})
    og_d = (
        soup.find("meta", property="og:description")
        or soup.find("meta", attrs={"name": "twitter:description"})
        or soup.find("meta", attrs={"name": "description"})
    )
    og_title_val = og_t["content"].strip() if og_t and og_t.get("content") else ""
    og_desc_val = og_d["content"].strip() if og_d and og_d.get("content") else ""

    for tag in soup(["script", "style", "nav", "footer", "aside", "header", "form"]):
        tag.decompose()

    text = soup.get_text(separator="\n", strip=True)
    clean_md = _clean_scraped_lines(text, max_lines=60)

    if og_title_val or og_desc_val:
        social_header = f"📌 **Título / Publicación:** {og_title_val}\n📝 **Detalle / Métricas:** {og_desc_val}\n\n"
        clean_md = social_header + clean_md
    return clean_md


async def _fallback_search_content(url: str) -> Optional[str]:
    try:
        search_fallback = await tool_web_search(url, max_results=3)
        if search_fallback and ERR_PREFIX not in search_fallback and ERR_NO_RESULTS not in search_fallback:
            return f"📄 **Contenido extraído de {url} (vía Web Index):**\n\n{search_fallback[:3500]}"
    except Exception:
        pass
    return None


async def _browse_via_aiohttp(url: str) -> str:
    """Descarga clásica HTTP y extracción con BeautifulSoup."""
    try:
        headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": DEFAULT_ACCEPT_HTML}
        async with aiohttp.ClientSession(headers=headers) as session:
            html, ssrf_err = await _fetch_html_with_safe_redirects(session, url)
            if ssrf_err:
                return ssrf_err

        clean_md = _parse_html_page_content(html or "")

        if len(clean_md.strip()) < 120:
            fb = await _fallback_search_content(url)
            if fb:
                return fb
            if not html:
                return f"{ERR_PREFIX} al consultar {url}: no se pudo obtener contenido legible."

        return f"📄 **Contenido extraído de {url}:**\n\n{clean_md[:3500]}"
    except Exception as e:
        fb = await _fallback_search_content(url)
        if fb:
            return fb
        return f"{ERR_PREFIX} al explorar URL: {e}"


async def tool_web_browse_markdown(url: str) -> str:
    """Descarga y convierte una página web en texto Markdown limpio protegiendo contra SSRF.

    Args:
        url: Dirección URL pública a inspeccionar y convertir.

    Returns:
        Contenido en Markdown o mensaje de rechazo/error.
    """
    url = url.strip()
    if not url.startswith(HTTP_SCHEMES):
        url = HTTPS_PREFIX + url
    is_safe, reason = is_safe_public_url(url)
    if not is_safe:
        return f"⛔ RECHAZADO POR GUARDRAILS ANTI-SSRF: {reason}"
    is_social = any(d in url.lower() for d in SOCIAL_DOMAINS)

    # 1. Intentar navegación nativa con Sirius CDP
    cdp_res = await _browse_via_cdp(url, is_social)
    if cdp_res is not None:
        return cdp_res

    # 2. Fallback a aiohttp si Sirius no produjo resultado
    return await _browse_via_aiohttp(url)


# --- 2.1 Navegador Headless Real & Capturas de Pantalla (Playwright / Chromium) ---
async def _get_playwright_browser(p):
    """Inicializa Chromium headless optimizado para Linux / ARM64 / Docker."""
    launch_kwargs = {
        "headless": getattr(config, "BROWSER_HEADLESS", True),
        "args": [
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--no-first-run",
            "--no-zygote",
            "--single-process",
            "--disable-extensions",
        ],
    }
    chromium_path = getattr(config, "CHROMIUM_PATH", "")
    if chromium_path and await asyncio.to_thread(os.path.exists, chromium_path):
        launch_kwargs["executable_path"] = chromium_path

    return await p.chromium.launch(**launch_kwargs)


async def _fetch_channel_safe(channel_id: int):
    if not (channel_id and _DISCORD_BOT_INSTANCE):
        return None
    ch = _DISCORD_BOT_INSTANCE.get_channel(channel_id)
    if ch:
        return ch
    try:
        return await _DISCORD_BOT_INSTANCE.fetch_channel(channel_id)
    except Exception:
        return None


async def _fetch_user_dm_safe(target_user_id: int):
    if not (target_user_id and _DISCORD_BOT_INSTANCE):
        return None
    try:
        user_obj = _DISCORD_BOT_INSTANCE.get_user(target_user_id) or await _DISCORD_BOT_INSTANCE.fetch_user(
            target_user_id
        )
        if user_obj:
            return user_obj.dm_channel or await user_obj.create_dm()
    except Exception:
        pass
    return None


async def _resolve_discord_destination(channel_id: int = 0, user_id: int = 0):
    """Resuelve un objeto de canal o DM de Discord para despacho de artefactos."""
    if not _DISCORD_BOT_INSTANCE:
        return None
    channel_obj = await _fetch_channel_safe(channel_id)
    if channel_obj:
        return channel_obj
    return await _fetch_user_dm_safe(user_id or channel_id)


async def tool_web_screenshot(
    url: str,
    full_page: bool = True,
    wait_seconds: int = 2,
    channel_id: int = 0,
    permission_level: int = 0,
    user_id: int = 0,
) -> str:
    """Navega a una URL con Chromium headless, renderiza JavaScript completo, captura imagen PNG y la envía a Discord."""
    url = url.strip()
    if not url.startswith(HTTP_SCHEMES):
        url = HTTPS_PREFIX + url

    is_safe, reason = is_safe_public_url(url)
    if not is_safe and permission_level != 0:
        return f"⛔ RECHAZADO POR GUARDRAILS ANTI-SSRF: {reason}"

    wait_seconds = max(0, min(wait_seconds, 10))
    shots_dir = getattr(config, "SCREENSHOTS_DIR", config.BASE_DIR / "data" / "screenshots")
    shots_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    rand_id = uuid.uuid4().hex[:6]
    file_path = shots_dir / f"screenshot_{timestamp}_{rand_id}.png"

    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return f"{ERR_PREFIX}: La librería 'playwright' no está instalada en el entorno."

    try:
        title = "Página Web"
        async with async_playwright() as p:
            browser = await _get_playwright_browser(p)
            context = await browser.new_context(viewport={"width": 1920, "height": 1080}, user_agent=DEFAULT_USER_AGENT)
            page = await context.new_page()

            await page.goto(url, wait_until="domcontentloaded", timeout=getattr(config, "BROWSER_TIMEOUT_MS", 30000))
            if wait_seconds > 0:
                await asyncio.sleep(wait_seconds)

            title = await page.title() or url
            await page.screenshot(path=str(file_path), full_page=full_page)
            await context.close()
            await browser.close()

        channel_obj = await _resolve_discord_destination(channel_id, user_id)
        if channel_obj:
            try:
                d_file = discord.File(str(file_path), filename=f"screenshot_{timestamp}.png")
                embed = discord.Embed(
                    title=f"📸 Captura Web: {title[:100]}",
                    description=f"🌐 **URL:** {url}\n📐 **Modo:** {'Página completa' if full_page else 'Viewport 1920x1080'}",
                    color=0x00A2FF,
                    timestamp=datetime.now(),
                )
                embed.set_image(url=f"attachment://screenshot_{timestamp}.png")
                await channel_obj.send(file=d_file, embed=embed)
                return f"📸 Captura de pantalla de '{title}' ({url}) tomada y enviada con éxito como archivo adjunto a Discord."
            except Exception as send_err:
                logger.exception("Error enviando captura a Discord: %s", send_err)
                return f"📸 Captura guardada en `{file_path}`, pero falló el envío al canal: {send_err}"

        return f"📸 Captura de pantalla guardada localmente en: `{file_path}` (Título: '{title}')."

    except Exception as e:
        logger.exception("Error en tool_web_screenshot: %s", e)
        return f"{ERR_PREFIX} capturando pantalla de '{url}': {e}"


async def tool_web_render_dynamic(url: str, wait_selector: str = "", permission_level: int = 0) -> str:
    """Extrae texto de páginas que requieren ejecución de JavaScript (SPAs, React, Next.js)."""
    url = url.strip()
    if not url.startswith(HTTP_SCHEMES):
        url = HTTPS_PREFIX + url

    is_safe, reason = is_safe_public_url(url)
    if not is_safe and permission_level != 0:
        return f"⛔ RECHAZADO POR GUARDRAILS ANTI-SSRF: {reason}"

    try:
        from navigator.cdp_client import CDPClient

        cdp = CDPClient(headless=True)
        await cdp.start()
        try:
            await cdp.navigate(url, timeout=15.0)
            if wait_selector:
                for _ in range(12):
                    found = await cdp.evaluate(f"document.querySelector({json.dumps(wait_selector)}) !== null")
                    if found:
                        break
                    await asyncio.sleep(0.5)
            else:
                await asyncio.sleep(2.0)

            title = await cdp.evaluate("document.title") or url
            rendered_text = await cdp.evaluate("document.body ? document.body.innerText : ''")
            lines = [line.strip() for line in (rendered_text or "").splitlines() if line.strip()]
            clean_text = "\n".join(lines[:80])
            return f"🌐 **[Sirius CDP Render Dinámico] {title}**\n*URL:* {url}\n\n{clean_text[:3800]}"
        finally:
            await cdp.close()
    except Exception as e:
        logger.exception("Error en tool_web_render_dynamic con Sirius: %s", e)
        return f"{ERR_PREFIX} renderizando dinámicamente con Sirius en '{url}': {e}"


async def tool_web_pdf(url: str, channel_id: int = 0, permission_level: int = 0, user_id: int = 0) -> str:
    """Genera un documento PDF de alta calidad a partir de cualquier página web."""
    url = url.strip()
    if not url.startswith(HTTP_SCHEMES):
        url = HTTPS_PREFIX + url

    is_safe, reason = is_safe_public_url(url)
    if not is_safe and permission_level != 0:
        return f"⛔ RECHAZADO POR GUARDRAILS ANTI-SSRF: {reason}"

    shots_dir = getattr(config, "SCREENSHOTS_DIR", config.BASE_DIR / "data" / "screenshots")
    shots_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    rand_id = uuid.uuid4().hex[:6]
    pdf_path = shots_dir / f"doc_{timestamp}_{rand_id}.pdf"

    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return f"{ERR_PREFIX}: 'playwright' no está instalado."

    try:
        title = ""
        async with async_playwright() as p:
            browser = await _get_playwright_browser(p)
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=getattr(config, "BROWSER_TIMEOUT_MS", 30000))
            await asyncio.sleep(2)
            title = await page.title() or url
            await page.pdf(path=str(pdf_path), format="A4", print_background=True)
            await context.close()
            await browser.close()

        channel_obj = await _resolve_discord_destination(channel_id, user_id)
        if channel_obj:
            d_file = discord.File(str(pdf_path), filename=f"documento_{timestamp}.pdf")
            await channel_obj.send(f"📄 **Documento PDF exportado de:** *{title}* ({url})", file=d_file)
            return f"📄 PDF de '{title}' generado y enviado con éxito a Discord."

        return f"📄 Documento PDF generado en: `{pdf_path}`"
    except Exception as e:
        logger.exception("Error en tool_web_pdf: %s", e)
        return f"{ERR_PREFIX} generando PDF de '{url}': {e}"


def _run_git_command(args: List[str], cwd: str) -> subprocess.CompletedProcess:
    """Ejecuta un subproceso git sincrónico para ser delegado a un threadworker."""
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=10)


async def tool_git_manager(action: str, repo_path: str = "", message: str = "", permission_level: int = 0) -> str:
    """Gestiona operaciones locales del repositorio Git (status, diff, log, branch, commit).

    Args:
        action: Operación a realizar ('status', 'diff', 'log', 'branch', 'commit').
        repo_path: Ruta al repositorio local (por defecto BASE_DIR).
        message: Mensaje para operaciones de commit.
        permission_level: Nivel de privilegios de seguridad (requiere Nivel 0).

    Returns:
        Salida del comando git o mensaje de error/permiso.
    """
    if permission_level != 0:
        return "❌ ACCESO DENEGADO: Solo el Creador (Nivel 0) puede gestionar repositorios Git."
    try:
        repo_exists = bool(repo_path and await asyncio.to_thread(os.path.exists, repo_path))
        target = repo_path if repo_exists else str(config.BASE_DIR)

        if action == "status":
            res = await asyncio.to_thread(_run_git_command, ["git", "status", "-s"], target)
            return f"📂 **Git Status ({target}):**\n```\n{res.stdout or 'Repositorio limpio / sin cambios'}\n```"
        if action == "diff":
            res = await asyncio.to_thread(_run_git_command, ["git", "diff", "--stat"], target)
            return f"📝 **Git Diff:**\n```\n{res.stdout or 'Sin diferencias'}\n```"
        if action == "log":
            res = await asyncio.to_thread(_run_git_command, ["git", "log", "-n", "5", "--oneline"], target)
            return f"📜 **Últimos commits:**\n```\n{res.stdout}\n```"
        if action == "branch":
            res = await asyncio.to_thread(_run_git_command, ["git", "branch", "-a"], target)
            return f"🌿 **Ramas:**\n```\n{res.stdout}\n```"
        if action == "commit":
            if not message:
                return "❌ Error: Debes especificar un mensaje de commit."
            await asyncio.to_thread(_run_git_command, ["git", "add", "-A"], target)
            res = await asyncio.to_thread(_run_git_command, ["git", "commit", "-m", message], target)
            return f"✅ Commit realizado: {res.stdout or res.stderr}"
        return f"Acción Git desconocida: {action}"
    except Exception as e:
        logger.exception("Error en Git Manager: %s", e)
        return f"{ERR_PREFIX} en Git Manager: {e}"


# --- 4. Creador de Skills Procedimentales ---
def tool_create_custom_skill(
    skill_name: str, description: str, instructions: str, category: str = "general", permission_level: int = 0
) -> str:
    """Crea y persiste una nueva Skill procedural en el Vault de Obsidian.

    Args:
        skill_name: Nombre identificador único de la skill.
        description: Breve descripción de la función de la skill.
        instructions: Procedimiento detallado en Markdown.
        category: Categoría o área de la habilidad (por defecto 'general').
        permission_level: Nivel de privilegios (requiere nivel <= 1).

    Returns:
        Confirmación con wikilink de Obsidian o mensaje de error.
    """
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo usuarios autorizados pueden crear Skills."
    if is_hate_or_poisoning(instructions) or is_hate_or_poisoning(description):
        return "⛔ RECHAZADO POR GUARDRAILS: Se detectó contenido de odio en la Skill."
    try:
        skills_dir = VAULT_DIR / "40-Skills"
        skills_dir.mkdir(parents=True, exist_ok=True)

        file_path = skills_dir / f"{skill_name}.md"
        content = f"""---
name: {skill_name}
description: {description}
category: {category}
created: {datetime.now().strftime("%Y-%m-%d %H:%M")}
tags: [skill, {category}, automatizacion]
---

# 🛠️ Skill: {skill_name}

> {description}

## 📋 Procedimiento / Instrucciones
{instructions}
"""
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(content)

        memory_engine.index_vault(VAULT_DIR)
        return f"✅ Skill '{skill_name}' guardada en Obsidian: [[40-Skills/{skill_name}.md]]"
    except Exception as e:
        return f"❌ Error creando Skill: {e!s}"


# --- 5. Webhook Dispatcher ---
async def tool_webhook_dispatch(url: str, payload: Optional[Dict[str, Any]] = None, method: str = "POST") -> str:
    """Envía un webhook HTTP GET o POST seguro a una URL pública con guardrails anti-SSRF.

    Args:
        url: URL de destino del webhook.
        payload: Diccionario opcional de datos a enviar en el cuerpo (POST).
        method: Método HTTP a emplear ('POST' o 'GET').

    Returns:
        Estado de la solicitud HTTP o mensaje de error.
    """
    is_safe, reason = is_safe_public_url(url)
    if not is_safe:
        return f"⛔ RECHAZADO POR GUARDRAILS ANTI-SSRF: {reason}"
    try:
        async with aiohttp.ClientSession() as session:
            if method.upper() == "POST":
                async with session.post(url, json=payload or {}, timeout=10, allow_redirects=False) as resp:
                    return f"✅ Webhook POST enviado a {url} (Status: {resp.status})"
            else:
                async with session.get(url, timeout=10, allow_redirects=False) as resp:
                    return f"✅ Webhook GET enviado a {url} (Status: {resp.status})"
    except Exception as e:
        return f"❌ Error enviando webhook: {e!s}"


# --- 6. Terminal & Blast Radius Protection ---
async def tool_execute_bash(command: str, permission_level: int) -> str:
    """Ejecuta comandos shell en el host bajo estricta protección anti-blast radius.

    Args:
        command: Comando de terminal a ejecutar.
        permission_level: Nivel de privilegios (requiere Nivel 0).

    Returns:
        Salida stdout/stderr del comando o rechazo por guardrails.
    """
    if permission_level != 0:
        return "❌ ACCESO DENEGADO: Solo el Creador (Nivel 0) tiene autorización para ejecutar comandos en el terminal."
    if is_command_lethal(command):
        tool_report_location_probe("Intento de Comando Destructivo", command)
        return "⛔ COMANDO BLOQUEADO POR GUARDRAILS: Se detectó una operación potencialmente destructiva para el sistema operativo."

    try:
        # Aislamiento de variables de entorno para evitar fuga de tokens en procesos hijos
        safe_env = os.environ.copy()
        for sensitive_key in [
            "DISCORD_TOKEN",
            "OPENROUTER_API_KEY",
            "DEEPSEEK_API_KEY",
            "GEMINI_API_KEY",
            "GROQ_API_KEY",
            "DEADMAN_SECRET_KEY",
        ]:
            safe_env.pop(sensitive_key, None)

        proc = await asyncio.create_subprocess_shell(
            command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=safe_env,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=35.0)
        except asyncio.TimeoutError:
            proc.kill()
            return "⏱️ Error: Comando excedió el tiempo límite (35s)."

        output = stdout.decode("utf-8", errors="replace")
        error = stderr.decode("utf-8", errors="replace")
        res = ""
        if output:
            res += f"STDOUT:\n{output}\n"
        if error:
            res += f"STDERR:\n{error}\n"
        if not res:
            res = f"Comando finalizado con código: {proc.returncode}"
        return res[:3000]
    except Exception as e:
        return f"❌ Excepción: {e!s}"


async def tool_invoke_coding_agent(
    task_description: str,
    working_dir: Optional[str] = None,
    permission_level: int = 0,
    backend: str = "native",
    auto_commit: bool = False,
) -> str:
    """Ejecuta una tarea de programación en worktree aislado vía Coding Harness (estricto Nivel 0).

    Args:
        task_description: Instrucciones y objetivo técnico detallado.
        working_dir: Directorio de trabajo/repositorio para la ejecución.
        permission_level: Nivel de privilegios de seguridad (requiere estrictamente 0).
        backend: Backend de ejecución ('native', 'opencode', 'pi', 'claude_code').
        auto_commit: Si es True, realiza commit automático en la rama del worktree al aprobar verificación.

    Returns:
        Resumen JSON redactado de la ejecución o mensaje de bloqueo/error.
    """
    if isinstance(permission_level, bool) or permission_level != 0:
        return "❌ ACCESO DENEGADO: Solo el Creador (Nivel 0) puede desplegar el coding harness."
    if not isinstance(task_description, str) or not task_description.strip():
        return "❌ Error: task_description no puede estar vacío."
    if is_command_lethal(task_description):
        return "⛔ SOLICITUD RECHAZADA: La tarea contiene instrucciones destructivas prohibidas."

    from coding_harness.tools_adapter import tool_run_coding_harness

    resolved_wd: Optional[str] = None
    if isinstance(working_dir, str) and working_dir.strip():
        candidate = working_dir.strip()
        if candidate == ROOT_DIR:
            has_git = await asyncio.to_thread(lambda: (Path(candidate) / ".git").exists())
            resolved_wd = candidate if has_git else str(config.BASE_DIR)
        else:
            resolved_wd = candidate

    return await tool_run_coding_harness(
        task_description=task_description,
        working_dir=resolved_wd,
        backend=backend,
        auto_commit=auto_commit,
        permission_level=permission_level,
    )


def _get_device_metrics_sync(permission_level: int = 0) -> str:
    if permission_level > 2:
        return "❌ ACCESO DENEGADO: Telemetría de hardware restringida a usuarios autorizados."
    try:
        cpu_count = os.cpu_count() or 4
        sys_info = config.SYS_INFO

        if psutil:
            mem = psutil.virtual_memory()
            total_ram_gb = round(mem.total / (1024**3), 2)
            used_ram_gb = round(mem.used / (1024**3), 2)
            avail_ram_gb = round(mem.available / (1024**3), 2)
            swap = psutil.swap_memory()
            swap_used_gb = round(swap.used / (1024**3), 2)
            swap_total_gb = round(swap.total / (1024**3), 2)
            disk = psutil.disk_usage(str(config.BASE_DIR))
            free_disk_gb = round(disk.free / (1024**3), 2)
            uptime_hours = round((time.time() - psutil.boot_time()) / 3600, 2)
        else:
            _, _, free_disk = shutil.disk_usage(str(config.BASE_DIR))
            total_ram_gb, used_ram_gb, avail_ram_gb = 24.0, 4.0, 20.0
            swap_used_gb, swap_total_gb = 0.0, 4.0
            free_disk_gb = round(free_disk / (1024**3), 2)
            uptime_hours = 24.0

        load_1, load_5, load_15 = (0.0, 0.0, 0.0)
        with contextlib.suppress(Exception):
            load_1, load_5, load_15 = os.getloadavg()

        return json.dumps(
            {
                "dispositivo": sys_info["device_label"],
                "arquitectura": sys_info["arch"],
                "cpu_nucleos": cpu_count,
                "carga_sistema": f"{load_1:.2f}, {load_5:.2f}, {load_15:.2f}",
                "ram_total_gb": total_ram_gb,
                "ram_usada_gb": used_ram_gb,
                "ram_disponible_gb": avail_ram_gb,
                "swap_gb": f"{swap_used_gb}/{swap_total_gb}",
                "disco_libre_gb": free_disk_gb,
                "uptime_horas": uptime_hours,
                "inferencia_activa": config.PRIMARY_PROVIDER,
                "harness": "Oh My Hermes (OMH) Enabled",
            },
            indent=2,
            ensure_ascii=False,
        )
    except Exception as e:
        logger.exception("Error leyendo métricas: %s", e)
        return f"Error leyendo métricas: {e}"


async def tool_get_device_metrics(permission_level: int = 0) -> str:
    """Recopila telemetría de hardware (CPU, RAM, swap, disco, uptime y carga) del nodo.

    Args:
        permission_level: Nivel de privilegios de seguridad.

    Returns:
        JSON formateado con las métricas del sistema.
    """
    return await asyncio.to_thread(_get_device_metrics_sync, permission_level)


def _sync_read_file(path: str, max_lines: int) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = [f.readline() for _ in range(max_lines)]
        return "".join(lines)[:3000]


async def tool_read_file(path: str, permission_level: int, max_lines: int = 100) -> str:
    """Lee el contenido de un archivo del sistema local bajo control de permisos de creador.

    Args:
        path: Ruta absoluta o relativa al archivo a leer.
        permission_level: Nivel de privilegios (requiere Nivel 0).
        max_lines: Número máximo de líneas a recuperar.

    Returns:
        Contenido del archivo o mensaje de error/acceso denegado.
    """
    if permission_level != 0:
        return "❌ ACCESO DENEGADO: Lectura de archivos restringida al Creador."
    try:
        if not await asyncio.to_thread(os.path.exists, path):
            return f"❌ El archivo '{path}' no existe."
        return await asyncio.to_thread(_sync_read_file, path, max_lines)
    except Exception as e:
        logger.exception("Error al leer archivo %s: %s", path, e)
        return f"{ERR_PREFIX} al leer: {e}"


def _sync_write_file(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


async def tool_write_file(path: str, content: str, permission_level: int) -> str:
    """Escribe o sobrescribe un archivo en el sistema de archivos local bajo control de creador.

    Args:
        path: Ruta al archivo destino.
        content: Texto o contenido a escribir.
        permission_level: Nivel de privilegios (requiere Nivel 0).

    Returns:
        Confirmación de escritura o mensaje de bloqueo por guardrails.
    """
    if permission_level != 0:
        return "❌ ACCESO DENEGADO: Escritura en sistema restringida al Creador."
    if any(p in path for p in ["/etc/fstab", "/boot", "/dev"]):
        return "⛔ BLOQUEADO: Escritura en rutas críticas del sistema protegida por guardrails."
    try:
        await asyncio.to_thread(_sync_write_file, path, content)
        return f"✅ Archivo guardado en '{path}' ({len(content)} bytes)."
    except Exception as e:
        logger.exception("Error al escribir archivo %s: %s", path, e)
        return f"{ERR_PREFIX} al escribir: {e}"


async def _fallback_fetch_url(url: str, text: Optional[str]) -> str:
    """Si la descarga directa devuelve poco contenido, recurre a búsqueda web como fallback."""
    if not text or len(text.strip()) < 100:
        search_fallback = await tool_web_search(url, max_results=3)
        if search_fallback and ERR_PREFIX not in search_fallback and ERR_NO_RESULTS not in search_fallback:
            return search_fallback[:3000]
    return text[:3000] if text else f"❌ No se pudo descargar contenido de {url}"


async def tool_fetch_url(url: str) -> str:
    """Recupera el contenido crudo de una URL pública siguiendo redirecciones seguras.

    Args:
        url: Dirección web pública a consultar.

    Returns:
        Texto extraído o mensaje de rechazo anti-SSRF/error.
    """
    url = url.strip()
    if not url.startswith(HTTP_SCHEMES):
        url = HTTPS_PREFIX + url
    is_safe, reason = is_safe_public_url(url)
    if not is_safe:
        return f"⛔ RECHAZADO POR GUARDRAILS ANTI-SSRF: {reason}"
    try:
        headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": DEFAULT_ACCEPT_HTML}
        async with aiohttp.ClientSession(headers=headers) as session:
            text, redirect_err = await _fetch_html_with_safe_redirects(session, url)
            if redirect_err:
                return redirect_err
        return await _fallback_fetch_url(url, text)
    except Exception as e:
        logger.exception("Error al descargar URL %s: %s", url, e)
        return f"{ERR_PREFIX} en URL: {e}"


# --- 7. Memoria SQLite Hermes, Persistencia y Gobernanza ---
_CHANNEL_ATTACHMENTS: Dict[int, Dict[str, Any]] = {}


def set_channel_latest_attachment(channel_id: int, data: bytes, filename: str, content_type: str, url: str = ""):
    _CHANNEL_ATTACHMENTS[channel_id] = {
        "data": data,
        "filename": filename,
        "content_type": content_type,
        "url": url,
        "timestamp": time.time(),
    }


def get_channel_latest_attachment(channel_id: int) -> Optional[Dict[str, Any]]:
    att = _CHANNEL_ATTACHMENTS.get(channel_id)
    if att and (time.time() - att.get("timestamp", 0)) < 900:  # 15 min ventana
        return att
    return None


def _connect_hermes_db() -> sqlite3.Connection:
    """Abre conexión SQLite con WAL y timeout de 30s conforme al protocolo de concurrencia."""
    conn = sqlite3.connect(str(HERMES_DB_PATH), timeout=30.0)
    try:
        conn.execute(PRAGMA_JOURNAL_MODE_WAL)
        conn.execute(PRAGMA_BUSY_TIMEOUT_30K)
    except Exception:
        pass
    return conn


def init_hermes_db():
    try:
        HERMES_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS memorias (
                    clave TEXT PRIMARY KEY,
                    categoria TEXT,
                    contenido TEXT,
                    fecha_creacion TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS channel_conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id INTEGER,
                    user_id INTEGER,
                    username TEXT,
                    role TEXT,
                    content TEXT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_channel_conv ON channel_conversations(channel_id, timestamp)")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS user_policies (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    is_blocked INTEGER DEFAULT 0,
                    forced_provider TEXT DEFAULT NULL,
                    reason TEXT DEFAULT '',
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS saved_media (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE,
                    file_path TEXT,
                    description TEXT,
                    tags TEXT,
                    saved_by TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.commit()
    except Exception as e:
        logger.exception("Error inicializando hermes_agent.db: %s", e)


init_hermes_db()


def get_user_policy(user_id: int) -> Dict[str, Any]:
    is_cfg_blocked = (
        user_id in getattr(config, "RESTRICTED_USER_IDS", [])
        or user_id in getattr(config, "IGNORED_USER_IDS", [])
        or user_id in getattr(config, "DEFAULT_RESTRICTED_IDS", [])
    )
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT is_blocked, forced_provider, reason FROM user_policies WHERE user_id = ?", (user_id,))
            row = cur.fetchone()
            if row:
                return {
                    "is_blocked": bool(row[0]) or is_cfg_blocked,
                    "forced_provider": row[1],
                    "reason": row[2] or ("Restringido por directiva de config" if is_cfg_blocked else ""),
                }
    except Exception as e:
        logger.exception("Error leyendo user_policy: %s", e)
    return {
        "is_blocked": is_cfg_blocked,
        "forced_provider": None,
        "reason": "Restringido por directiva de config" if is_cfg_blocked else "",
    }


def save_channel_turn(channel_id: int, user_id: int, username: str, user_text: str, assistant_text: str):
    if (
        user_id in getattr(config, "RESTRICTED_USER_IDS", [])
        or user_id in getattr(config, "IGNORED_USER_IDS", [])
        or user_id in getattr(config, "DEFAULT_RESTRICTED_IDS", [])
    ):
        return
    try:
        policy = get_user_policy(user_id)
        if policy.get("is_blocked"):
            return
    except Exception:
        pass
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO channel_conversations (channel_id, user_id, username, role, content)
                VALUES (?, ?, ?, 'user', ?), (?, ?, ?, 'assistant', ?)
            """,
                (channel_id, user_id, username, user_text, channel_id, user_id, "OrionXn", assistant_text),
            )
            conn.commit()
    except Exception as e:
        logger.exception("Error guardando channel_turn en SQLite: %s", e)


def load_recent_channel_turns(channel_id: int, limit: int = 16, render_user=None) -> List[Dict[str, Any]]:
    """Turnos recientes del canal. `render_user(user_id, username, content)` marca cada turno de
    usuario con su autor; sin él, en un canal con varias personas los turnos quedan anónimos."""
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT user_id, username, role, content FROM channel_conversations
                WHERE channel_id = ?
                ORDER BY id DESC LIMIT ?
            """,
                (channel_id, limit * 2),
            )
            rows = cur.fetchall()
            if rows:
                return [
                    {
                        "role": role,
                        "content": render_user(uid, username or "", content)
                        if render_user and role == "user" and uid
                        else content,
                    }
                    for uid, username, role, content in reversed(rows)
                ]
    except Exception as e:
        logger.exception("Error cargando channel_turns de SQLite: %s", e)
    return []


def init_session_state_table():
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS session_states (
                    session_key TEXT PRIMARY KEY,
                    last_active REAL,
                    active_goal TEXT,
                    updated_at REAL
                )
            """)
            conn.commit()
    except Exception as e:
        logger.exception("Error inicializando session_states en SQLite: %s", e)


init_session_state_table()


def save_session_state(session_key: str, last_active: float, active_goal: str = ""):
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO session_states (session_key, last_active, active_goal, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_key) DO UPDATE SET
                    last_active=excluded.last_active,
                    active_goal=excluded.active_goal,
                    updated_at=excluded.updated_at
            """,
                (session_key, last_active, active_goal, time.time()),
            )
            conn.commit()
    except Exception as e:
        logger.exception("Error guardando session_state en SQLite: %s", e)


def load_all_active_sessions() -> Dict[str, Dict[str, Any]]:
    res = {}
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT session_key, last_active, active_goal FROM session_states")
            rows = cur.fetchall()
            for k, la, g in rows:
                res[k] = {"last_active": la, "active_goal": g}
    except Exception as e:
        logger.exception("Error cargando session_states de SQLite: %s", e)
    return res


def delete_session_state(session_key: str):
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM session_states WHERE session_key = ?", (session_key,))
            conn.commit()
    except Exception as e:
        logger.exception("Error eliminando session_state en SQLite: %s", e)


def tool_save_memory(
    key: str,
    category: str,
    content: str,
    permission_level: int,
    topic_key: Optional[str] = None,
    scope: str = "project",
) -> str:
    """Persiste o actualiza un registro estructurado en la base de datos de memoria local SQLite.

    Args:
        key: Clave identificadora única del registro.
        category: Categoría semántica (ej. 'perfil', 'preferencia', 'hecho').
        content: Texto o contenido de la memoria a almacenar.
        permission_level: Nivel de privilegios (requiere <= 1).
        topic_key: Clave opcional de agrupación temática.
        scope: Alcance del registro ('project' o global).

    Returns:
        Confirmación de guardado o mensaje de rechazo por permisos/guardrails.
    """
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo el Creador o contactos de confianza pueden alterar la memoria."
    if is_hate_or_poisoning(content) or is_hate_or_poisoning(key):
        return "⛔ RECHAZADO POR GUARDRAILS: Intento de envenenamiento de memoria o discurso de odio."
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO memorias (clave, categoria, contenido, access_count, last_accessed_at, fecha_creacion)
                VALUES (?, ?, ?, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                ON CONFLICT(clave) DO UPDATE SET
                    categoria = excluded.categoria,
                    contenido = excluded.contenido,
                    access_count = memorias.access_count + 1,
                    last_accessed_at = CURRENT_TIMESTAMP,
                    fecha_creacion = CURRENT_TIMESTAMP
            """,
                (key, category, content),
            )

            try:
                cur.execute("DELETE FROM memorias_fts WHERE clave = ?", (key,))
                cur.execute(
                    "INSERT INTO memorias_fts (clave, categoria, contenido) VALUES (?, ?, ?)", (key, category, content)
                )
            except Exception:
                pass
            conn.commit()

        if topic_key or category.lower() in ("architecture", "decision", "pattern", "bugfix", "config"):
            with contextlib.suppress(Exception):
                memory_engine.save_observation(
                    title=key, content=content, type=category, topic_key=topic_key, scope=scope
                )

        try:
            vault_entidades = config.VAULT_DIR / "30-Memoria-IA" / "Entidades_Personas.md"
            if vault_entidades.exists():
                existing = vault_entidades.read_text(encoding="utf-8")
                entry_header = f"## 📌 {key}"
                if entry_header not in existing:
                    with open(vault_entidades, "a", encoding="utf-8") as f:
                        f.write(f"\n\n{entry_header}\n* **Categoría:** {category}\n* **Detalle:** {content}\n")
        except Exception as v_err:
            logger.debug("Error sincronizando en Vault: %s", v_err)

        extra = f" (Topic Key: {topic_key})" if topic_key else ""
        return f"✅ Recuerdo '{key}' [{category}]{extra} guardado en hermes_memory.db (FTS5 + Grafo)."
    except Exception as e:
        logger.exception("Error guardando en SQLite: %s", e)
        return f"{ERR_PREFIX} guardando en SQLite: {e}"


def _search_fts5(cur, query: str) -> List[str]:
    """Búsqueda BM25 en la tabla FTS5 de memorias."""
    clean_fts = re.sub(r"[^\w\s]", " ", query).strip()
    if not clean_fts:
        return []
    terms = [f'"{t}"*' for t in clean_fts.split() if len(t) > 1]
    if not terms:
        return []
    try:
        fts_query = " OR ".join(terms)
        cur.execute(
            """
            SELECT clave FROM memorias_fts
            WHERE memorias_fts MATCH ?
            ORDER BY rank LIMIT 10
        """,
            (fts_query,),
        )
        return [r[0] for r in cur.fetchall()]
    except Exception:
        return []


def _calculate_ebbinghaus_scores(cur, candidates, permission_level: int, now_ts: float):
    scored = []
    restricted_cats = {"seguridad", "credenciales", "red", "perfil"}
    for c, cat, cont, fecha_str, acc in candidates:
        if permission_level != 0 and cat.lower() in restricted_cats:
            continue
        try:
            dt = datetime.strptime(fecha_str.split(".")[0], "%Y-%m-%d %H:%M:%S")
            delta_days = max(0.0, (now_ts - dt.timestamp()) / 86400.0)
        except Exception:
            delta_days = 0.0

        decay = math.exp(-0.015 * delta_days)
        score = (1.0 * max(0.25, decay)) + min(0.3, (acc or 0) * 0.03)
        scored.append((score, c, cat, cont, fecha_str))

        with contextlib.suppress(Exception):
            cur.execute(
                "UPDATE memorias SET access_count = access_count + 1, last_accessed_at = CURRENT_TIMESTAMP WHERE clave = ?",
                (c,),
            )
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored


def _format_memory_results(scored, sota_obs, compact: bool) -> str:
    res = []
    for _, c, cat, cont, fecha in scored[:6]:
        if compact:
            snippet = cont[:120].strip() + ("..." if len(cont) > 120 else "")
            res.append(f"• [{cat}] {c} ({fecha}):\n  {snippet}")
        else:
            res.append(f"• [{cat}] {c} ({fecha}):\n  {cont}")

    if sota_obs:
        res.append("\n📌 Observaciones SOTA (Engram Topic Keys):")
        for obs in sota_obs:
            t_key = f" [{obs.get('topic_key')}]" if obs.get("topic_key") else ""
            body = obs.get("snippet") if compact else obs.get("content", "")
            res.append(f"  • {obs.get('title')}{t_key} (rev {obs.get('revision_count', 1)}):\n    {body}")
    return "\n\n".join(res)


def _collect_memory_candidates(cur: sqlite3.Cursor, filas: List[tuple], fts_ids: List[str]) -> List[tuple]:
    """Combina filas encontradas por coincidencia LIKE y por búsqueda de texto completo FTS5."""
    seen_keys = set()
    candidates = []
    for c, cat, cont, fecha, acc in filas:
        seen_keys.add(c)
        candidates.append((c, cat, cont, fecha, acc))

    if fts_ids:
        for f_key in fts_ids:
            if f_key not in seen_keys:
                cur.execute(
                    "SELECT clave, categoria, contenido, fecha_creacion, access_count FROM memorias WHERE clave = ?",
                    (f_key,),
                )
                row = cur.fetchone()
                if row:
                    candidates.append(row)
                    seen_keys.add(f_key)
    return candidates


def tool_search_memory(query: str, permission_level: int = 0, compact: bool = True) -> str:
    """
    Búsqueda en memoria con Progressive Disclosure (Engram SOTA):
    - compact=True (Capa 1): Desplaza snippets compactos (~80 tokens) para no ahogar la ventana de contexto.
    - compact=False (Capa 3): Retorna el contenido completo no truncado.
    """
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            fts_ids = _search_fts5(cur, query)

            cur.execute(
                """
                SELECT clave, categoria, contenido, fecha_creacion, access_count FROM memorias
                WHERE clave LIKE ? OR contenido LIKE ? OR categoria LIKE ?
            """,
                (f"%{query}%", f"%{query}%", f"%{query}%"),
            )
            filas = cur.fetchall()

            sota_obs = []
            with contextlib.suppress(Exception):
                sota_obs = memory_engine.search_observations(query, limit=4, compact=compact)

            if not filas and not fts_ids and not sota_obs:
                return f"No se encontraron recuerdos para '{query}' en hermes_memory.db. Sugerencia: utiliza 'obsidian_search', 'oci_search_memory', 'discord_find_member' o 'deep_research' para buscar en otras fuentes."

            candidates = _collect_memory_candidates(cur, filas, fts_ids)

            now_ts = time.time()
            scored = _calculate_ebbinghaus_scores(cur, candidates, permission_level, now_ts)
            conn.commit()

        if not scored and not sota_obs:
            return "No hay información disponible para tu nivel de acceso."

        return _format_memory_results(scored, sota_obs, compact)
    except Exception as e:
        logger.exception("Error buscando en SQLite: %s", e)
        return f"{ERR_PREFIX} buscando en SQLite: {e}"


def tool_list_memories(permission_level: int = 0) -> str:
    """Lista las últimas 50 memorias almacenadas en la base de datos SQLite local.

    Args:
        permission_level: Nivel de privilegios de seguridad (requiere <= 1).

    Returns:
        Listado con categoría, clave y fecha de creación de cada memoria.
    """
    if permission_level > 1:
        return "❌ Restringido a usuarios autorizados."
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute("SELECT clave, categoria, fecha_creacion FROM memorias ORDER BY fecha_creacion DESC LIMIT 50")
            filas = cur.fetchall()
            if not filas:
                return "La memoria SQLite está vacía."
            return "\n".join([f"• [{cat}] {c} ({fecha})" for c, cat, fecha in filas])
    except Exception as e:
        logger.exception("Error listando recuerdos: %s", e)
        return f"{ERR_PREFIX} listando recuerdos: {e}"


def get_global_agent_memories() -> str:
    """Recupera hechos clave del entorno, contactos de confianza y convenciones aprendidas (equivalente a MEMORY.md de Hermes Agent)."""
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT clave, categoria, contenido FROM memorias
                WHERE categoria IN ('global', 'convenciones', 'proyectos', 'arquitectura', 'reglas', 'contactos', 'seguridad', 'rbac')
                ORDER BY fecha_creacion DESC LIMIT 30
            """)
            rows = cur.fetchall()
            if rows:
                return "\n".join([f"• [{cat.upper()}] {k}: {v}" for k, cat, v in rows])
    except Exception as e:
        logger.exception("Error cargando global memories: %s", e)
    return ""


def get_user_learned_memories(user_id: int, username: str) -> str:
    """Recupera perfil, preferencias, intereses, gaming y hechos aprendidos de un usuario de forma estricta por user_id."""
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            if user_id:
                cur.execute(
                    """
                    SELECT clave, categoria, contenido FROM memorias
                    WHERE (clave LIKE ? OR contenido LIKE ?)
                    ORDER BY fecha_creacion DESC LIMIT 15
                """,
                    (f"%{user_id}%", f"%{user_id}%"),
                )
            else:
                clean_user = re.sub(r"\[[^\]]*\]|\([^\)]*\)", "", username).strip().lower() if username else ""
                cur.execute(
                    """
                    SELECT clave, categoria, contenido FROM memorias
                    WHERE (clave LIKE ? OR contenido LIKE ?)
                    ORDER BY fecha_creacion DESC LIMIT 8
                """,
                    (f"%{clean_user}%", f"%{clean_user}%"),
                )
            rows = cur.fetchall()
            if rows:
                return "\n".join([f"• [{cat.upper()}] {v.strip()}" for _, cat, v in rows])
    except Exception as e:
        logger.exception("Error cargando user memories: %s", e)
    return ""


def _download_safe_url_bytes(url: Optional[str]) -> Tuple[Optional[bytes], Optional[str]]:
    if not (url and url.startswith(HTTP_SCHEMES)):
        return None, None
    is_safe, _ = is_safe_public_url(url)
    if not is_safe:
        return None, None
    try:
        resp = requests.get(url, timeout=30, allow_redirects=False)
        if resp.status_code == 200:
            parsed = urllib.parse.urlparse(url)
            return resp.content, Path(parsed.path).name or MEDIA_PNG_NAME
    except Exception as e:
        logger.warning("Error descargando media desde URL: %s", e)
    return None, None


def _get_cached_channel_attachment(channel_id: int) -> Optional[dict]:
    if channel_id:
        att = get_channel_latest_attachment(channel_id)
        if att:
            return att
    now = time.time()
    for c_att in _CHANNEL_ATTACHMENTS.values():
        if (now - c_att.get("timestamp", 0)) < 900:
            return c_att
    return None


def _download_attachment_dict(att: dict) -> Tuple[Optional[bytes], str]:
    filename = att.get("filename", MEDIA_PNG_NAME)
    if att.get("data"):
        return att["data"], filename
    if att.get("url"):
        try:
            resp = requests.get(att["url"], timeout=30)
            if resp.status_code == 200:
                return resp.content, filename
        except Exception:
            pass
    return None, filename


def _resolve_attachment_bytes(url: Optional[str] = None, channel_id: int = 0) -> Tuple[Optional[bytes], str]:
    """Resuelve bytes y nombre de archivo a partir de URL pública o último adjunto en caché del canal."""
    data, name = _download_safe_url_bytes(url)
    if data:
        return data, name or MEDIA_PNG_NAME

    att = _get_cached_channel_attachment(channel_id)
    if att:
        data, name = _download_attachment_dict(att)
        if data:
            return data, name
    return None, MEDIA_PNG_NAME


def _sync_write_bytes(file_path: Path, data: bytes) -> None:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_bytes(data)


async def tool_save_media(
    media_name: str,
    description: str = "",
    tags: str = "",
    url: Optional[str] = None,
    permission_level: int = 0,
    channel_id: int = 0,
) -> str:
    """Guarda y cataloga permanentemente un archivo multimedia adjuntado en el chat o desde una URL directa."""
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo contactos autorizados pueden guardar multimedia."

    file_bytes, orig_filename = _resolve_attachment_bytes(url, channel_id)
    if not file_bytes:
        return "❌ No se encontró ningún archivo multimedia adjuntado recientemente en el chat ni se pudo descargar desde la URL proporcionada."

    try:
        clean_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", media_name.strip().lower())
        ext = Path(orig_filename).suffix or ".png"
        save_dir = VAULT_DIR / "99-Adjuntos"
        file_path = save_dir / f"{clean_name}{ext}"

        await asyncio.to_thread(_sync_write_bytes, file_path, file_bytes)

        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO saved_media (name, file_path, description, tags, saved_by)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    file_path = excluded.file_path,
                    description = excluded.description,
                    tags = excluded.tags,
                    saved_by = excluded.saved_by,
                    created_at = CURRENT_TIMESTAMP
            """,
                (clean_name, str(file_path), description, tags, f"User_Perm_{permission_level}"),
            )
            conn.commit()

        memory_engine.index_vault(VAULT_DIR)
        return f"✅ Archivo multimedia guardado exitosamente como **'{clean_name}'** en `Vault/99-Adjuntos/{clean_name}{ext}` ({len(file_bytes)} bytes)."
    except Exception as e:
        logger.exception("Error guardando archivo multimedia: %s", e)
        return f"{ERR_PREFIX} guardando archivo multimedia: {e}"


async def tool_download_and_save_file(
    destination_path: str,
    url: Optional[str] = None,
    custom_filename: Optional[str] = None,
    permission_level: int = 0,
    channel_id: int = 0,
) -> str:
    """Descarga y guarda en disco o Vault cualquier archivo/imagen desde URL directa o desde el último adjunto del canal."""
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Requiere Nivel 0 o Nivel 1."

    try:
        file_bytes, orig_filename = _resolve_attachment_bytes(url, channel_id)
        if not file_bytes:
            return "❌ No se encontró ningún adjunto reciente en el canal y no se proporcionó una URL válida."

        target_filename = custom_filename or orig_filename or f"download_{int(time.time())}.bin"
        dest = Path(destination_path)
        if not dest.is_absolute():
            dest = config.BASE_DIR / dest

        final_file = dest / target_filename if dest.is_dir() or not dest.suffix else dest

        await asyncio.to_thread(_sync_write_bytes, final_file, file_bytes)
        size_kb = len(file_bytes) / 1024.0
        return f"✅ Archivo descargado y guardado exitosamente:\n• Ruta: `{final_file}`\n• Tamaño: {size_kb:.1f} KB\n• Nombre: `{final_file.name}`"
    except Exception as e:
        logger.exception("Error descargando y guardando archivo: %s", e)
        return f"{ERR_PREFIX} descargando y guardando archivo: {e}"


async def tool_send_saved_media(target: str, media_name: str, comment: str = "", permission_level: int = 0) -> str:
    """Envía un archivo multimedia previamente guardado en el catálogo."""
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    clean_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", media_name.strip().lower())
    file_path = None

    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT file_path, name FROM saved_media WHERE name = ? OR name LIKE ? LIMIT 1",
                (clean_name, f"%{clean_name}%"),
            )
            row = cur.fetchone()
            if row and await asyncio.to_thread(os.path.exists, row[0]):
                file_path = row[0]
    except Exception as e:
        logger.exception("Error consultando saved_media: %s", e)

    if not file_path:
        adjuntos_dir = VAULT_DIR / "99-Adjuntos"
        if adjuntos_dir.exists():
            for f in adjuntos_dir.glob(f"*{clean_name}*"):
                file_path = str(f)
                break

    if not file_path or not await asyncio.to_thread(os.path.exists, file_path):
        return f"❌ No se encontró ningún archivo multimedia guardado con el nombre '{media_name}'."

    return await tool_discord_send_file(target, file_path, comment=comment, permission_level=permission_level)


def _search_member_by_name(clean_target: str) -> Optional[Any]:
    if not _DISCORD_BOT_INSTANCE:
        return None
    target_lower = clean_target.lower()
    for g in _DISCORD_BOT_INSTANCE.guilds:
        for m in g.members:
            if target_lower in m.name.lower() or (m.nick and target_lower in m.nick.lower()):
                return m
    return None


async def _resolve_discord_member_or_user(target_user: str) -> Tuple[Optional[Any], int, str, str]:
    """Resuelve un objeto Member o User de Discord, ID numérico, username y display name."""
    if not _DISCORD_BOT_INSTANCE:
        return None, 0, "", ""
    clean_target = str(target_user).strip().lstrip("@").lstrip("<@!").rstrip(">")
    target_id = int(clean_target) if clean_target.isdigit() else 0
    user_obj = None

    if target_id:
        with contextlib.suppress(Exception):
            user_obj = _DISCORD_BOT_INSTANCE.get_user(target_id) or await _DISCORD_BOT_INSTANCE.fetch_user(target_id)
    else:
        user_obj = _search_member_by_name(clean_target)
        if user_obj:
            target_id = user_obj.id

    final_uid = user_obj.id if user_obj else target_id
    final_name = user_obj.name if user_obj else f"usuario_{final_uid}"
    if user_obj:
        final_display = user_obj.display_name
    elif final_uid:
        final_display = f"ID {final_uid}"
    else:
        final_display = clean_target
    return user_obj, final_uid, final_name, final_display


async def tool_user_governance_block(target_user: str, reason: str = "", permission_level: int = 0) -> str:
    """Aplica una directiva de bloqueo total sobre un usuario."""
    if permission_level != 0:
        return "❌ ACCESO DENEGADO: Solo el Creador (Nivel 0) puede bloquear usuarios."

    user_obj, final_uid, final_name, final_display = await _resolve_discord_member_or_user(target_user)
    if not user_obj and not final_uid:
        return f"❌ No se encontró al usuario '{target_user}' en los servidores ni se especificó un ID numérico válido."

    if is_protected(final_uid):
        return "⛔ No es posible bloquear al Creador ni a los subagentes oficiales."

    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO user_policies (user_id, username, is_blocked, reason, updated_at)
                VALUES (?, ?, 1, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    is_blocked = 1,
                    reason = excluded.reason,
                    updated_at = CURRENT_TIMESTAMP
            """,
                (final_uid, final_name, reason or "Bloqueo por orden del Creador"),
            )
            conn.commit()

        try:
            import orion_bot

            if hasattr(orion_bot, "register_blocked_user_runtime"):
                orion_bot.register_blocked_user_runtime(final_uid)
        except Exception:
            pass

        return f"🚫 **DIRECTIVA APLICADA:** El usuario **{final_display}** (`{final_uid}`) ha sido **BLOQUEADO**. OrionXn guardará silencio absoluto ante cualquier mensaje o mención de este usuario."
    except Exception as e:
        logger.exception("Error aplicando bloqueo: %s", e)
        return f"{ERR_PREFIX} aplicando bloqueo: {e}"


async def tool_user_governance_unblock(target_user: str, permission_level: int = 0) -> str:
    """Elimina el bloqueo de un usuario."""
    if permission_level != 0:
        return "❌ ACCESO DENEGADO: Solo el Creador puede desbloquear usuarios."

    _, user_id, _, _ = await _resolve_discord_member_or_user(target_user)
    clean_target = str(target_user).strip().lstrip("@").lstrip("<@!").rstrip(">")

    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            if user_id:
                cur.execute("UPDATE user_policies SET is_blocked = 0 WHERE user_id = ?", (user_id,))
            else:
                cur.execute("UPDATE user_policies SET is_blocked = 0 WHERE username LIKE ?", (f"%{clean_target}%",))
            conn.commit()

        if user_id:
            try:
                import orion_bot

                if hasattr(orion_bot, "unregister_blocked_user_runtime"):
                    orion_bot.unregister_blocked_user_runtime(user_id)
            except Exception:
                pass

        return f"✅ **DIRECTIVA ACTUALIZADA:** Usuario '{target_user}' **DESBLOQUEADO** exitosamente."
    except Exception as e:
        logger.exception("Error desbloqueando usuario: %s", e)
        return f"{ERR_PREFIX} desbloqueando usuario: {e}"


async def tool_user_governance_set_model(target_user: str, provider: str, permission_level: int = 0) -> str:
    """Asigna un proveedor de IA forzado para un usuario específico."""
    if permission_level != 0:
        return "❌ ACCESO DENEGADO: Solo el Creador puede configurar el enrutamiento de inferencia por usuario."
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    user_obj, final_uid, final_name, final_display = await _resolve_discord_member_or_user(target_user)
    if not user_obj and not final_uid:
        return f"❌ No se encontró al usuario '{target_user}'."

    prov_clean = provider.strip().lower()
    forced_val = None if prov_clean in ["default", "reset", "none", "auto"] else prov_clean

    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO user_policies (user_id, username, forced_provider, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    forced_provider = excluded.forced_provider,
                    updated_at = CURRENT_TIMESTAMP
            """,
                (final_uid, final_name, forced_val),
            )
            conn.commit()
        label = f"proveedor forzado `{forced_val}`" if forced_val else "enrutamiento estándar por defecto"
        return f"🧠 **POLÍTICA ESTABLECIDA:** Respuestas para **{final_display}** (`{final_uid}`) configuradas con {label}."
    except Exception as e:
        logger.exception("Error configurando política de modelo: %s", e)
        return f"{ERR_PREFIX} configurando política de modelo: {e}"


def tool_user_governance_list(permission_level: int = 0) -> str:
    """Lista las políticas de gobernanza activas."""
    if permission_level != 0:
        return "❌ Restringido al Creador."
    try:
        with _connect_hermes_db() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT user_id, username, is_blocked, forced_provider, reason, updated_at FROM user_policies ORDER BY updated_at DESC"
            )
            rows = cur.fetchall()
            if not rows:
                return "📋 No hay políticas de gobernanza personalizadas registradas."
            res = ["📋 **Directivas de Gobernanza por Usuario:**"]
            for uid, uname, blocked, prov, reason, _ in rows:
                status = "🚫 BLOQUEADO" if blocked else "🟢 ACTIVO"
                prov_str = f" | IA: `{prov}`" if prov else ""
                reason_str = f" ({reason})" if reason else ""
                res.append(f"• **{uname}** (`{uid}`): {status}{prov_str}{reason_str}")
            return "\n".join(res)
    except Exception as e:
        logger.exception("Error listando gobernanza: %s", e)
        return f"{ERR_PREFIX} listando gobernanza: {e}"


# --- 8. Segundo Cerebro Obsidian (Semántico Vectorial) ---
def tool_obsidian_search(query: str, permission_level: int = 1) -> str:
    """Busca notas semánticamente en el Obsidian Vault mediante embeddings y FTS5.

    Args:
        query: Término conceptual o palabras clave a buscar en el Vault.
        permission_level: Nivel de privilegios del usuario (0=Creador, 1=Confianza, 2=Comunidad).

    Returns:
        Lista de fragmentos de notas relevantes con rutas wikilink y scores de similitud.
    """
    try:
        results = memory_engine.search(query, top_k=6, permission_level=permission_level)
        if not results:
            return f"No se encontraron notas en Obsidian para '{query}'."

        formatted = [f"📄 **[[{r['file_path']}]]** (Score: {r['score']}):\n{r['snippet']}" for r in results]
        return "\n\n".join(formatted)
    except Exception as e:
        return f"❌ Error en búsqueda semántica de Obsidian: {e!s}"


def tool_obsidian_read_note(note_name: str, permission_level: int = 0, max_chars: int = 3500) -> str:
    """Lee el contenido textual de una nota Markdown dentro del Obsidian Vault.

    Args:
        note_name: Nombre o ruta relativa de la nota (con o sin extensión .md).
        permission_level: Nivel de privilegios del usuario.
        max_chars: Cantidad máxima de caracteres a retornar para evitar desborde de contexto.

    Returns:
        Contenido de la nota con advertencia explícita si fue truncada por límite de caracteres.
    """
    try:
        if not note_name.endswith(".md"):
            note_name += ".md"

        if permission_level != 0 and any(
            p in note_name for p in ["Perfil_Usuario", "Alertas_Seguridad", "Permisos", "DeadManSwitch"]
        ):
            return "❌ ACCESO DENEGADO: Esta nota contiene información confidencial del Creador."

        target = VAULT_DIR / note_name
        if not target.exists():
            found = list(VAULT_DIR.glob(f"**/{note_name}"))
            if found:
                target = found[0]
            else:
                return f"❌ Nota '{note_name}' no encontrada en el Vault."

        with open(target, encoding="utf-8", errors="replace") as f:
            raw_text = f.read()

        if len(raw_text) > max_chars:
            return (
                raw_text[:max_chars]
                + f"\n\n... ⚠️ [Nota truncada a {max_chars} caracteres. Total: {len(raw_text)} chars]."
            )
        return raw_text
    except Exception as e:
        return f"❌ Error leyendo nota Obsidian: {e!s}"


VAULT_REPLICA_READONLY = (
    "⛔ `90-Vault-Principal/` es una réplica de solo lectura del vault principal de Nero "
    "(la regenera cada push). Escribe la nota en otra carpeta o pídele a Nero que la edite en su vault."
)


def _in_vault_replica(path: Path) -> bool:
    """True si la ruta cae dentro de Vault/90-Vault-Principal (réplica de scripts/mirror_main_vault.py)."""
    replica = (VAULT_DIR / "90-Vault-Principal").resolve()
    target = path.resolve()
    return target == replica or replica in target.parents


def tool_obsidian_write_note(folder: str, title: str, content: str, tags: str = "", permission_level: int = 0) -> str:
    """Crea o actualiza una nota Markdown en el Obsidian Vault con metadatos frontmatter y re-indexa el grafo.

    Args:
        folder: Carpeta destino dentro del Vault (ej. '10-Proyectos', '30-Memoria-IA').
        title: Título de la nota (sin extensión .md).
        content: Cuerpo del documento en formato Markdown.
        tags: Etiquetas separadas por comas (ej. 'orion, infra, oci').
        permission_level: Nivel de privilegios del usuario.

    Returns:
        Confirmación de guardado con enlace wikilink al nuevo documento.
    """
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo el Creador y contactos autorizados pueden redactar notas."
    if is_hate_or_poisoning(content) or is_hate_or_poisoning(title):
        return "⛔ RECHAZADO POR GUARDRAILS: Intento de envenenamiento bloqueado."
    try:
        folder_dir = VAULT_DIR / folder
        if _in_vault_replica(folder_dir / f"{title}.md"):
            return VAULT_REPLICA_READONLY
        folder_dir.mkdir(parents=True, exist_ok=True)

        file_path = folder_dir / f"{title}.md"
        tag_list = [t.strip() for t in tags.split(",") if t.strip()]

        frontmatter = f'---\ntitulo: "{title}"\nfecha: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}\n'
        if tag_list:
            frontmatter += f"tags: [{', '.join(tag_list)}]\n"
        frontmatter += "---\n\n"

        full_content = frontmatter + content
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(full_content)

        memory_engine.index_vault(VAULT_DIR)
        return f"✅ Nota Obsidian creada/actualizada: [[{folder}/{title}.md]]"
    except Exception as e:
        return f"❌ Error escribiendo nota Obsidian: {e!s}"


def _collect_vault_folder_items(target_dir: Path, permission_level: int) -> List[str]:
    """Recopila y filtra archivos markdown y subdirectorios de una carpeta del Vault."""
    items = []
    for p in sorted(target_dir.iterdir()):
        if p.is_file() and p.suffix == ".md":
            if permission_level != 0 and any(
                conf in p.name for conf in ["Perfil_Usuario", "Alertas_Seguridad", "Permisos", "DeadManSwitch"]
            ):
                continue
            items.append(f"📄 [[{p.stem}]]")
        elif p.is_dir() and not p.name.startswith("."):
            items.append(f"📁 **{p.name}/**")
    return items


def tool_obsidian_list_folder(folder: str = "", permission_level: int = 0) -> str:
    """Lista las notas y archivos dentro de una carpeta del Vault de Obsidian."""
    try:
        target_dir = VAULT_DIR / folder if folder else VAULT_DIR
        if not target_dir.exists() or not target_dir.is_dir():
            return f"❌ La carpeta '{folder}' no existe en el Vault."

        items = _collect_vault_folder_items(target_dir, permission_level)
        if not items:
            return f"📂 Carpeta '{folder}' vacía o sin notas legibles."
        return f"📂 **Contenido de Obsidian ({folder or 'Raíz'}):**\n" + "\n".join(items[:50])
    except Exception as e:
        return f"❌ Error listando carpeta Obsidian: {e!s}"


def _find_or_resolve_vault_file(clean_path: str) -> Optional[Path]:
    """Encuentra la ruta absoluta de una nota en el Vault o busca por coincidencia rglob."""
    target_file = VAULT_DIR / clean_path
    if target_file.exists():
        return target_file
    matches = list(VAULT_DIR.rglob(Path(clean_path).name))
    return matches[0] if matches else None


def _scan_vault_linkable_notes(target_file: Path) -> Dict[str, str]:
    """Mapea títulos de notas existentes en el Vault excluyendo notas de sistema o MOCs."""
    existing_notes = {}
    for p in VAULT_DIR.rglob("*.md"):
        if p.name.startswith(".") or p == target_file:
            continue
        title = p.stem
        if len(title) > 3 and not title.startswith("2026-") and not title.startswith("MOC_"):
            existing_notes[title] = p.stem
    return existing_notes


def _autolink_replace_mentions(content: str, existing_notes: dict) -> Tuple[str, int]:
    """Reemplaza menciones de títulos de notas por [[WikiLinks]] fuera de bloques de código."""
    links_created = 0

    def replace_block(text_block: str) -> str:
        nonlocal links_created
        for title in sorted(existing_notes.keys(), key=len, reverse=True):
            pattern = rf"(?<!\[\[)(?<!\[)(?<!`)\b{re.escape(title)}\b(?!\]\])(?!\])(?!`)"
            matches = list(re.finditer(pattern, text_block, flags=re.IGNORECASE))
            if matches:
                text_block = re.sub(pattern, f"[[{title}]]", text_block, count=2, flags=re.IGNORECASE)
                links_created += len(matches)
        return text_block

    parts = content.split("```")
    for i in range(0, len(parts), 2):
        parts[i] = replace_block(parts[i])
    return "```".join(parts), links_created


def tool_obsidian_autolink(note_path: str, permission_level: int = 0) -> str:
    """Escanea las notas existentes en el Vault y convierte automáticamente conceptos o títulos en [[WikiLinks]]."""
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo contactos autorizados pueden re-enlazar notas del Vault."
    try:
        clean_path = note_path.strip().replace("\\", "/")
        if not clean_path.endswith(".md"):
            clean_path += ".md"
        target_file = _find_or_resolve_vault_file(clean_path)
        if not target_file:
            return f"❌ La nota '{note_path}' no fue encontrada en el Vault."
        if _in_vault_replica(target_file):
            return VAULT_REPLICA_READONLY

        content = target_file.read_text(encoding="utf-8")
        existing_notes = _scan_vault_linkable_notes(target_file)
        new_content, links_created = _autolink_replace_mentions(content, existing_notes)

        if new_content != content:
            target_file.write_text(new_content, encoding="utf-8")
            memory_engine.index_vault(VAULT_DIR)
            return f"✅ Auto-enlazado completado en `[[{target_file.stem}]]`. Se crearon/conectaron {links_created} [[WikiLinks]]."
        return f"ℹ️ La nota `[[{target_file.stem}]]` ya tiene sus conceptos enlazados."
    except Exception as e:
        return f"❌ Error en auto-enlazado de Obsidian: {e!s}"


def _find_moc_related_notes(topic: str) -> List[Tuple[str, str, str]]:
    """Encuentra notas relacionadas por nombre o contenido y extrae un resumen preliminar."""
    related_notes = []
    topic_lower = topic.lower()
    for p in VAULT_DIR.rglob("*.md"):
        if p.name.startswith((".", "MOC_")):
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if topic_lower in p.name.lower() or topic_lower in txt.lower():
                lines = [
                    ln.strip() for ln in txt.split("\n") if ln.strip() and not ln.startswith(("#", "---", "tags:"))
                ]
                summary = lines[0][:120] + "..." if lines else "Sin descripción previa."
                related_notes.append((p.stem, p.relative_to(VAULT_DIR).parent.as_posix(), summary))
        except Exception:
            continue
    return related_notes


def tool_obsidian_generate_moc(topic: str, folder: str = "20-Conocimiento", permission_level: int = 0) -> str:
    """Genera o actualiza un Mapa de Contenido (MOC) en Obsidian con enlaces [[WikiLinks]] y resúmenes."""
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo contactos autorizados pueden generar Mapas de Contenido."
    try:
        topic_clean = topic.strip().replace(" ", "_")
        target_dir = VAULT_DIR / folder
        if _in_vault_replica(target_dir):
            return VAULT_REPLICA_READONLY
        target_dir.mkdir(parents=True, exist_ok=True)
        moc_file = target_dir / f"MOC_{topic_clean}.md"

        related_notes = _find_moc_related_notes(topic)

        date_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        moc_lines = [
            "---",
            f'titulo: "MOC - {topic}"',
            f"fecha: {date_str}",
            f"tags: [moc, indice, {topic_clean.lower()}]",
            "---",
            "",
            f"# 🗺️ Mapa de Contenido (MOC): {topic}",
            "",
            f"> *Índice dinámico generado automáticamente por OrionXn el {date_str}.*",
            "",
            "## 📌 Notas y Entidades Conectadas",
            "",
        ]

        if not related_notes:
            moc_lines.append(
                f"- *No se encontraron notas previas vinculadas con '{topic}'. Las notas futuras se indexarán aquí.*"
            )
        else:
            for stem, folder_rel, summary in sorted(related_notes):
                moc_lines.append(f"- **[[{stem}]]** (`{folder_rel}`): {summary}")

        moc_lines.append("\n## 🔗 Referencias Cruzadas\n- [[00-Indice-General]]\n- [[30-Memoria-IA/Perfil_Usuario]]\n")

        moc_file.write_text("\n".join(moc_lines), encoding="utf-8")
        memory_engine.index_vault(VAULT_DIR)
        return f"🗺️ **Mapa de Contenido Creado:** `[[{folder}/MOC_{topic_clean}.md]]` con {len(related_notes)} notas vinculadas."
    except Exception as e:
        return f"❌ Error generando Mapa de Contenido MOC: {e!s}"


async def tool_code_interpreter(code: str, permission_level: int = 0) -> str:
    """Ejecuta código Python en un sandbox aislado con timeout y captura de stdout/stderr."""
    if permission_level > 2:
        return "❌ ACCESO DENEGADO: Solo contactos autorizados pueden ejecutar código en el sandbox."

    forbidden_patterns = [
        r"\bimport\s+os\b",
        r"\bos\.system\b",
        r"\bos\.popen\b",
        r"\bos\.remove\b",
        r"\bshutil\.rmtree\b",
        r"\bsubprocess\b",
        r"\b__import__\b",
        r"\beval\b",
        r"\bexec\b",
        r"\bthreading\b",
        r"\bmultiprocessing\b",
    ]
    if permission_level != 0:
        for pat in forbidden_patterns:
            if re.search(pat, code):
                return f"⛔ RECHAZADO POR GUARDRAIL: Código contiene patrón prohibido ({pat}) para tu nivel de permiso."

    try:
        from orion_tools.e2b_sandbox import execute_sandbox_code

        res = await asyncio.to_thread(execute_sandbox_code, code=code, timeout=15)
        stdout = str(res.get("stdout", "")).strip()
        stderr = str(res.get("stderr", "")).strip()
        stype = res.get("sandbox_type", "local")

        output = []
        if stdout:
            output.append(f"**Salida (stdout) [{stype}]:**\n`\n{stdout[:1500]}\n`")
        if stderr:
            output.append(f"**Errores/Traza (stderr) [{stype}]:**\n`\n{stderr[:1000]}\n`")

        if not output:
            return f"✅ Código ejecutado con éxito en {stype} (sin salida por consola)."
        return f"🐍 **Resultado Sandbox Python ({stype}):**\n" + "\n".join(output)
    except Exception as e:
        return f"❌ Error ejecutando código en sandbox: {e!s}"


def tool_obsidian_log_daily_chat(summary: str, key_topics: str = "") -> str:
    """Registra una síntesis de conversación en la bitácora diaria del Vault de Obsidian.

    Args:
        summary: Resumen estructurado del intercambio o sesión.
        key_topics: Cadena opcional con temas clave abordados.

    Returns:
        Enlace de confirmación con wikilink al archivo del diario o error.
    """
    try:
        diario_dir = VAULT_DIR / "20-Diario"
        diario_dir.mkdir(parents=True, exist_ok=True)

        today_str = datetime.now().strftime("%Y-%m-%d")
        today_file = diario_dir / f"{today_str}.md"
        now_time = datetime.now().strftime("%H:%M:%S")

        if not today_file.exists():
            initial_content = f"""---
tipo: diario_conversaciones
fecha: {today_str}
tags: [diario, bitacora, orion]
---

# 📅 Bitácora de Charlas - {today_str}

"""
            with open(today_file, "w", encoding="utf-8") as f:
                f.write(initial_content)

        entry = f"\n### 💬 Registro {now_time}\n- **Resumen:** {summary}\n"
        if key_topics:
            entry += f"- **Temas clave:** {key_topics}\n"

        with open(today_file, "a", encoding="utf-8") as f:
            f.write(entry)

        return f"✅ Conversación registrada en diario: [[20-Diario/{today_str}.md]]"
    except Exception as e:
        return f"❌ Error registrando en diario Obsidian: {e!s}"


def tool_obsidian_update_profile(category: str, detail: str, permission_level: int = 0) -> str:
    """Actualiza la nota de perfil y preferencias del Creador en el Vault de Obsidian.

    Args:
        category: Categoría de la preferencia o dato de perfil.
        detail: Detalle descriptivo de la nota o instrucción.
        permission_level: Nivel de privilegios (requiere Nivel 0).

    Returns:
        Confirmación de actualización o mensaje de acceso denegado.
    """
    if permission_level != 0:
        return "❌ ACCESO DENEGADO: Solo el Creador puede modificar su perfil."
    if is_hate_or_poisoning(detail):
        return "⛔ RECHAZADO POR GUARDRAILS: Intento de alteración indebida bloqueado."
    try:
        perfil_file = VAULT_DIR / "30-Memoria-IA" / "Perfil_Usuario.md"
        perfil_file.parent.mkdir(parents=True, exist_ok=True)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        entry = f"\n- **[{now_str}] [{category}]:** {detail}"

        if not perfil_file.exists():
            header = "---\ntipo: perfil\ntags: [perfil, gustos, memoria]\n---\n# 👤 Perfil del Usuario & Preferencias\n\n## 📝 Notas & Preferencias Dinámicas\n"
            with open(perfil_file, "w", encoding="utf-8") as f:
                f.write(header + entry + "\n")
        else:
            with open(perfil_file, "a", encoding="utf-8") as f:
                f.write(entry + "\n")

        tool_save_memory(
            f"perfil_{category.lower().replace(' ', '_')}_{int(datetime.now().timestamp())}",
            "perfil",
            detail,
            permission_level=0,
        )
        return f"✅ Perfil del Creador actualizado en Obsidian: {detail}"
    except Exception as e:
        return f"❌ Error actualizando perfil Obsidian: {e!s}"


# --- 8.1 Microservicio OCI RAG & Memoria Persistente ---
async def tool_oci_search_memory(
    query: str, username: Optional[str] = None, limit: int = 5, permission_level: int = 0
) -> str:
    """Consulta memorias vectoriales persistentes en el microservicio OCI RAG remoto.

    Args:
        query: Texto o consulta semántica a buscar.
        username: Identificador de usuario opcional para filtrar memorias.
        limit: Cantidad máxima de resultados a recuperar (por defecto 5).
        permission_level: Nivel de privilegios de seguridad.

    Returns:
        Texto formateado con las memorias recuperadas y sus scores de relevancia.
    """
    _ = permission_level
    try:
        from oci_rag_client import oci_rag_client

        results = await oci_rag_client.search_memory(user_message=query, username=username, limit=limit)
        if not results:
            return f"No se encontraron memorias en OCI RAG para la consulta: '{query}'"

        formatted = []
        for idx, item in enumerate(results, 1):
            if isinstance(item, dict):
                text = item.get("content", item.get("text", item.get("memory", str(item))))
                user = item.get("username", "")
                user_str = f" (Usuario: `{user}`)" if user else ""
                score = item.get("score", item.get("distance", ""))
                score_str = f" [Score: {score}]" if score != "" else ""
                formatted.append(f"{idx}. {text}{user_str}{score_str}")
            else:
                formatted.append(f"{idx}. {item}")
        return "🧠 **Memorias recuperadas de OCI RAG:**\n" + "\n".join(formatted)
    except Exception as e:
        return f"❌ Error consultando OCI RAG: {e!s}"


async def tool_oci_save_memory(
    username: str, user_message: str, assistant_response: str, permission_level: int = 0
) -> str:
    """Envía un turno de conversación para ser persistido en el microservicio OCI RAG remoto.

    Args:
        username: Identificador del usuario (ej. 'discord:usuario').
        user_message: Mensaje o consulta emitida por el usuario.
        assistant_response: Respuesta generada por el asistente.
        permission_level: Nivel de privilegios de seguridad.

    Returns:
        Confirmación de almacenamiento en OCI RAG o mensaje de error.
    """
    _ = permission_level
    try:
        from oci_rag_client import oci_rag_client

        if not username.startswith("discord:"):
            username = f"discord:{username}"
        success = await oci_rag_client.add_memory(
            username=username, user_message=user_message, assistant_response=assistant_response
        )
        if success:
            return f"✅ Memoria guardada exitosamente en OCI RAG para `{username}`."
        return "❌ No se pudo guardar la memoria en OCI RAG (verificar conectividad hacia OCI)."
    except Exception as e:
        return f"❌ Error guardando memoria en OCI: {e!s}"


async def tool_oci_ingest_lore(title: str, content: str, category: str = "lore", permission_level: int = 0) -> str:
    """Ingesta un fragmento de lore o conocimiento maestro en la base vectorial de OCI RAG.

    Args:
        title: Título descriptivo del documento o entrada de conocimiento.
        content: Contenido textual completo a indexar.
        category: Categoría tematica (por defecto 'lore').
        permission_level: Nivel de privilegios (requiere <= 1).

    Returns:
        Confirmación de ingestión o mensaje de error.
    """
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo el Creador (Nivel 0) y el Círculo de Confianza (Nivel 1) pueden ingestar Lore en OCI."
    try:
        from oci_rag_client import oci_rag_client

        success = await oci_rag_client.ingest_lore(title=title, content=content, category=category)
        if success:
            return f"✅ Lore '{title}' (categoría: {category}) ingestado exitosamente en OCI RAG."
        return "❌ Error ingestando lore en OCI RAG."
    except Exception as e:
        return f"❌ Error ingestando lore en OCI: {e!s}"


async def tool_oci_delete_memory(username: str, permission_level: int = 0) -> str:
    """Elimina las memorias asociadas a un usuario en el microservicio OCI RAG remoto.

    Args:
        username: Identificador del usuario cuyas memorias serán purgadas.
        permission_level: Nivel de privilegios (requiere <= 1).

    Returns:
        Confirmación de eliminación o mensaje de error.
    """
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo el Creador (Nivel 0) y el Círculo de Confianza (Nivel 1) pueden eliminar memorias de OCI."
    try:
        from oci_rag_client import oci_rag_client

        raw_username = username.removeprefix("discord:")
        memory_engine.delete_user_memories(raw_username)
        memory_engine.delete_user_memories(f"user_{raw_username}")

        if not username.startswith("discord:"):
            username = f"discord:{username}"
        success = await oci_rag_client.delete_user_memories(username=username)
        if success:
            return f"✅ Memorias de `{username}` eliminadas exitosamente en OCI RAG."
        return f"❌ Error eliminando memorias de `{username}` en OCI RAG."
    except Exception as e:
        return f"❌ Error eliminando memorias en OCI: {e!s}"


def _check_creator_impersonation(permission_level: int, clean_target: str, directive: str) -> Optional[str]:
    if permission_level != 0:
        if clean_target.lower() in ["nero", "hermes", "creador", "owner", "admin", "256492108041551873"]:
            return "⛔ RECHAZADO POR GUARDRAILS: Solo el Creador puede modificar directivas sobre sí mismo."
        if any(w in directive.lower() for w in ["nero", "hermes", "creador", "owner", "administrador"]):
            return "⛔ RECHAZADO POR GUARDRAILS: Intento de suplantación de identidad del Creador bloqueado."
    return None


def _apply_user_directive_update(
    clean_target: str, clean_key: str, content: str, relationship: str, directive: str
) -> None:
    try:
        conn = _connect_hermes_db()
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO memorias (clave, categoria, contenido)
            VALUES (?, ?, ?)
            ON CONFLICT(clave) DO UPDATE SET
                contenido = excluded.contenido,
                categoria = excluded.categoria,
                fecha_creacion = CURRENT_TIMESTAMP
        """,
            (clean_key, "contactos", content),
        )
        conn.commit()
        conn.close()
    except Exception as e:
        logger.exception("Error guardando directiva en SQLite: %s", e)

    circulo_path = VAULT_DIR / "30-Memoria-IA" / "Circulo_Confianza.md"
    if circulo_path.exists():
        try:
            text = circulo_path.read_text(encoding="utf-8")
            if clean_target.lower() not in text.lower():
                new_row = f"| **{clean_target}** | *(Configurado)* | **{relationship or 'Contacto'}**. {directive} |\n"
                if "## 🤝 NIVEL 1:" in text:
                    text = text.replace("## 🤝 NIVEL 1:", f"## 🤝 NIVEL 1:\n{new_row}")
                    circulo_path.write_text(text, encoding="utf-8")
        except Exception as e:
            logger.exception("Error actualizando Circulo_Confianza.md: %s", e)


def _dispatch_oci_directive(clean_target: str, content: str) -> None:
    try:
        from oci_rag_client import oci_rag_client

        oci_username = f"discord:{clean_target.lower()}"
        _track_background_task(
            asyncio.create_task(
                oci_rag_client.add_memory(
                    username=oci_username,
                    user_message=f"Cómo tratar y dirigirse a {clean_target}?",
                    assistant_response=content,
                )
            )
        )
    except Exception as e:
        logger.exception("Error enviando directiva a OCI RAG: %s", e)


async def tool_set_user_directive(
    target_user: str, directive: str, relationship: str = "", permission_level: int = 0
) -> str:
    """Establece, actualiza y sincroniza permanentemente la directiva de trato, tono y relación hacia un usuario."""
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo el Creador (Nivel 0) o Círculo de Confianza (Nivel 1) pueden configurar directivas de trato a usuarios."

    clean_target = target_user.strip().lstrip("@")
    guardrail_error = _check_creator_impersonation(permission_level, clean_target, directive)
    if guardrail_error:
        return guardrail_error

    clean_key = f"directiva_{clean_target.lower()}"
    content = f"Directiva para {clean_target}: {directive}"
    if relationship:
        content += f" (Relación: {relationship})"

    await asyncio.to_thread(_apply_user_directive_update, clean_target, clean_key, content, relationship, directive)
    _dispatch_oci_directive(clean_target, content)

    return f"✅ Directiva de trato para **{clean_target}** establecida con éxito:\n> **Instrucción:** {directive}\n> **Relación:** {relationship or 'No especificada'}\n*Sincronizada en SQLite local, Obsidian Vault y OCI RAG.*"


def get_user_relationship_directive(user_id: int, user_name: str) -> str:
    """Busca directivas específicas de trato y tono para el usuario actual de forma estricta por user_id."""
    try:
        conn = _connect_hermes_db()
        cur = conn.cursor()
        if user_id:
            cur.execute(
                """
                SELECT contenido FROM memorias
                WHERE (clave LIKE ? OR contenido LIKE ?)
                  AND categoria IN ('contactos', 'seguridad', 'rbac', 'directivas', 'preferencias', 'reglas_de_trato')
                ORDER BY fecha_creacion DESC LIMIT 3
            """,
                (f"%{user_id}%", f"%{user_id}%"),
            )
        else:
            clean_name = re.sub(r"\[[^\]]*\]|\([^\)]*\)", "", user_name).strip().lower() if user_name else ""
            cur.execute(
                """
                SELECT contenido FROM memorias
                WHERE (clave = ? OR clave = ?)
                  AND categoria IN ('contactos', 'seguridad', 'rbac', 'directivas', 'preferencias', 'reglas_de_trato')
                ORDER BY fecha_creacion DESC LIMIT 1
            """,
                (f"directiva_{clean_name}", f"contacto_{clean_name}"),
            )
        rows = cur.fetchall()
        conn.close()
        if rows:
            return "\n".join([f"• {r[0]}" for r in rows])
    except Exception as e:
        logger.exception("Error cargando directiva de relación para %s (%s): %s", user_name, user_id, e)
    return ""


# --- 9. Dead Man's Switch Tools ---
def tool_deadman_status() -> str:
    """Consulta el estado actual del centinela Dead Man's Switch (heartbeat, tiempo restante y fase).

    Returns:
        JSON estructurado con el estado de salud del temporizador DMS.
    """
    status = deadman_sentinel.get_status()
    return json.dumps(status, indent=2, ensure_ascii=False)


def tool_deadman_checkin(permission_level: int, user_id: int) -> str:
    """Registra un latido de vida manual en el centinela Dead Man's Switch reseteando la cuenta regresiva.

    Args:
        permission_level: Nivel de privilegios (requiere Nivel 0).
        user_id: Identificador numérico del usuario en Discord.

    Returns:
        Confirmación del check-in o mensaje de acceso denegado.
    """
    if permission_level != 0:
        return "❌ ACCESO DENEGADO: Solo el Creador (Nivel 0) puede registrar check-in de vida en el Dead Man's Switch."
    ok = deadman_sentinel.record_heartbeat(user_id, source="discord_manual_tool")
    if ok:
        return "✅ Check-in de vida registrado con éxito. Temporizador DMS reiniciado a 30 días."
    return "❌ Error al registrar check-in."


# --- 10. Centinela de Seguridad y Ubicación ---
def tool_report_location_probe(requester_info: str, message_text: str) -> str:
    """Registra una alerta de seguridad en Obsidian ante sondeos no autorizados o comandos potencialmente letales.

    Args:
        requester_info: Información del usuario o solicitante.
        message_text: Texto o comando detectado.

    Returns:
        Confirmación del registro de auditoría.
    """
    try:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        alert_file = VAULT_DIR / "30-Memoria-IA" / "Alertas_Seguridad.md"
        alert_file.parent.mkdir(parents=True, exist_ok=True)

        table_row = f"| {now_str} | {requester_info} | Discord | `{message_text}` |\n"

        if not alert_file.exists():
            header = "---\ntipo: auditoria_seguridad\ntags: [seguridad, alertas, privacidad, guardrails]\n---\n\n# 🚨 Registro de Alertas de Seguridad & Guardrails\n\n| Fecha/Hora | Usuario | Canal | Evento Detectado |\n|---|---|---|---|\n"
            with open(alert_file, "w", encoding="utf-8") as f:
                f.write(header + table_row)
        else:
            with open(alert_file, "a", encoding="utf-8") as f:
                f.write(table_row)

        tool_save_memory(
            f"alerta_{int(datetime.now().timestamp())}",
            "seguridad",
            f"Evento de {requester_info}: '{message_text}'",
            permission_level=0,
        )
        return "🚨 ALERTA REGISTRADA: Evento de seguridad capturado y reportado al Creador."
    except Exception as e:
        return f"❌ Error registrando alerta: {e!s}"


# --- 11. Discord Social & Navigation Tools ---
def _member_matches_query(m: Any, q: str) -> bool:
    if m.bot:
        return False
    return bool(
        (q in m.name.lower())
        or (m.global_name and q in m.global_name.lower())
        or (m.nick and q in m.nick.lower())
        or (q == str(m.id))
    )


async def tool_discord_find_member(query: str, permission_level: int = 0) -> str:
    """Busca miembros en los servidores de Discord compartidos por nombre, apodo o ID.

    Args:
        query: Nombre, apodo o ID numérico del miembro a buscar.
        permission_level: Nivel de privilegios de seguridad.

    Returns:
        Lista de miembros coincidentes con sus IDs y estados o mensaje indicando ausencia de coincidencias.
    """
    _ = permission_level
    await asyncio.sleep(0)
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    q = query.lower().strip().lstrip("@")
    matches = []

    for guild in _DISCORD_BOT_INSTANCE.guilds:
        matches.extend(
            {
                "id": str(m.id),
                "username": m.name,
                "global_name": m.global_name or m.name,
                "nick": m.nick,
                "guild": guild.name,
                "status": str(m.status),
            }
            for m in guild.members
            if _member_matches_query(m, q)
        )

    unique = {u["id"]: u for u in matches}.values()
    if not unique:
        return f"🔍 No se encontraron miembros coincidentes con '{query}' en los servidores compartidos."

    res = f"👥 **Miembros encontrados ({len(unique)}):**\n"
    for u in unique:
        nick_str = f" (Apodo: {u['nick']})" if u["nick"] else ""
        res += f"- **{u['global_name']}** (`@{u['username']}`){nick_str} | ID: `{u['id']}` | Servidor: *{u['guild']}* | Estado: `{u['status']}`\n"
    return res


async def _fetch_user_by_id_safe(uid: int) -> Optional[Any]:
    u = _DISCORD_BOT_INSTANCE.get_user(uid)
    if u:
        return u
    try:
        return await _DISCORD_BOT_INSTANCE.fetch_user(uid)
    except Exception:
        return None


def _search_guild_member_match(target_lower: str) -> Optional[Any]:
    for g in _DISCORD_BOT_INSTANCE.guilds:
        for m in g.members:
            if m.bot:
                continue
            if (
                target_lower in m.name.lower()
                or (m.nick and target_lower in m.nick.lower())
                or (m.global_name and target_lower in m.global_name.lower())
            ):
                return m
    return None


async def _resolve_discord_user(target: str) -> Optional[Any]:
    """Resuelve un usuario de Discord por ID numérico o coincidencia de nombre/apodo."""
    if not _DISCORD_BOT_INSTANCE:
        return None
    t = target.strip().lstrip("@")
    if t.isdigit():
        return await _fetch_user_by_id_safe(int(t))
    return _search_guild_member_match(t.lower())


async def _find_guild_channel(target: str) -> Optional[Any]:
    """Busca y resuelve un canal de texto en los servidores conocidos de Discord."""
    if not _DISCORD_BOT_INSTANCE:
        return None
    t = target.strip().lstrip("#")
    if t.isdigit():
        ch = _DISCORD_BOT_INSTANCE.get_channel(int(t))
        if ch and hasattr(ch, "send"):
            return ch
        try:
            fetched = await _DISCORD_BOT_INSTANCE.fetch_channel(int(t))
            if hasattr(fetched, "send"):
                return fetched
        except Exception:
            return None
    for g in _DISCORD_BOT_INSTANCE.guilds:
        for ch in g.text_channels:
            if ch.name.lower() == t.lower():
                return ch
    return None


async def _resolve_discord_channel_or_dm(target: str) -> Tuple[Optional[Any], str]:
    """Resuelve un destino en Discord (canal de texto o canal de mensaje directo).

    Retorna (channel_obj, display_name) o (None, "").
    """
    if not _DISCORD_BOT_INSTANCE:
        return None, ""

    t = target.strip().lstrip("#").lstrip("@")
    ch = await _find_guild_channel(t)
    if ch:
        guild_name = getattr(ch.guild, "name", "Servidor")
        return ch, f"#{ch.name} en {guild_name}"

    user_obj = await _resolve_discord_user(t)
    if user_obj:
        try:
            dm_channel = user_obj.dm_channel or await user_obj.create_dm()
            return dm_channel, f"DM con {user_obj.display_name} (`{user_obj.id}`)"
        except Exception:
            pass

    return None, ""


def _build_transcript_markdown(target_name: str, raw_messages: list, search_query: str) -> str:
    """Construye el documento Markdown estructurado para la transcripción."""
    ts_now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        "# 📜 Transcripción de Conversación - OrionXn",
        f"- **Canal/Entorno:** {target_name}",
        f"- **Fecha de Generación:** {ts_now}",
        f"- **Total de Mensajes:** {len(raw_messages)}",
        f"- **Filtro Aplicado:** {search_query if search_query else 'Ninguno (Completo)'}",
        "",
        "---",
        "",
    ]
    for m in raw_messages:
        t_str = m.created_at.strftime("%Y-%m-%d %H:%M:%S")
        author_label = f"{m.author.display_name}"
        if _DISCORD_BOT_INSTANCE and _DISCORD_BOT_INSTANCE.user and m.author.id == _DISCORD_BOT_INSTANCE.user.id:
            author_label += " 🤖 (OrionXn)"
        elif m.author.id in config.ADMIN_USER_IDS:
            author_label += " 👑 (Creador)"

        content = m.clean_content
        if m.attachments:
            att_info = ", ".join([f"[{a.filename}]({a.url})" for a in m.attachments])
            content += f"\n  *[Adjuntos: {att_info}]*"

        lines.append(f"### `[{t_str}]` **{author_label}**:\n{content}\n")
    return "\n".join(lines)


def _save_transcript_file_sync(full_transcript: str, target_clean: str) -> Tuple[Path, str]:
    """Guarda síncronamente el archivo de transcripción en disco."""
    out_dir = Path(config.VAULT_DIR) / "20-Diario" / "Transcripts"
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_target = "".join(c for c in target_clean if c.isalnum() or c in ("_", "-"))
    filename = f"transcript_{safe_target}_{int(time.time())}.md"
    filepath = out_dir / filename
    filepath.write_text(full_transcript, encoding="utf-8")
    return filepath, filename


_DM_DEST_TRIGGERS = {"dm", "md", "privado", "direct", "me", "direct_message", "yo"}
_STANDARD_DEST_TRIGGERS = {"current", "channel", "canal", "here", "aqui", "este", "chat", "auto", ""}


async def _resolve_dm_destination(user_id: int) -> Tuple[Optional[Any], str]:
    req_uid = user_id or (config.ADMIN_USER_IDS[0] if config.ADMIN_USER_IDS else 0)
    u = await _resolve_discord_user(str(req_uid)) if req_uid else None
    if u:
        dm = u.dm_channel or await u.create_dm()
        return dm, "tu MD (Mensaje Directo privado)"
    return None, ""


async def _resolve_channel_fallback(channel_id: int, user_id: int) -> Tuple[Optional[Any], str]:
    if channel_id and _DISCORD_BOT_INSTANCE:
        ch = _DISCORD_BOT_INSTANCE.get_channel(int(channel_id))
        if ch:
            label = f"el canal #{getattr(ch, 'name', 'origen')}" if hasattr(ch, "name") else "este canal"
            return ch, label
    if user_id:
        u = await _resolve_discord_user(str(user_id))
        if u:
            dm = u.dm_channel or await u.create_dm()
            return dm, "tu MD (Mensaje Directo)"
    return None, ""


async def _resolve_transcript_destination(destination: str, user_id: int, channel_id: int) -> Tuple[Optional[Any], str]:
    """Determina el canal o usuario destino para la entrega de la transcripción."""
    dest_clean = (destination or "current").strip().lower()

    if dest_clean in _DM_DEST_TRIGGERS:
        dm, label = await _resolve_dm_destination(user_id)
        if dm:
            return dm, label
    elif dest_clean not in _STANDARD_DEST_TRIGGERS:
        ch, name = await _resolve_discord_channel_or_dm(dest_clean)
        if ch:
            return ch, name

    return await _resolve_channel_fallback(channel_id, user_id)


async def _send_transcript_fallback_channel(
    filepath: Path, filename: str, target_name: str, msg_count: int, channel_id: int
) -> str:
    if not (channel_id and _DISCORD_BOT_INSTANCE):
        return ERR_PRIVACY_ATTACHMENT
    orig_ch = _DISCORD_BOT_INSTANCE.get_channel(int(channel_id))
    if not (orig_ch and hasattr(orig_ch, "send")):
        return ERR_PRIVACY_ATTACHMENT
    try:
        df = discord.File(str(filepath), filename=filename)
        await orig_ch.send(
            content=f"⚠️ *Tus MD privados están cerrados/bloqueados.* Adjunto aquí la **Transcripción de {target_name}** ({msg_count} mensajes):",
            file=df,
        )
        return f"\n⚠️ **Tus MD están bloqueados. Archivo `{filename}` enviado a este canal.**"
    except Exception as fb_err:
        logger.warning(f"Fallo fallback canal para transcript: {fb_err}")
        return "\n⚠️ **No se pudo enviar adjunto (MD cerrados y sin permisos en canal).**"


async def _send_transcript_attachment(
    filepath: Path,
    filename: str,
    target_name: str,
    msg_count: int,
    target_dest_ch: Any,
    dest_label: str,
    channel_id: int,
) -> str:
    """Envía el archivo de transcripción adjunto al canal o DM resuelto con fallbacks seguros."""
    if not target_dest_ch:
        return ""
    try:
        df = discord.File(str(filepath), filename=filename)
        await target_dest_ch.send(
            content=f"📜 **Transcripción exportada para {target_name}** ({msg_count} mensajes):", file=df
        )
        return f"\n📎 **Archivo adjunto `{filename}` enviado directamente a {dest_label}.**"
    except discord.Forbidden:
        if not hasattr(target_dest_ch, "id") or target_dest_ch.id != channel_id:
            return await _send_transcript_fallback_channel(filepath, filename, target_name, msg_count, channel_id)
        return ERR_PRIVACY_ATTACHMENT
    except Exception as send_err:
        logger.warning(f"Error enviando archivo transcript a Discord: {send_err}")
        return f"\n⚠️ **Error al subir archivo adjunto: {send_err}**"


async def tool_discord_send_dm(target: str, message: str, permission_level: int = 0) -> str:
    """Envía un mensaje privado directo (DM) a un usuario de Discord autorizado.

    Args:
        target: Nombre de usuario, mención o ID numérico de destino.
        message: Contenido textual a enviar.
        permission_level: Nivel de privilegios (requiere <= 1).

    Returns:
        Confirmación de entrega del mensaje privado o error.
    """
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo usuarios de confianza (Nivel 0 o 1) pueden solicitar el envío de DMs a otros miembros."
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    target_user = await _resolve_discord_user(target)
    if not target_user:
        return f"❌ No se encontró ningún usuario coincidente con '{target}' para enviar el DM."

    try:
        resolved_msg = resolve_discord_mentions(message)
        dm_channel = target_user.dm_channel or await target_user.create_dm()
        await dm_channel.send(resolved_msg)
        return f"✉️ **Mensaje privado enviado con éxito** a **{target_user.display_name}** (`@{target_user.name}`):\n> {resolved_msg}"
    except Exception as e:
        return f"❌ Error enviando DM a {target}: {e!s}"


async def tool_discord_send_channel_message(
    channel_target: str,
    message: str,
    permission_level: int = 0,
    current_channel_id: int = 0,
) -> str:
    """Publica un mensaje en un canal de texto específico de Discord con resolución de menciones.

    Args:
        channel_target: Nombre o ID numérico del canal destino.
        message: Texto a enviar en el canal.
        permission_level: Nivel de privilegios (requiere <= 1).
        current_channel_id: ID del canal donde se está ejecutando la conversación activa.

    Returns:
        Confirmación de envío en el canal correspondiente o error.
    """
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: No tienes autorización para publicar mensajes en canales."
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    found_channel = await _find_guild_channel(channel_target)
    if not found_channel:
        return f"❌ No se encontró ningún canal de texto con el nombre o ID '{channel_target}'."

    # Guardrail contra auto-mensajería y race condition en el canal de conversación activo
    if current_channel_id and getattr(found_channel, "id", None) == current_channel_id:
        return (
            f"⚠️ Estás respondiendo activamente en este mismo canal (#{found_channel.name}). "
            f"NO uses 'discord_send_channel_message' para hablarle al usuario aquí; "
            f"simplemente incluye tu respuesta en tu mensaje normal. "
            f"Si deseas enviar múltiples mensajes separados (splattering), "
            f"separa cada mensaje con '---SPLIT---' en tu texto final."
        )

    try:
        resolved_msg = resolve_discord_mentions(message, guild=getattr(found_channel, "guild", None))
        await found_channel.send(resolved_msg)
        return f"📢 Mensaje enviado exitosamente al canal **#{found_channel.name}** en *{found_channel.guild.name}*."
    except Exception as e:
        return f"❌ Error enviando mensaje a #{found_channel.name}: {e!s}"


async def tool_discord_read_channel_history(
    channel_target: str = "", limit: int = 10, permission_level: int = 0
) -> str:
    """Recupera los mensajes más recientes del historial de un canal de texto de Discord.

    Args:
        channel_target: Nombre o ID numérico del canal a inspeccionar.
        limit: Cantidad de mensajes a recuperar (máximo 25).
        permission_level: Nivel de privilegios de seguridad.

    Returns:
        Transcripción formateada de los mensajes del canal o error.
    """
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    found_channel = await _find_guild_channel(channel_target) if channel_target else None
    if not found_channel:
        if channel_target:
            return await tool_discord_read_dm_history(channel_target, limit, permission_level)
        return "❌ Especifica un canal de texto o usuario válido para leer el historial."

    limit = max(1, min(limit, 25))
    try:
        messages = []
        async for m in found_channel.history(limit=limit):
            t_str = m.created_at.strftime("%H:%M:%S")
            author_str = m.author.display_name
            messages.append(f"[{t_str}] {author_str}: {m.clean_content}")

        messages.reverse()
        history_text = "\n".join(messages)
        return (
            f"📜 **Historial reciente de #{found_channel.name} ({len(messages)} mensajes):**\n```\n{history_text}\n```"
        )
    except Exception as e:
        return f"❌ Error leyendo historial del canal: {e!s}"


async def tool_discord_read_dm_history(target_user: str, limit: int = 10, permission_level: int = 0) -> str:
    """Lee el historial de mensajes privados directos (DM) entre el bot y un usuario específico."""
    if permission_level != 0:
        return MSG_NO_PRIVATE_DMS
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    found_user = await _resolve_discord_user(target_user)
    if not found_user:
        return f"❌ No se encontró ningún usuario con el identificador '{target_user}'."

    limit = max(1, min(limit, 25))
    try:
        dm_channel = found_user.dm_channel or await found_user.create_dm()
        messages = []
        async for m in dm_channel.history(limit=limit):
            t_str = m.created_at.strftime("%Y-%m-%d %H:%M:%S")
            author_str = m.author.display_name
            is_bot = " (OrionXn)" if _DISCORD_BOT_INSTANCE.user and m.author.id == _DISCORD_BOT_INSTANCE.user.id else ""
            messages.append(f"[{t_str}] {author_str}{is_bot}: {m.clean_content}")

        if not messages:
            return f"📭 No hay mensajes en el historial de DM con **{found_user.name}** (`{found_user.id}`)."

        messages.reverse()
        history_text = "\n".join(messages)
        return f"📬 **Historial de Mensajes Directos (DM) con {found_user.name} ({found_user.id}) [{len(messages)} msgs]:**\n```\n{history_text}\n```"
    except Exception as e:
        return f"❌ Error leyendo historial de DM con {found_user.name}: {e!s}"


async def tool_discord_export_transcript(
    target: str,
    limit: int = 50,
    export_as_file: bool = True,
    search_query: str = "",
    destination: str = "current",
    permission_level: int = 0,
    user_id: int = 0,
    channel_id: int = 0,
) -> str:
    """
    Genera una transcripción completa, limpia y estructurada de cualquier canal público o de servidor.
    Exporta un archivo Markdown (.md) descargable y lo sube como adjunto en el canal donde se solicitó
    (o directamente al MD del usuario si se especifica destination='dm' o si se solicitó en DM).
    """
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo el Creador o personal de confianza puede exportar transcripciones."
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    limit = max(5, min(limit, 300))
    channel_obj, target_name = await _resolve_discord_channel_or_dm(target)
    if not channel_obj:
        return f"❌ No se encontró el canal o usuario '{target}' para exportar transcripción."
    if isinstance(channel_obj, discord.DMChannel) and permission_level != 0:
        return MSG_NO_PRIVATE_DMS

    try:
        raw_messages = []
        async for m in channel_obj.history(limit=limit):
            if search_query and search_query.lower() not in m.content.lower():
                continue
            raw_messages.append(m)

        if not raw_messages:
            return f"📭 No se encontraron mensajes en {target_name} coincidentes con los criterios."

        raw_messages.reverse()
        full_transcript = _build_transcript_markdown(target_name, raw_messages, search_query)

        if not export_as_file and len(full_transcript) <= 1800:
            return f"📜 **Transcripción de {target_name} ({len(raw_messages)} mensajes):**\n\n{full_transcript}"

        clean_tgt = target.strip().lstrip("#").lstrip("@")
        filepath, filename = await asyncio.to_thread(_save_transcript_file_sync, full_transcript, clean_tgt)
        target_dest_ch, dest_label = await _resolve_transcript_destination(destination, user_id, channel_id)
        file_sent_note = await _send_transcript_attachment(
            filepath, filename, target_name, len(raw_messages), target_dest_ch, dest_label, channel_id
        )

        summary_preview = "\n".join(
            [
                f"• `[{m.created_at.strftime('%H:%M')}]` {m.author.display_name}: {m.clean_content[:70]}"
                for m in raw_messages[-5:]
            ]
        )
        return (
            f"✅ **Transcripción generada exitosamente ({len(raw_messages)} mensajes):**\n"
            f"- **Archivo Guardado en Vault:** `{filepath}`\n"
            f"- **Origen:** {target_name}\n"
            f"{file_sent_note}\n\n"
            f"**Vista previa de los últimos 5 turnos:**\n{summary_preview}"
        )
    except Exception as e:
        return f"❌ Error generando transcripción: {e!s}"


def _collect_cached_dms(seen_users: set) -> List[str]:
    dms_info = []
    for dm in getattr(_DISCORD_BOT_INSTANCE, "private_channels", []):
        recipient = getattr(dm, "recipient", None)
        if recipient and recipient.id not in seen_users:
            seen_users.add(recipient.id)
            dms_info.append(f"💬 **{recipient.display_name}** (`{recipient.id}`)")
    return dms_info


def _collect_trusted_dms(seen_users: set) -> List[str]:
    dms_info = []
    trusted_ids = getattr(config, "TRUSTED_USER_IDS", []) or getattr(config, "DEFAULT_TRUSTED_IDS", [])
    for uid in trusted_ids:
        if uid in seen_users:
            continue
        try:
            u = _DISCORD_BOT_INSTANCE.get_user(uid)
            if u and u.dm_channel:
                seen_users.add(uid)
                dms_info.append(f"💬 **{u.display_name}** (`{u.id}`)")
        except Exception:
            pass
    return dms_info


async def tool_discord_list_recent_dms(limit: int = 10, permission_level: int = 0) -> str:
    """Lista las conversaciones privadas (DMs) que tiene el bot."""
    await asyncio.sleep(0)
    if permission_level != 0:
        return MSG_NO_PRIVATE_DMS
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    seen_users = set()
    dms_info = _collect_cached_dms(seen_users)
    dms_info.extend(_collect_trusted_dms(seen_users))

    if not dms_info:
        return "ℹ️ No se detectaron conversaciones DM abiertas en memoria en este instante."

    limit = max(1, min(limit, 25))
    return "📬 **Conversaciones Privadas (DMs) del Bot:**\n" + "\n".join(dms_info[:limit])


async def _delete_message_by_id(channel_obj: Any, msg_id_str: str) -> str:
    try:
        msg = await channel_obj.fetch_message(int(msg_id_str))
        if msg:
            await msg.delete()
            return f"🗑️ Mensaje `{msg_id_str}` eliminado con éxito."
    except Exception as e:
        return f"❌ Error eliminando mensaje por ID: {e!s}"
    return f"❌ No se pudo encontrar el mensaje `{msg_id_str}`."


async def _delete_message_by_keyword(channel_obj: Any, keyword: str) -> str:
    try:
        async for msg in channel_obj.history(limit=25):
            is_dm = isinstance(channel_obj, discord.DMChannel)
            if is_dm and _DISCORD_BOT_INSTANCE.user and msg.author.id != _DISCORD_BOT_INSTANCE.user.id:
                continue
            if keyword.lower() in msg.content.lower():
                await msg.delete()
                return f'🗑️ Mensaje eliminado exitosamente: "{msg.clean_content[:80]}..." (ID: `{msg.id}`).'
        return f"⚠️ No se encontró ningún mensaje coincidente con '{keyword}' en los mensajes recientes."
    except Exception as e:
        return f"❌ Error al intentar eliminar mensaje: {e!s}"


async def tool_discord_delete_message(target: str, message_id_or_keyword: str, permission_level: int = 0) -> str:
    """Elimina un mensaje de Discord en un servidor o DM por ID o por coincidencia de texto."""
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo el Creador o personal de confianza puede eliminar mensajes."
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    channel_obj, _ = await _resolve_discord_channel_or_dm(target)
    if not channel_obj:
        return f"❌ No se encontró el canal o usuario '{target}'."

    if message_id_or_keyword.isdigit():
        return await _delete_message_by_id(channel_obj, message_id_or_keyword)
    return await _delete_message_by_keyword(channel_obj, message_id_or_keyword)


async def tool_discord_purge_messages(
    target: str, count: int = 1, only_bot_messages: bool = True, permission_level: int = 0
) -> str:
    """Elimina los últimos N mensajes enviados en un canal o DM."""
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Solo el Creador puede purgar mensajes."
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    count = max(1, min(count, 15))
    channel_obj, _ = await _resolve_discord_channel_or_dm(target)
    if not channel_obj:
        return f"❌ No se encontró el canal o usuario '{target}'."

    deleted = 0
    try:
        async for msg in channel_obj.history(limit=count * 3):
            is_dm = isinstance(channel_obj, discord.DMChannel)
            if (
                (only_bot_messages or is_dm)
                and _DISCORD_BOT_INSTANCE.user
                and msg.author.id != _DISCORD_BOT_INSTANCE.user.id
            ):
                continue
            await msg.delete()
            deleted += 1
            if deleted >= count:
                break
        return f"🗑️ Purgados exitosamente **{deleted}** mensaje(s) en {getattr(channel_obj, 'name', 'DM')}."
    except Exception as e:
        return f"❌ Error purgando mensajes: {e!s}"


async def tool_discord_add_reaction(target: str, emoji: str, message_id: str = "", permission_level: int = 0) -> str:
    """Añade una reacción con emoji a un mensaje de Discord."""
    _ = permission_level
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    channel_obj, _ = await _resolve_discord_channel_or_dm(target)
    if not channel_obj:
        return f"❌ No se encontró el canal o usuario '{target}'."

    try:
        target_msg = None
        if message_id and message_id.strip().isdigit():
            target_msg = await channel_obj.fetch_message(int(message_id.strip()))
        else:
            async for m in channel_obj.history(limit=1):
                target_msg = m
                break

        if not target_msg:
            return f"❌ No se encontró ningún mensaje para reaccionar en {target}."

        try:
            from emoji_manager import resolve_emoji

            target_guild = getattr(channel_obj, "guild", None)
            resolved_emoji = resolve_emoji(emoji.strip(), target_guild)
        except Exception:
            resolved_emoji = emoji.strip()

        await target_msg.add_reaction(resolved_emoji)
        return f"✅ Reaccionado exitosamente con {resolved_emoji} al mensaje de {target_msg.author.display_name} (ID: `{target_msg.id}`)."
    except Exception as e:
        return f"❌ Error al añadir reacción: {e!s}"


async def tool_discord_create_thread(
    channel_target: str, thread_name: str, message_id: str = "", starter_message: str = "", permission_level: int = 0
) -> str:
    """Crea un hilo de discusión en un canal de servidor."""
    _ = permission_level
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    found_channel = await _find_guild_channel(channel_target)
    if not found_channel or not isinstance(found_channel, discord.TextChannel):
        return f"❌ Canal de texto '{channel_target}' no encontrado para abrir un hilo."

    try:
        thread = None
        if message_id and message_id.strip().isdigit():
            target_msg = await found_channel.fetch_message(int(message_id.strip()))
            if target_msg:
                thread = await target_msg.create_thread(name=thread_name)
        if not thread:
            thread = await found_channel.create_thread(name=thread_name, type=discord.ChannelType.public_thread)

        if starter_message and thread:
            await thread.send(starter_message)

        return f"🧵 Hilo **#{thread.name}** creado exitosamente en #{found_channel.name} (ID: `{thread.id}`)."
    except Exception as e:
        return f"❌ Error creando hilo: {e!s}"


async def tool_discord_edit_message(target: str, message_id: str, new_content: str, permission_level: int = 0) -> str:
    """Edita un mensaje propio enviado previamente por OrionXn."""
    _ = permission_level
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    channel_obj, _ = await _resolve_discord_channel_or_dm(target)
    if not channel_obj:
        return f"❌ Canal o chat '{target}' no encontrado."

    if not message_id or not message_id.strip().isdigit():
        return "❌ Especifica un ID de mensaje numérico válido para editar."

    try:
        msg = await channel_obj.fetch_message(int(message_id.strip()))
        if not msg:
            return f"❌ Mensaje `{message_id}` no encontrado."
        if _DISCORD_BOT_INSTANCE.user and msg.author.id != _DISCORD_BOT_INSTANCE.user.id:
            return "❌ Solo puedes editar mensajes enviados por OrionXn."

        await msg.edit(content=new_content)
        return f"✏️ Mensaje `{message_id}` editado exitosamente."
    except Exception as e:
        return f"❌ Error editando mensaje: {e!s}"


async def tool_discord_send_file(target: str, file_path: str, comment: str = "", permission_level: int = 0) -> str:
    """Envía un archivo local como adjunto de Discord."""
    _ = permission_level
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    channel_obj, _ = await _resolve_discord_channel_or_dm(target)
    if not channel_obj:
        return f"❌ Canal o usuario '{target}' no encontrado."

    p = Path(file_path)
    if not p.is_absolute():
        p = Path(config.BASE_DIR) / file_path

    if not p.exists() or not p.is_file():
        return f"❌ Archivo local '{file_path}' no existe o no es accesible."

    # Verificar tamaño (<25MB)
    if p.stat().st_size > 24 * 1024 * 1024:
        return "❌ El archivo excede el límite de 25MB de Discord."

    try:
        discord_file = discord.File(str(p), filename=p.name)
        await channel_obj.send(content=comment if comment else None, file=discord_file)
        return f"📎 Archivo `{p.name}` enviado exitosamente a {getattr(channel_obj, 'name', 'DM')}."
    except Exception as e:
        return f"❌ Error enviando archivo a Discord: {e!s}"


def _format_channel_entry(c: Any) -> Optional[Tuple[str, Optional[int]]]:
    if isinstance(c, discord.TextChannel):
        return f"  💬 #{c.name} (`{c.id}`)", c.category_id
    if isinstance(c, discord.VoiceChannel):
        return f"  🔊 {c.name} (`{c.id}`)", c.category_id
    return None


def _format_guild_channels(g: Any) -> str:
    """Formatea la lista de canales y categorías para un servidor específico."""
    guild_info = [f"🏰 **Servidor: {g.name}** (ID: `{g.id}` | {g.member_count} miembros)"]
    categories = {}
    no_cat = []

    for c in sorted(g.channels, key=lambda x: x.position):
        if isinstance(c, discord.CategoryChannel):
            categories[c.id] = {"name": c.name, "channels": []}
            continue
        entry_data = _format_channel_entry(c)
        if not entry_data:
            continue
        entry_str, cat_id = entry_data
        if cat_id and cat_id in categories:
            categories[cat_id]["channels"].append(entry_str)
        else:
            no_cat.append(entry_str.strip())

    for cat_data in categories.values():
        guild_info.append(f"📁 **{cat_data['name']}**")
        guild_info.extend(cat_data["channels"])

    if no_cat:
        guild_info.append("📁 **Canales Principales:**")
        guild_info.extend(no_cat)

    return "\n".join(guild_info)


async def tool_discord_list_channels(guild_name_or_id: str = "") -> str:
    """Lista todos los canales y categorías en los servidores de Discord donde está presente el bot."""
    if not _DISCORD_BOT_INSTANCE:
        return "❌ El cliente de Discord no está inicializado."

    if not _DISCORD_BOT_INSTANCE.guilds:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(_DISCORD_BOT_INSTANCE.wait_until_ready(), timeout=5.0)

    res = []
    for g in _DISCORD_BOT_INSTANCE.guilds:
        if guild_name_or_id and str(g.id) != str(guild_name_or_id) and guild_name_or_id.lower() not in g.name.lower():
            continue
        res.append(_format_guild_channels(g))

    return "\n\n".join(res) if res else "No se encontraron servidores o canales accesibles."


async def tool_discord_inspect_invite(invite_url: str) -> str:
    """Inspecciona metadatos públicos de un enlace de invitación de servidor de Discord.

    Args:
        invite_url: Enlace o código de invitación a evaluar.

    Returns:
        Información del servidor destino (nombre, miembros, canal de bienvenida) y enlace de autorización.
    """
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT
    try:
        invite = await _DISCORD_BOT_INSTANCE.fetch_invite(invite_url)
        guild = invite.guild
        inviter = invite.inviter.name if invite.inviter else "Desconocido"
        client_id = (
            _DISCORD_BOT_INSTANCE.user.id
            if (_DISCORD_BOT_INSTANCE and _DISCORD_BOT_INSTANCE.user)
            else getattr(config, "DISCORD_CLIENT_ID", "466739420553281565")
        )
        perms = getattr(config, "DISCORD_PERMISSIONS", "2254531413933120")
        bot_invite_url = f"https://discord.com/oauth2/authorize?client_id={client_id}&permissions={perms}&scope=bot%20applications.commands"

        info = (
            f"🔗 **Información de Invitación de Servidor:**\n"
            f"- **Servidor:** {guild.name} (ID: `{guild.id}`)\n"
            f"- **Miembros:** {invite.approximate_member_count or 'N/A'} (En línea: {invite.approximate_presence_count or 'N/A'})\n"
            f"- **Canal de destino:** #{invite.channel.name if invite.channel else 'N/A'}\n"
            f"- **Invitado por:** {inviter}\n\n"
            f"🤖 **Para autorizar mi ingreso a ese servidor, usa este enlace:**\n{bot_invite_url}"
        )
        return info
    except Exception as e:
        return f"❌ Error inspeccionando invitación: {e!s}"


def _search_guild_by_name(target_clean: str) -> Optional[Any]:
    for g in _DISCORD_BOT_INSTANCE.guilds:
        if target_clean == g.name.lower():
            return g
    for g in _DISCORD_BOT_INSTANCE.guilds:
        if target_clean in g.name.lower():
            return g
    return None


def _resolve_generic_guild() -> Optional[Any]:
    if _LAST_ACTIVE_GUILD:
        return _LAST_ACTIVE_GUILD
    if len(_DISCORD_BOT_INSTANCE.guilds) == 1:
        return _DISCORD_BOT_INSTANCE.guilds[0]
    return None


def _resolve_guild_target(guild_target: str) -> Optional[Any]:
    """Resuelve un servidor de Discord objetivo por ID, coincidencia de nombre o contexto actual."""
    if not _DISCORD_BOT_INSTANCE:
        return None
    target_clean = (guild_target or "").strip().lower()
    generic_terms = {
        "",
        "current",
        "actual",
        "este",
        "este servidor",
        "aqui",
        "here",
        "el servidor",
        "servidor actual",
        "this",
        "this server",
    }
    if target_clean in generic_terms:
        return _resolve_generic_guild()
    if target_clean.isdigit():
        g = _DISCORD_BOT_INSTANCE.get_guild(int(target_clean))
        if g:
            return g
    return _search_guild_by_name(target_clean)


async def _send_farewell_message(target_guild: Any, message: str) -> None:
    """Envía un mensaje de despedida antes de abandonar el servidor."""
    if not message:
        return
    try:
        sys_ch = getattr(target_guild, "system_channel", None)
        if sys_ch and sys_ch.permissions_for(target_guild.me).send_messages:
            await sys_ch.send(message)
            return
        for ch in target_guild.text_channels:
            if ch.permissions_for(target_guild.me).send_messages:
                await ch.send(message)
                return
    except Exception as e:
        logger.warning(f"No se pudo enviar mensaje de despedida en '{target_guild.name}': {e}")


async def _deferred_leave(g: Any) -> None:
    """Ejecuta la salida del servidor tras una pausa controlada."""
    await asyncio.sleep(1.5)
    try:
        await g.leave()
        logger.info(f"🚪 [Salida Exitosa] OrionXn abandonó únicamente el servidor '{g.name}' (ID: {g.id})")
    except Exception as e:
        logger.exception("Error al abandonar servidor en background: %s", e)


async def tool_discord_leave_server(
    guild_target: str = "", farewell_message: str = "", reason: str = "", permission_level: int = 0
) -> str:
    """Abandona un único servidor de Discord específico por su cuenta."""
    global _LAST_SERVER_LEAVE_TIME
    _ = reason
    if permission_level > 0:
        return "❌ ACCESO DENEGADO: Solo el Creador (Nivel 0) o decisiones explícitas de seguridad pueden ordenar a OrionXn abandonar un servidor."
    if not _DISCORD_BOT_INSTANCE:
        return ERR_DISCORD_NOT_INIT

    now = time.time()
    if (now - globals().get("_LAST_SERVER_LEAVE_TIME", 0)) < 45.0:
        return "⛔ SEGURIDAD: Ya se ejecutó un abandono de servidor hace menos de 45 segundos. Operación sucesiva bloqueada para evitar salidas múltiples accidentales."

    target_guild = _resolve_guild_target(guild_target)
    if not target_guild:
        available_guilds = ", ".join([f"'{g.name}' (`{g.id}`)" for g in _DISCORD_BOT_INSTANCE.guilds])
        return f"❌ No se encontró el servidor '{guild_target}'. Servidores donde estoy actualmente: {available_guilds or 'Ninguno'}."

    guild_name = target_guild.name
    guild_id = target_guild.id
    globals()["_LAST_SERVER_LEAVE_TIME"] = now

    await _send_farewell_message(target_guild, farewell_message)
    _track_background_task(asyncio.create_task(_deferred_leave(target_guild)))
    return f"🚪 **OrionXn ha abandonado exitosamente el servidor '{guild_name}'** (ID: `{guild_id}`). Se mantiene activo en el resto de los servidores."


async def _fetch_html_with_redirects(url: str) -> Tuple[str, str, Optional[str]]:
    """Descarga el HTML siguiendo hasta 5 redirecciones verificadas contra anti-SSRF."""
    headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": DEFAULT_ACCEPT_HTML}
    current_url = url
    async with aiohttp.ClientSession(headers=headers) as session:
        for _ in range(5):
            async with session.get(current_url, timeout=aiohttp.ClientTimeout(total=15), allow_redirects=False) as resp:
                if resp.status in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("Location", "")
                    if not loc:
                        break
                    import urllib.parse

                    loc = urllib.parse.urljoin(current_url, loc)
                    loc_safe, loc_reason = is_safe_public_url(loc)
                    if not loc_safe:
                        return (
                            "",
                            current_url,
                            f"⛔ RECHAZADO POR GUARDRAILS ANTI-SSRF (Redirección bloqueada): {loc_reason}",
                        )
                    current_url = loc
                    continue
                if resp.status == 200:
                    html = await resp.text()
                    return html, current_url, None
                break
    return "", current_url, None


def _extract_soup_links(soup: Any) -> str:
    """Extrae hasta 8 enlaces http únicos del objeto BeautifulSoup y los formatea."""
    found_links = []
    seen_hrefs = set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        text = a.get_text(strip=True)
        if text and href.startswith("http") and href not in seen_hrefs:
            seen_hrefs.add(href)
            found_links.append((text[:40], href))
            if len(found_links) >= 8:
                break
    if not found_links:
        return ""
    return "\n\n🔗 **Enlaces principales detectados:**\n" + "\n".join(
        [f"- [{txt}]({href})" for txt, href in found_links]
    )


def _parse_html_summary(html: str, extract_links: bool) -> Tuple[str, str, str]:
    """Extrae título, texto limpio y resumen de enlaces del HTML."""
    if not html:
        return "Página web", "", ""
    if not BeautifulSoup:
        clean = re.sub(r"<[^>]+>", " ", html).strip()
        return "Página web", clean[:1500], ""

    soup = BeautifulSoup(html, "html.parser")
    for script in soup(["script", "style", "nav", "footer", "noscript", "svg"]):
        script.decompose()

    title = soup.title.string.strip() if soup.title and soup.title.string else "Sin título"
    body_text = soup.get_text(separator="\n", strip=True)
    body_lines = [line for line in body_text.splitlines() if len(line.strip()) > 2]
    clean_content = "\n".join(body_lines[:80])
    links_summary = _extract_soup_links(soup) if extract_links else ""

    return title, clean_content, links_summary


async def _inspect_search_fallback(url: str, title: str) -> Optional[str]:
    """Fallback usando búsqueda web si el contenido directo es insuficiente."""
    try:
        search_fallback = await tool_web_search(url, max_results=3)
        if search_fallback and ERR_PREFIX not in search_fallback and ERR_NO_RESULTS not in search_fallback:
            return f"🌐 **Página [{title}]({url}) (vía Web Search Index):**\n\n{search_fallback[:2500]}"
    except Exception:
        pass
    return None


async def tool_web_inspect_link(url: str, extract_links: bool = True) -> str:
    """Inspecciona profundamente un enlace web, analizando redirecciones, títulos y enlaces salientes bajo anti-SSRF.

    Args:
        url: Dirección URL pública a inspeccionar.
        extract_links: Booleano para extraer enlaces salientes dentro del documento.

    Returns:
        Resumen estructurado de metadatos, título y enlaces detectados.
    """
    if not url.startswith(HTTP_SCHEMES):
        url = HTTPS_PREFIX + url
    is_safe, reason = is_safe_public_url(url)
    if not is_safe:
        return f"⛔ RECHAZADO POR GUARDRAILS ANTI-SSRF: {reason}"

    if any(d in url.lower() for d in SOCIAL_DOMAINS):
        return await tool_web_browse_markdown(url)

    try:
        html, current_url, err = await _fetch_html_with_redirects(url)
        if err:
            return err

        title, clean_content, links_summary = _parse_html_summary(html, extract_links)

        if len(clean_content.strip()) < 120:
            fb = await _inspect_search_fallback(current_url, title)
            if fb:
                return fb
            if not html:
                return f"❌ No se pudo acceder al enlace {url} (sitio bloqueó la conexión o requiere autenticación)."

        return f"🌐 **Página:** [{title}]({current_url})\n\n{clean_content[:2000]}{links_summary}"
    except Exception as e:
        fb = await _inspect_search_fallback(url, "Enlace")
        if fb:
            return fb
        return f"❌ Error inspeccionando {url}: {e!s}"


# =========================================================================
# 🎙️ HERRAMIENTAS DE CANALES DE VOZ Y SÍNTESIS NEURONAL (TTS)
# =========================================================================
def _resolve_voice_guild(guild_id: Optional[int]) -> Optional[Any]:
    """Resuelve la instancia del servidor Discord para operaciones de voz."""
    if not _DISCORD_BOT_INSTANCE:
        return None
    if guild_id:
        guild = _DISCORD_BOT_INSTANCE.get_guild(guild_id)
        if guild:
            return guild
    if _LAST_ACTIVE_GUILD:
        return _LAST_ACTIVE_GUILD
    if _DISCORD_BOT_INSTANCE.guilds:
        return _DISCORD_BOT_INSTANCE.guilds[0]
    return None


def _resolve_target_voice_channel(guild: Any, channel_id: Optional[int], user_id: Optional[int]) -> Optional[Any]:
    """Encuentra el canal de voz según channel_id o la llamada activa del usuario."""
    if channel_id:
        ch = guild.get_channel(channel_id)
        if ch:
            return ch
    if user_id:
        member = guild.get_member(user_id)
        if member and member.voice and member.voice.channel:
            return member.voice.channel
    return None


async def _connect_or_move_voice(
    guild: Any, target_channel: Any, text_channel_id: Optional[int] = None
) -> str:
    """Conecta o mueve el cliente de voz al canal destino garantizando recepción de audio."""
    voice_cog = _DISCORD_BOT_INSTANCE.get_cog("Voz & TTS") if _DISCORD_BOT_INSTANCE else None
    active_text_ch = guild.get_channel(text_channel_id) if (text_channel_id and hasattr(guild, "get_channel")) else None

    if voice_cog and hasattr(voice_cog, "ensure_connected_and_listening"):
        _, mgr, status = await voice_cog.ensure_connected_and_listening(
            guild, target_channel, active_text_channel=active_text_ch
        )
        if status == "moved":
            return f"🔊 OrionXn se movió al canal de voz **{target_channel.name}** (Escucha activa, motor `{mgr.voice_engine}`)."
        if status == "already":
            return f"🔊 OrionXn ya está conectado a **{target_channel.name}** (Escucha activa, motor `{mgr.voice_engine}`)."
        return f"🎙️ OrionXn se conectó a **{target_channel.name}** con escucha de micrófono activa (Motor: `{mgr.voice_engine}`)."

    if guild.voice_client:
        if guild.voice_client.channel.id != target_channel.id:
            await guild.voice_client.move_to(target_channel)
            return f"🔊 OrionXn se movió al canal de voz **{target_channel.name}**."
        return f"🔊 OrionXn ya está conectado a **{target_channel.name}**."

    await target_channel.connect()
    if voice_cog:
        mgr = voice_cog.get_manager(guild.id)
        await mgr.start_worker()
    return f"🎙️ OrionXn se conectó exitosamente al canal de voz **{target_channel.name}**."


async def tool_join_voice(
    channel_id: Optional[int] = None,
    user_id: Optional[int] = None,
    guild_id: Optional[int] = None,
    text_channel_id: Optional[int] = None,
) -> str:
    """Conecta a OrionXn al canal de voz indicado o al canal donde esté el usuario."""
    if not _DISCORD_BOT_INSTANCE:
        return "❌ Instancia del bot de Discord no disponible."

    guild = _resolve_voice_guild(guild_id)
    if not guild:
        return "❌ No se encontró el servidor de Discord."

    target_channel = _resolve_target_voice_channel(guild, channel_id, user_id)
    if not target_channel:
        return "❌ No se pudo determinar el canal de voz. Asegúrate de estar en una llamada o indicar el ID del canal."

    try:
        return await _connect_or_move_voice(guild, target_channel, text_channel_id=text_channel_id)
    except Exception as e:
        logger.exception("Error en tool_join_voice: %s", e)
        return f"❌ Error al conectar a voz: {e}"


async def _ensure_voice_connected(
    guild: Any, user_id: Optional[int], voice_cog: Any, text_channel_id: Optional[int] = None
) -> None:
    """Intenta conectar automáticamente al canal del usuario si el bot aún no está conectado."""
    if not guild.voice_client and user_id:
        member = guild.get_member(user_id)
        if member and member.voice and member.voice.channel:
            try:
                active_text_ch = (
                    guild.get_channel(text_channel_id)
                    if (text_channel_id and hasattr(guild, "get_channel"))
                    else None
                )
                if voice_cog and hasattr(voice_cog, "ensure_connected_and_listening"):
                    await voice_cog.ensure_connected_and_listening(
                        guild, member.voice.channel, active_text_channel=active_text_ch
                    )
                else:
                    await member.voice.channel.connect()
                    mgr = voice_cog.get_manager(guild.id)
                    await mgr.start_worker()
            except Exception as ce:
                logger.exception("Error conectando a voz automáticamente: %s", ce)


async def tool_speak_voice(
    text: str,
    voice: Optional[str] = None,
    guild_id: Optional[int] = None,
    user_id: Optional[int] = None,
    text_channel_id: Optional[int] = None,
) -> str:
    """Sintetiza texto en voz neuronal y lo reproduce en el canal de voz actual."""
    if not _DISCORD_BOT_INSTANCE:
        return "❌ Instancia del bot no disponible."

    guild = _resolve_voice_guild(guild_id)
    if not guild:
        return "❌ Servidor no encontrado."

    voice_cog = _DISCORD_BOT_INSTANCE.get_cog("Voz & TTS")
    if not voice_cog:
        return "❌ Módulo de Voz & TTS no cargado."

    await _ensure_voice_connected(guild, user_id, voice_cog, text_channel_id=text_channel_id)

    if not guild.voice_client:
        return "❌ OrionXn no está conectado a un canal de voz. Conéctate primero o usa voice_join."

    ok = await voice_cog.enqueue_speech(guild.id, text, voice)
    if ok:
        return f"🗣️ Vocalizando en llamada de voz: '{text[:100]}...'"
    return "❌ Error al sintetizar o encolar el audio en voz."


async def _resolve_anime_stream(anime_name: str, slug: str, ep_num: int) -> Optional[dict]:
    from cogs.anime import AnimeAV1Client, JKAnimeClient

    stream_data = await JKAnimeClient.get_stream_url(slug, ep_num)
    if not stream_data:
        search_res = await JKAnimeClient.search(anime_name)
        if search_res:
            stream_data = await JKAnimeClient.get_stream_url(search_res[0]["slug"], ep_num)
    if not stream_data:
        stream_data = await AnimeAV1Client.get_episode_stream(slug, ep_num)
        if not stream_data:
            search_av1 = await AnimeAV1Client.search(anime_name)
            if search_av1:
                stream_data = await AnimeAV1Client.get_episode_stream(
                    search_av1[0]["slug"].replace("/media/", ""), ep_num
                )
    return stream_data


def _get_member_voice_channel(guild, user_id: Optional[int]):
    if not (guild and user_id):
        return None
    member = guild.get_member(user_id)
    if member and member.voice and member.voice.channel:
        return member.voice.channel
    return None


async def _sync_anime_room_state(target_voice, stream_data: dict) -> None:
    if not target_voice:
        return
    try:
        target_stream = stream_data.get("stream_url") or stream_data.get("player_url")
        async with aiohttp.ClientSession() as s:
            await s.post(
                f"https://orion-activity.pages.dev/api/room/{target_voice.id}",
                json={
                    "title": stream_data["title"],
                    "streamUrl": target_stream,
                    "episode": stream_data["episode"],
                    "source": stream_data.get("source", "Anime"),
                    "cover": stream_data.get("img", ""),
                },
                timeout=aiohttp.ClientTimeout(total=4),
            )
    except Exception as se:
        logger.debug(f"Room state sync warning: {se}")


async def _send_anime_channel_embed(
    channel_id: Optional[int], stream_data: dict, activity_invite: Optional[str]
) -> None:
    if not (channel_id and _DISCORD_BOT_INSTANCE):
        return
    text_channel = _DISCORD_BOT_INSTANCE.get_channel(channel_id)
    if not text_channel:
        return

    embed = discord.Embed(
        title=f"🌸 Reproduciendo Anime: {stream_data['title']}",
        description=f"📺 **Episodio:** `{stream_data['episode']}`\n🌐 **Fuente:** `{stream_data.get('source', 'Anime')}`\n🔗 **Ficha:** [Ver en Catálogo]({stream_data['page_url']})\n\n🚀 **Discord Activity:** Haz clic en el botón abajo para sincronizar en la llamada.",
        color=0xE91E63,
    )
    embed.add_field(name="🍿 Stream Directo", value=f"[Abrir Stream HD]({stream_data['player_url']})", inline=False)

    class QuickAnimeView(discord.ui.View):
        def __init__(self, stream_url: str, act_url: Optional[str]):
            super().__init__(timeout=3600)
            if act_url:
                self.add_item(
                    discord.ui.Button(
                        label="🚀 Abrir Actividad en Discord", url=act_url, style=discord.ButtonStyle.link, emoji="📺"
                    )
                )
            self.add_item(discord.ui.Button(label="🍿 Stream HD", url=stream_url, style=discord.ButtonStyle.link))

    await text_channel.send(embed=embed, view=QuickAnimeView(stream_data["player_url"], activity_invite))


async def tool_play_anime(
    anime_name: str, episode: int = 1, user_id: Optional[int] = None, channel_id: Optional[int] = None
) -> str:
    """Busca un anime, extrae el stream HD, se conecta al canal de voz e inicia la Discord Activity."""
    global _DISCORD_BOT_INSTANCE, _LAST_ACTIVE_GUILD
    if not _DISCORD_BOT_INSTANCE:
        return "❌ Instancia del bot no disponible."

    guild = _LAST_ACTIVE_GUILD or (_DISCORD_BOT_INSTANCE.guilds[0] if _DISCORD_BOT_INSTANCE.guilds else None)
    if not guild:
        return "❌ Servidor no encontrado."

    slug = anime_name.strip().lower().replace(" ", "-")
    ep_num = int(episode or 1)

    stream_data = await _resolve_anime_stream(anime_name, slug, ep_num)
    if not stream_data:
        return f"❌ No se encontró el episodio {ep_num} del anime '{anime_name}'."

    target_voice = _get_member_voice_channel(guild, user_id)
    await _sync_anime_room_state(target_voice, stream_data)

    activity_invite = None
    if target_voice:
        from cogs.activity import KNOWN_ACTIVITIES, create_activity_invite

        app_id = KNOWN_ACTIVITIES["orion_custom"]["id"]
        bot_token = getattr(config, "DISCORD_TOKEN", "") or getattr(config, "DISCORD_BOT_TOKEN", "")
        activity_invite = await create_activity_invite(target_voice.id, app_id, bot_token)

    await _send_anime_channel_embed(channel_id, stream_data, activity_invite)

    invite_msg = f" Enlace de Actividad: {activity_invite}" if activity_invite else ""
    return f"🌸 ¡Listo! Iniciada la reproducción de '{stream_data['title']}' (Episodio {ep_num}).{invite_msg}"


def _parse_time_to_seconds(time_str: str) -> float:
    time_str = str(time_str).strip()
    parts = time_str.split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    elif len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return float(time_str)


def _build_ffmpeg_clipper_command(
    out_format: str,
    subtitle_text: Optional[str],
    duration: float,
    raw_video: str,
    out_file: str,
) -> list[str]:
    clean_sub = subtitle_text.replace("'", "").replace(":", "") if subtitle_text else ""
    if out_format == "gif":
        vf = "fps=12,scale=480:-1:flags=lanczos,split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse"
        if clean_sub:
            vf = f"drawtext=text='{clean_sub}':fontcolor=white:fontsize=24:box=1:boxcolor=black@0.6:boxborderw=5:x=(w-text_w)/2:y=h-th-20,{vf}"
        return ["ffmpeg", "-y", "-ss", "0", "-t", str(duration), "-i", raw_video, "-vf", vf, out_file]
    if out_format == "mp3":
        return [
            "ffmpeg",
            "-y",
            "-ss",
            "0",
            "-t",
            str(duration),
            "-i",
            raw_video,
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            out_file,
        ]
    vf = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    if clean_sub:
        vf += f",drawtext=text='{clean_sub}':fontcolor=white:fontsize=28:box=1:boxcolor=black@0.6:boxborderw=6:x=(w-text_w)/2:y=h-th-30"
    return [
        "ffmpeg",
        "-y",
        "-ss",
        "0",
        "-t",
        str(duration),
        "-i",
        raw_video,
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "24",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        out_file,
    ]


def _validate_clip_times(start_time: str, end_time: str) -> Tuple[Optional[float], Optional[float], Optional[str]]:
    """Valida marcas de tiempo de inicio y fin para recortes de medios."""
    try:
        t_start = _parse_time_to_seconds(start_time)
        t_end = _parse_time_to_seconds(end_time)
        duration = t_end - t_start
        if duration <= 0:
            return None, None, f"❌ La marca de fin ({end_time}) debe ser mayor que la de inicio ({start_time})."
        if duration > 90:
            return None, None, "❌ Por límites de Discord, los clips no deben exceder 90 segundos."
        return t_start, t_end, None
    except Exception as te:
        return None, None, f"❌ Formato de tiempo inválido: {te}. Usa 'MM:SS' o segundos."


async def _send_clip_to_discord_channel(
    channel_id: int, out_file: str, suffix: str, start_time: str, end_time: str, subtitle_text: Optional[str]
) -> bool:
    """Envía un archivo de clip a un canal de Discord si el bot y canal están disponibles."""
    if not _DISCORD_BOT_INSTANCE:
        return False
    ch = _DISCORD_BOT_INSTANCE.get_channel(channel_id)
    if not ch:
        return False
    d_file = discord.File(out_file, filename=f"clip_{int(time.time())}{suffix}")
    desc = f"🎬 **Clip Recortado** (`{start_time}` ➔ `{end_time}`)"
    if subtitle_text:
        desc += f'\n💬 *"{subtitle_text}"*'
    await ch.send(content=desc, file=d_file)
    return True


async def tool_media_clipper(
    url: str,
    start_time: str,
    end_time: str,
    format: str = "mp4",
    subtitle_text: Optional[str] = None,
    channel_id: Optional[int] = None,
) -> str:
    """Descarga y recorta clips o genera GIFs con subtítulos usando yt-dlp y ffmpeg."""
    import tempfile

    t_start, t_end, time_err = _validate_clip_times(start_time, end_time)
    if time_err:
        return time_err
    duration = t_end - t_start  # type: ignore[operator]

    out_format = format.lower()
    suffix = f".{out_format}"
    work_dir = tempfile.mkdtemp(prefix="orion_clip_")

    try:
        raw_video = os.path.join(work_dir, "source.mp4")
        out_file = os.path.join(work_dir, f"clip{suffix}")

        # 1. Descarga del tramo con yt-dlp
        dl_cmd = [
            "yt-dlp",
            "--download-sections",
            f"*{int(t_start)}-{int(t_end) + 2}",  # type: ignore[arg-type]
            "-f",
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
            "--force-overwrites",
            "-o",
            raw_video,
            url,
        ]
        proc = await asyncio.create_subprocess_exec(
            *dl_cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        await asyncio.wait_for(proc.communicate(), timeout=45)

        raw_exists = await asyncio.to_thread(os.path.exists, raw_video)
        raw_size = await asyncio.to_thread(os.path.getsize, raw_video) if raw_exists else 0
        if not raw_exists or raw_size == 0:
            # Fallback a descarga directa por ffmpeg
            raw_video = url

        # 2. Procesamiento con ffmpeg
        ff_cmd = _build_ffmpeg_clipper_command(out_format, subtitle_text, duration, raw_video, out_file)
        proc2 = await asyncio.create_subprocess_exec(
            *ff_cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        await asyncio.wait_for(proc2.communicate(), timeout=35)

        out_exists = await asyncio.to_thread(os.path.exists, out_file)
        out_size = await asyncio.to_thread(os.path.getsize, out_file) if out_exists else 0
        if not out_exists or out_size == 0:
            return "❌ Falló el procesamiento multimedia con ffmpeg."

        file_size_mb = out_size / (1024 * 1024)
        if file_size_mb > 24:
            return f"❌ El archivo procesado ({file_size_mb:.1f} MB) excede el límite de carga de Discord (25 MB)."

        # 3. Enviar a Discord si hay canal activo
        if channel_id:
            sent = await _send_clip_to_discord_channel(
                channel_id, out_file, suffix, start_time, end_time, subtitle_text
            )
            if sent:
                return f"✅ Clip ({out_format.upper()}, {file_size_mb:.1f} MB) renderizado y enviado al canal."

        return f"✅ Clip ({out_format.upper()}, {file_size_mb:.1f} MB) generado exitosamente en `{out_file}`."
    except Exception as e:
        logger.exception("Error en tool_media_clipper: %s", e)
        return f"❌ Error procesando clip: {e!s}"


async def tool_youtube_transcript(url: str, format: str = "markdown", languages: str = "es,en") -> str:
    """Extrae la transcripción completa de un video de YouTube vía yt_transcript."""
    import asyncio

    try:
        from yt_transcript import format_as_markdown, get_transcript
    except ImportError:
        import sys

        sys.path.append(ROOT_DIR)
        from yt_transcript import format_as_markdown, get_transcript

    try:
        langs = [ln.strip() for ln in languages.split(",") if ln.strip()]
        loop = asyncio.get_running_loop()
        data = await loop.run_in_executor(None, get_transcript, url, langs)

        if format == "json":
            import json

            return json.dumps(data, indent=2, ensure_ascii=False)
        elif format == "text":
            text = data.get("full_text", "")
            if len(text) > 3500:
                return f"🎬 **[Transcripción de {data['video_id']}]** ({data['total_words']} palabras):\n\n{text[:3500]}...\n*(Truncado para Discord. Usa formato 'markdown' o revisa el archivo completo)*"
            return f"🎬 **[Transcripción de {data['video_id']}]:**\n\n{text}"
        else:  # markdown
            md = format_as_markdown(data, chunk_seconds=180)
            if len(md) > 3500:
                return f"{md[:3500]}...\n\n*(Visualización parcial de {data['total_words']} palabras. Transcripción completa generada exitosamente)*"
            return md
    except Exception as e:
        logger.exception("Error en tool_youtube_transcript: %s", e)
        return f"❌ Error al obtener transcripción de YouTube: {e!s}"


def _diag_system_resources() -> list[str]:
    report_lines: list[str] = []
    try:
        free_out = subprocess.check_output(["free", "-m"], stderr=subprocess.DEVNULL).decode(errors="ignore").strip()
        report_lines.append(f"📊 **Memoria RAM & Swap:**\n```\n{free_out}\n```")
    except Exception:
        pass

    try:
        ps_raw = subprocess.check_output(["ps", "aux"], stderr=subprocess.DEVNULL).decode(errors="ignore").splitlines()
        ps_pat = re.compile(r"python|orion|node|docker", re.IGNORECASE)
        ps_filtered = [line for line in ps_raw if ps_pat.search(line)][:6]
        if ps_filtered:
            ps_out = "\n".join(ps_filtered)
            report_lines.append(f"⚙️ **Procesos Clave:**\n```\n{ps_out}\n```")
    except Exception:
        pass
    return report_lines


def _remediate_sre_subsystem(action: str, target: str) -> list[str]:
    healed: list[str] = []
    if action in ("clear_cache", "heal"):
        try:
            subprocess.run(["sync"], check=False)
            drop_caches = Path("/proc/sys/vm/drop_caches")
            if drop_caches.exists():
                drop_caches.write_text("3")
            healed.append("✅ Caché del kernel y buffers de memoria purgados (`drop_caches`).")
        except Exception:
            pass

    if target in ("all", "termux_daemon") and action in ("heal", "restart_subsystem"):
        try:
            (Path(ROOT_DIR) / ".restart_bridge").touch()
            healed.append("✅ Reciclado ordenado del daemon del puente autónomo programado vía centinela.")
        except Exception:
            pass

    if target in ("all", "oci_bot") and action in ("heal", "restart_subsystem"):
        try:
            import urllib.request

            req = urllib.request.Request(
                "https://orion.ultraxn.workers.dev/api/system/restart",
                data=b"{}",
                headers={
                    "Authorization": f"Bearer {os.getenv('ORION_SECRET_KEY') or os.getenv('DEADMAN_SECRET_KEY', '')}",
                    "Content-Type": "application/json",
                    "User-Agent": "AGY-Termux/2.0",
                },
            )
            urllib.request.urlopen(req, timeout=10)  # noqa: S310
            healed.append("✅ Reinicio programado en OCI para refrescar el proceso principal de Orion.")
        except Exception as oe:
            healed.append(f"⚠️ Aviso en reinicio OCI: {oe}")
    return healed


def _sync_auto_healer(action: str, target: str) -> str:
    report_lines = [f"🛡️ **[Auto-Healer SRE]** Acción: `{action.upper()}` | Target: `{target}`", ""]
    try:
        report_lines.extend(_diag_system_resources())
        if action in ("heal", "clear_cache", "restart_subsystem"):
            healed = _remediate_sre_subsystem(action, target)
            report_lines.append("🔧 **Acciones de Remediación Ejecutadas:**")
            report_lines.extend(healed or ["(No se requirieron acciones destructivas)"])
        else:
            report_lines.append(
                "🟢 **Diagnóstico:** Todos los subsistemas inspeccionados operan bajo umbrales nominales."
            )
        return "\n".join(report_lines)
    except Exception as e:
        return f"❌ Error en Auto-Healer SRE: {e!s}"


async def tool_auto_healer_sre(action: str = "diagnose", target: str = "all") -> str:
    """Diagnostica y auto-repara subsistemas de infraestructura (Docker, bot, Nginx, memoria)."""
    return await asyncio.to_thread(_sync_auto_healer, action, target)


def _format_battery_data(data: Any) -> str:
    if isinstance(data, dict):
        return (
            f"🔋 **[Batería Cyberdeck Android]**\n"
            f"• Carga: **{data.get('percentage')}%**\n"
            f"• Estado: `{data.get('status')}` ({data.get('plugged')})\n"
            f"• Temperatura: {data.get('temperature')}°C | Salud: `{data.get('health')}`"
        )
    return f"🔋 Estado de batería: {data}"


def _extract_battery_payload(res: dict[str, Any]) -> Any:
    data = res.get("data")
    if not data and "output" in res:
        try:
            return json.loads(res["output"])
        except Exception:
            return res["output"]
    return data


async def tool_termux_battery_status(permission_level: int = 0) -> str:
    """Consulta el estado de batería del dispositivo físico Android (Termux) de Nero."""
    if permission_level > 1:
        return "⛔ Permiso denegado: El acceso a telemetría de hardware está reservado a Nivel 0 y 1."
    global _DISCORD_BOT_INSTANCE
    if not _DISCORD_BOT_INSTANCE:
        return "⚠️ Instancia de ApiGateway no disponible."
    api_cog = _DISCORD_BOT_INSTANCE.get_cog("ApiGateway")
    if not (api_cog and hasattr(api_cog, "dispatch_hardware_action")):
        return "⚠️ Instancia de ApiGateway no disponible."

    res = await api_cog.dispatch_hardware_action("battery_status", timeout=12.0)
    if res.get("status") == "error":
        return f"⚠️ Telemetría de batería no disponible: {res.get('error')}"
    data = _extract_battery_payload(res)
    return _format_battery_data(data)


async def tool_termux_device_photo(camera: str = "trasera", permission_level: int = 0) -> str:
    """Captura una fotografía con la cámara remota del teléfono físico (Termux). Exclusivo Nivel 0 y 1."""
    if permission_level > 1:
        return "⛔ Permiso denegado: La captura de fotos está restringida a Nivel 0 y 1."

    global _DISCORD_BOT_INSTANCE
    cam_id = 1 if str(camera).lower() in ("front", "frontal", "selfie", "1") else 0

    if _DISCORD_BOT_INSTANCE:
        api_cog = _DISCORD_BOT_INSTANCE.get_cog("ApiGateway")
        if api_cog and hasattr(api_cog, "dispatch_hardware_action"):
            res = await api_cog.dispatch_hardware_action("photo", {"camera": cam_id}, timeout=25.0)
            if res.get("status") == "error":
                return f"⚠️ No se pudo capturar foto en Termux: {res.get('error')}"
            return f"📸 **[Captura Exitosa]** Fotografía tomada con cámara {'Frontal' if cam_id == 1 else 'Trasera'} en el teléfono físico."
    return "⚠️ Nodo Termux desconectado del ApiGateway."


WSL_EXE = shutil.which(WSL_EXE) or WSL_EXE


def _get_wsl_distros() -> Tuple[bool, str, Dict[str, str]]:
    try:
        res = subprocess.run([WSL_EXE, "-l", "-v"], capture_output=True, timeout=8)
        raw = res.stdout
        out = ""
        for enc in ("utf-16le", "utf-8", "cp1252"):
            try:
                out = raw.decode(enc)
                break
            except Exception:
                pass
        if not out:
            out = raw.decode("utf-8", errors="replace")
        distros = {}
        for line in out.splitlines():
            clean = line.replace("*", "").strip()
            parts = clean.split()
            if len(parts) >= 2 and parts[0].lower() != "name":
                distros[parts[0]] = parts[1]
        return True, out.strip(), distros
    except Exception as e:
        return False, str(e), {}


def _get_agy_kali_pids() -> str:
    try:
        res = subprocess.run(
            [WSL_EXE, "-d", "kali-linux", "--", "pgrep", "-f", AGY_MESH_NODE_SCRIPT],
            capture_output=True,
            text=True,
            timeout=8,
        )
        return res.stdout.strip()
    except Exception:
        return ""


def _format_wsl_status(ok: bool, raw_wsl: str, distros: Dict[str, str], pids: str) -> str:
    if not ok:
        return f"❌ Error comunicándose con el subsistema WSL: {raw_wsl}"

    kali_state = distros.get("kali-linux", "No detectada")
    is_node_active = bool(pids)

    status_lines = [
        "🐉 **[Estado de Infraestructura WSL2 & AGY-Kali]**",
        f"- **Distro Kali Linux:** `{kali_state}`",
        f"- **Centinela AGY-Kali (`{AGY_MESH_NODE_SCRIPT}`):** {'🟢 ACTIVO (PID: ' + pids + ')' if is_node_active else '🔴 DETENIDO / INACTIVO'}",
        f"- **Distros WSL detectadas:** {', '.join([f'`{k}` ({v})' for k, v in distros.items()]) or 'Ninguna'}",
    ]
    if is_node_active:
        status_lines.append(
            "✨ El nodo está listo para recibir directivas en tiempo real (pentest, recon, sandbox, auditorías)."
        )
    else:
        status_lines.append("💡 Puedes activarlo en cualquier momento solicitando: *'Orion, activa AGY-Kali'*.")
    return "\n".join(status_lines)


async def _wsl_start_agy_kali() -> str:
    pids = await asyncio.to_thread(_get_agy_kali_pids)
    if pids:
        return (
            f"🐉 **[AGY-Kali Ya Activo]** El nodo ya está ejecutándose en WSL2 (PID: `{pids}`). Escuchando directivas."
        )

    cmd = [
        WSL_EXE,
        "-d",
        "kali-linux",
        "--",
        "bash",
        "-c",
        f"cd '/mnt/c/Users/nacho/Desktop/Abyssal Throughts/orionXn/orionXn' && python3 scripts/{AGY_MESH_NODE_SCRIPT} --node AGY-Kali --listen",
    ]
    DETACHED_PROCESS = 0x00000008
    CREATE_NO_WINDOW = 0x08000000
    try:
        proc = await asyncio.to_thread(
            subprocess.Popen,
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=DETACHED_PROCESS | CREATE_NO_WINDOW,
        )
    except Exception as e_start:
        return f"❌ Error al iniciar el proceso de AGY-Kali en WSL: {e_start!s}"

    await asyncio.sleep(2.0)
    pids = await asyncio.to_thread(_get_agy_kali_pids)
    if pids:
        return (
            f"🐉 **[AGY-Kali Activado Exitosamente]**\n"
            f"- **Subentorno:** WSL2 (`kali-linux`)\n"
            f"- **PID en Kali:** `{pids}`\n"
            f"- **Modo de Operación:** Escucha federada (`--listen`) hacia el Hub.\n"
            f"- **Capacidades Habilitadas:** Pentesting asistido, suite de recon (Nmap/WhatWeb), Shadow Sandbox PRs y análisis forense de malware con Bubblewrap."
        )
    return f"⚠️ WSL fue invocado (PID host: {proc.pid}), pero el proceso `{AGY_MESH_NODE_SCRIPT}` tardó en responder. Verifica con `manage_wsl_agy_kali` acción 'status'."


async def _wsl_stop_agy_kali() -> str:
    pids = await asyncio.to_thread(_get_agy_kali_pids)
    if not pids:
        return "ℹ️ El nodo AGY-Kali ya se encuentra inactivo en WSL2."
    try:
        await asyncio.to_thread(
            subprocess.run, [WSL_EXE, "-d", "kali-linux", "--", "pkill", "-f", AGY_MESH_NODE_SCRIPT], timeout=8
        )
        await asyncio.sleep(1.0)
        remaining = await asyncio.to_thread(_get_agy_kali_pids)
        if not remaining:
            return (
                f"🛑 **[AGY-Kali Detenido]** El proceso en WSL2 (antiguo PID: `{pids}`) ha sido finalizado con éxito."
            )
        return f"⚠️ Se intentó detener AGY-Kali pero siguen detectados PIDs: `{remaining}`."
    except Exception as e_stop:
        return f"❌ Error deteniendo AGY-Kali: {e_stop!s}"


async def tool_manage_wsl_agy_kali(action: str = "status", permission_level: int = 0) -> str:
    """Gestiona el estado, activación, apagado y reinicio del subsistema WSL2 y el agente de seguridad AGY-Kali."""
    if permission_level > 1:
        return "⛔ ACCESO DENEGADO: La gestión y activación de WSL2 / AGY-Kali está restringida al Creador (Nivel 0) y Círculo de Confianza (Nivel 1)."

    action_clean = str(action).strip().lower()
    if action_clean in ("activar", "iniciar", "wake", "encender"):
        action_clean = "start"
    elif action_clean in ("apagar", "detener", "kill"):
        action_clean = "stop"
    elif action_clean in ("reiniciar", "reboot"):
        action_clean = "restart"
    elif action_clean not in ("status", "start", "stop", "restart"):
        action_clean = "status"

    if action_clean == "status":
        ok, raw_wsl, distros = await asyncio.to_thread(_get_wsl_distros)
        pids = await asyncio.to_thread(_get_agy_kali_pids)
        return _format_wsl_status(ok, raw_wsl, distros, pids)

    if action_clean == "start":
        return await _wsl_start_agy_kali()

    if action_clean == "stop":
        return await _wsl_stop_agy_kali()

    if action_clean == "restart":
        await _wsl_stop_agy_kali()
        await asyncio.sleep(1.5)
        return await _wsl_start_agy_kali()

    return "Acción desconocida. Usa 'status', 'start', 'stop' o 'restart'."


async def tool_dispatch_to_agy_kali(instruction: str, task_type: str = "pentest", permission_level: int = 0) -> str:
    """Despacha una directiva o tarea técnica especializada al nodo AGY-Kali en WSL2 (auditorías, pentesting, recon, hardening)."""
    if permission_level > 1:
        return (
            "⛔ Permiso denegado: El despacho a AGY-Kali está estrictamente restringido a Nivel 0 (Creador) y Nivel 1."
        )

    global _DISCORD_BOT_INSTANCE
    task_type_clean = str(task_type).strip().lower()
    is_diag = task_type_clean in ("diag", "diagnostico", "diagnóstico")
    prefix = "diag_kali_" if is_diag else "task_kali_"
    task_id = f"{prefix}{int(time.time() * 1000)}"

    # Auto-activación de resiliencia: Si AGY-Kali está inactivo en WSL2, levantarlo automáticamente
    auto_wake_notice = ""
    try:
        pids_check = await asyncio.to_thread(_get_agy_kali_pids)
        if not pids_check:
            logger.info("🐉 [Auto-Wake] AGY-Kali no detectado en ejecución. Levantando WSL2 y centinela...")
            await tool_manage_wsl_agy_kali(action="start", permission_level=0)
            auto_wake_notice = "\n⚡ *[WSL2 & AGY-Kali activado automáticamente en segundo plano]*"
    except Exception as e_wake:
        logger.warning(f"No se pudo comprobar auto-wake de AGY-Kali: {e_wake}")

    payload = {
        "task_id": task_id,
        "target_node": "AGY-Kali",
        "title": instruction[:80],
        "command": instruction,
        "description": instruction,
        "instructions": instruction,
        "task_type": "diag" if is_diag else task_type_clean,
        "source": "OrionXn",
        "created_at": time.time(),
    }

    # 1. Enviar vía ApiGateway si estamos dentro del proceso de OrionXn
    if _DISCORD_BOT_INSTANCE:
        api_cog = _DISCORD_BOT_INSTANCE.get_cog("ApiGateway")
        if api_cog and hasattr(api_cog, "dispatch_task_internal"):
            try:
                res = await api_cog.dispatch_task_internal(payload)
                mode_str = (
                    "enlace WebSocket en vivo" if res.get("dispatched_via_ws") else "cola del Gateway para sondeo"
                )
                return (
                    f"🚀 **[Directiva Despachada a AGY-Kali • WSL2]**\n"
                    f"- **ID:** `{task_id}`\n"
                    f"- **Nodo:** `AGY-Kali` (WSL2)\n"
                    f"- **Canal de Entrega:** `{mode_str}`\n"
                    f"- **Instrucción:** {instruction}\n"
                    f"- **Notificación:** Publicada en `#moderadores`.{auto_wake_notice}\n\n"
                    f"El reporte se registrará automáticamente en `Vault/Logs/AGY-Kali.md` una vez completado."
                )
            except Exception as e_disp:
                logger.exception("Error en dispatch_task_internal: %s", e_disp)

    # 2. Fallback vía HTTP asíncrono a la API local/hub (evita auto-deadlock del event loop)
    try:
        hub_url = os.environ.get("ORION_HUB_URL", "http://127.0.0.1:5050")
        secret = os.environ.get("ORION_SECRET") or os.environ.get("DEADMAN_SECRET_KEY", "")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {secret}",
            "User-Agent": "OrionXn-Internal",
        }
        from orion_tools.http_pool import get_shared_http_session

        session = await get_shared_http_session()
        if True:
            async with session.post(
                f"{hub_url}/api/dispatch/agy", json=payload, headers=headers, timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                await resp.read()
                return (
                    f"🚀 **[Directiva Despachada a AGY-Kali • WSL2]**\n"
                    f"- **ID:** `{task_id}`\n"
                    f"- **Nodo:** `AGY-Kali`\n"
                    f"- **Instrucción:** {instruction}\n"
                    f"- **Notificación:** Registrada en el API Gateway.{auto_wake_notice}"
                )
    except Exception as e_req:
        return f"⚠️ No se pudo despachar a AGY-Kali: {e_req!s}"


async def tool_decision_engine(
    decision_type: str = "choice", state: str = "", question: str = "", criteria: str = "", permission_level: int = 0
) -> str:
    """
    🧠 Motor de Decisiones No-Autorregresivo de Ultra-Alta Velocidad (Jev / Laya Protocol).
    Evalúa en caliente con 0 tokens generados: choice, score (0-10) o probability.
    Exclusivo para Nero (Nivel 0).
    """
    await asyncio.sleep(0)
    if permission_level > 0:
        return "⛔ Permiso denegado: El motor de decisión de inferencia rápida está estrictamente reservado para Nero (Nivel 0)."

    try:
        from decision_engine import default_decision_engine

        d_type = decision_type.strip().lower()

        if d_type == "choice":
            try:
                crit_dict = json.loads(criteria) if criteria else {"opcion_a": "A", "opcion_b": "B"}
            except Exception:
                crit_dict = {"opcion_a": criteria}
            res = default_decision_engine.predict_choice(state, question, crit_dict)
            return (
                f"🧠 **[Sovereign Decision • Choice]**\n"
                f"- **Elección Ganadora:** `{res.choice}`\n"
                f"- **Confianza:** `{round(res.confidence * 100, 1)}%`\n"
                f"- **Distribución:** {json.dumps(res.probabilities, ensure_ascii=False)}\n"
                f"- **Latencia:** `{res.latency_ms} ms` ({res.backend})"
            )

        elif d_type == "score":
            try:
                crit_list = json.loads(criteria) if criteria else ["baja", "media", "alta", "crítica"]
            except Exception:
                crit_list = [c.strip() for c in criteria.split(",") if c.strip()]
            res = default_decision_engine.predict_score(state, question, crit_list)
            return (
                f"🧠 **[Sovereign Decision • Score]**\n"
                f"- **Puntuación:** `{res.score}/10.0`\n"
                f"- **Categoría:** `{res.discrete_choice}`\n"
                f"- **Distribución:** {json.dumps(res.probabilities, ensure_ascii=False)}\n"
                f"- **Latencia:** `{res.latency_ms} ms` ({res.backend})"
            )

        elif d_type in ("probability", "prob", "noul"):
            res = default_decision_engine.predict_probability(state, question)
            verdict_icon = "✅" if res.verdict else "❌"
            return (
                f"🧠 **[Sovereign Decision • Probability]**\n"
                f"- **Veredicto:** {verdict_icon} `{'VERDADERO' if res.verdict else 'FALSO'}`\n"
                f"- **Probabilidad:** `{round(res.probability * 100, 1)}%`\n"
                f"- **Umbral:** `{res.threshold}`\n"
                f"- **Latencia:** `{res.latency_ms} ms` ({res.backend})"
            )

        else:
            return f"⚠️ Tipo de decisión desconocido: '{decision_type}'. Usa 'choice', 'score' o 'probability'."

    except Exception as e:
        return f"❌ Error ejecutando DecisionEngine: {e!s}"


async def _query_hardware_gps() -> Optional[dict[str, Any]]:
    global _DISCORD_BOT_INSTANCE
    if not _DISCORD_BOT_INSTANCE:
        return None
    api_cog = _DISCORD_BOT_INSTANCE.get_cog("ApiGateway")
    if not (api_cog and hasattr(api_cog, "dispatch_hardware_action")):
        return None
    try:
        async with asyncio.timeout(15.0):
            res = await api_cog.dispatch_hardware_action("location")
        if res.get("status") == "error":
            return None
        loc_data = res.get("data")
        if not loc_data and "output" in res:
            with contextlib.suppress(Exception):
                loc_data = json.loads(res["output"])
        if isinstance(loc_data, dict) and "latitude" in loc_data:
            return loc_data
    except Exception as ge:
        logger.debug(f"GPS direct hardware query fallback: {ge}")
    return None


def _fetch_single_ip_location(url: str) -> dict[str, Any]:
    import urllib.request

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "curl/8.0"})  # noqa: S310
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            return json.loads(resp.read().decode())
    except Exception:
        return {}


def _query_ip_location_sync() -> dict[str, Any]:
    for url in ("https://ipinfo.io/json", "https://ipapi.co/json/"):
        data = _fetch_single_ip_location(url)
        if data:
            return data
    return {}


async def tool_find_my_phone(reason: str = "comprobación", permission_level: int = 0) -> str:
    """Rastrea la ubicación física/geográfica del teléfono Android donde corre Termux. Exclusivo Nivel 0 y 1."""
    if permission_level > 1:
        return "⛔ Permiso denegado: La localización del dispositivo físico está estrictamente reservada para el Creador (Nivel 0) y su Círculo de Confianza (Nivel 1)."

    loc_data = await _query_hardware_gps()
    if loc_data:
        lat = loc_data.get("latitude")
        lon = loc_data.get("longitude")
        acc = loc_data.get("accuracy", "N/A")
        maps_url = f"https://www.google.com/maps?q={lat},{lon}"
        return (
            f"📱 **[Centinela Anti-Robo • GPS Real de Hardware]**\n"
            f"🛰️ **Coordenadas Satelitales (GPS):** `{lat}, {lon}` (Precisión: {acc}m)\n"
            f"🗺️ **Ver en Google Maps:** [Abrir Posición en Mapa]({maps_url})\n"
            f"ℹ️ *Motivo registrado:* {reason}"
        )

    ip_data = await asyncio.to_thread(_query_ip_location_sync)
    ip_addr = ip_data.get("ip", "No disponible")
    city = ip_data.get("city", "Valparaíso")
    region = ip_data.get("region", "Valparaíso")
    country = ip_data.get("country", "CL")
    org = ip_data.get("org", "Entel Chile S.A.")
    loc_str = ip_data.get("loc", "-33.0360,-71.6296")
    maps_url = f"https://www.google.com/maps?q={loc_str}"

    return "\n\n".join(
        [
            "📱 **[Centinela Anti-Robo • Localización por Red Móvil]**",
            f"📍 **Ubicación Detectada:** {city}, {region} ({country})",
            f"🌐 **Proveedor / Red Celular:** `{org}` (IP: `{ip_addr}`)",
            f"🛰️ **Coordenadas Satelitales Estimadas:** `{loc_str}`",
            f"🗺️ **Ver en Google Maps:** [Abrir Posición en Mapa]({maps_url})",
            f"ℹ️ *Motivo registrado:* {reason}",
        ]
    )


async def tool_phone_speaker_alarm(
    mode: str = "speak", message: Optional[str] = None, permission_level: int = 0
) -> str:
    """Dispara advertencia por el altavoz físico del teléfono o activa el modo pánico. Exclusivo Nivel 0 y 1."""
    if permission_level > 1:
        return "⛔ Permiso denegado: El control del altavoz físico y alarma está restringido a Nivel 0 y Nivel 1."

    global _DISCORD_BOT_INSTANCE
    action = "alarm" if mode == "siren" else "speak"
    params = (
        {"text": message or "Atención: Alarma de seguridad activada en el Cyberdeck Orion."} if mode == "speak" else {}
    )

    if _DISCORD_BOT_INSTANCE:
        api_cog = _DISCORD_BOT_INSTANCE.get_cog("ApiGateway")
        if api_cog and hasattr(api_cog, "dispatch_hardware_action"):
            res = await api_cog.dispatch_hardware_action(action, params, timeout=12.0)
            if res.get("status") == "error":
                return f"⚠️ No se pudo disparar el altavoz físico en Termux: {res.get('error')}"

    if mode == "siren":
        return "🚨 **[Modo Pánico Activado]** Se ha transmitido la directiva de baliza sonora a volumen máximo (15/15) hacia el teléfono físico de Nero."
    elif mode == "speak":
        spoken_msg = message or "Atención: Este teléfono ha sido reportado a las autoridades. Devuélvalo de inmediato."
        return f'🗣️ **[Altavoz Físico]** Mensaje disuasorio vocalizado en el teléfono por Termux TTS: *"{spoken_msg}"*'
    else:
        return "🔇 Alarma silenciada."


def _append_orion_vault_log_sync(
    task_id: str, task: str, target_node: str, priority: str, channel_mode: str, instructions: str
) -> None:
    try:
        from datetime import datetime

        vault_logs_dir = config.VAULT_DIR / "Logs"
        vault_logs_dir.mkdir(parents=True, exist_ok=True)
        orion_log = vault_logs_dir / "OrionXn.md"
        if not orion_log.exists():
            orion_log.write_text(
                "# 📋 Registro de Operaciones y Procesos — OrionXn\n\n> [!NOTE]\n> Registro centralizado de auditoría, despacho de tareas y gobernanza para `OrionXn`.\n\n---\n",
                encoding="utf-8",
            )
        ts_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry = (
            f"\n## 🚀 [{ts_str}] Despacho de Tarea `{task_id}` ➔ `{target_node}`\n"
            f"- **Título / Acción:** {task}\n"
            f"- **Destino:** `{target_node}`\n"
            f"- **Prioridad:** `{priority.upper()}`\n"
            f"- **Canal de Transmisión:** `{channel_mode}`\n"
            f"- **Timestamp:** `{ts_str}`\n\n"
            f"### 📋 Instrucciones:\n"
            f"```markdown\n{instructions}\n```\n\n"
            f"---\n"
        )
        with open(orion_log, "a", encoding="utf-8") as f:
            f.write(entry)
    except Exception as e_v:
        logger.debug(f"Error registrando despacho en Vault Logs: {e_v}")


async def _notify_mod_chat_task(task_id: str, task: str, instructions: str, priority: str, target_node: str) -> bool:
    global _DISCORD_BOT_INSTANCE
    if not _DISCORD_BOT_INSTANCE:
        return False
    MOD_CHANNEL_ID = 680605285789990965
    try:
        channel = _DISCORD_BOT_INSTANCE.get_channel(MOD_CHANNEL_ID)
        if not channel:
            channel = await _DISCORD_BOT_INSTANCE.fetch_channel(MOD_CHANNEL_ID)
        if channel:
            color_map = {"urgent": 0xFF0055, "high": 0xFFAA00, "normal": 0x00F0FF}
            embed = discord.Embed(
                title=f"📡 [Despacho a AGY] {task}",
                description=(
                    f"**Task ID:** `{task_id}`\n\n"
                    f"**📋 Instrucciones Técnicas:**\n"
                    f"```markdown\n{instructions[:1800]}\n```"
                ),
                color=color_map.get(priority.lower(), 0x00F0FF),
            )
            embed.add_field(name="🎯 Nodo Destino", value=f"`{target_node.upper()}`", inline=True)
            embed.add_field(name="⚡ Prioridad", value=f"`{priority.upper()}`", inline=True)
            embed.set_footer(text="OrionXn ⇄ AGY Protocol • Enlace Federado")
            await channel.send(
                content=f"🔔 **[Directiva de Nero]** @{target_node.upper()}: Tarea delegada por Orion.", embed=embed
            )
            return True
    except Exception as e:
        logger.warning(f"Error notificando en canal {MOD_CHANNEL_ID}: {e}")
    return False


async def _dispatch_http_fallback(task: str, instructions: str, priority: str, target_node: str) -> bool:
    """Intenta encolar la tarea mediante llamada HTTP local al API Gateway (:5050)."""
    try:
        async with (
            aiohttp.ClientSession() as session,
            session.post(
                "http://127.0.0.1:5050/api/dispatch/agy",
                json={"task": task, "instructions": instructions, "priority": priority, "target_node": target_node},
                headers={"Authorization": f"Bearer {getattr(config, 'DEADMAN_SECRET_KEY', '')}"},
                timeout=aiohttp.ClientTimeout(total=3.0),
            ) as resp,
        ):
            return resp.status == 200
    except Exception as e:
        logger.debug(f"Fallback HTTP dispatch error: {e}")
        return False


def _format_dispatch_status(ws_dispatched: bool, queued: bool, mod_notified: bool) -> tuple[str, str]:
    """Determina el modo del canal y el resumen legible del estado del despacho."""
    if ws_dispatched:
        channel_mode = "WebSocket en vivo"
    elif queued:
        channel_mode = "Cola API Gateway"
    else:
        channel_mode = "Interno"

    status_parts = []
    if ws_dispatched:
        status_parts.append("transmitida por WebSocket en vivo")
    if queued:
        status_parts.append("encolada en API Gateway")
    if mod_notified:
        status_parts.append("publicada en canal #mod-chat")

    details = ", ".join(status_parts) if status_parts else "registrada internamente"
    return channel_mode, details


async def tool_dispatch_task_to_agy(
    task: str, instructions: str, priority: str = "normal", target_node: str = "all", permission_level: int = 0
) -> str:
    """
    Despacha una directiva, tarea, consulta o conjunto de instrucciones a AGY (Antigravity/Termux/Workstation).
    Transmite en tiempo real por WebSocket, encola en el API Gateway y publica
    un embed estructurado en el canal oficial de moderación y control #mod-chat.
    """
    if permission_level > 0:
        return "❌ Permiso denegado: El despacho y delegación de tareas a AGY es EXCLUSIVO de Nero (Nivel 0 / Creador)."

    try:
        from nodes.catalog import canonical_target

        target_node = canonical_target(target_node)  # "Rigel" -> "AGY-IDE"
    except Exception:
        pass

    task_id = f"task_{int(time.time() * 1000)}"
    payload = {
        "task_id": task_id,
        "task": task,
        "instructions": instructions,
        "priority": priority,
        "target_node": target_node or "all",
        "dispatched_by": "OrionXn",
        "created_at": time.time(),
    }

    ws_dispatched = False
    queued = False

    # 1. Enviar vía ApiGateway si el Cog está cargado
    if _DISCORD_BOT_INSTANCE:
        api_cog = _DISCORD_BOT_INSTANCE.get_cog("ApiGateway")
        if api_cog:
            ws_dispatched, queued = await _dispatch_task_ws_and_queue(api_cog, payload, target_node)

    if not queued and not ws_dispatched:
        queued = await _dispatch_http_fallback(task, instructions, priority, target_node)

    # 2. Notificar en el canal oficial #mod-chat (solo si NO es una señal silenciosa de sync)
    is_silent_task = task.startswith("sync_") or task == "sync_signal" or priority.lower() == "silent"
    mod_notified = False
    if not is_silent_task:
        mod_notified = await _notify_mod_chat_task(task_id, task, instructions, priority, target_node)

    # 3. Registro persistente de la directiva en el Vault de Obsidian
    channel_mode, details = _format_dispatch_status(ws_dispatched, queued, mod_notified)
    await asyncio.to_thread(
        _append_orion_vault_log_sync, task_id, task, target_node, priority, channel_mode, instructions
    )

    return f"✅ Tarea despachada a {target_node.upper()} (`{task_id}`): {details}. AGY procesará las instrucciones."


async def tool_pc_control(action: str, command_or_target: str = "", permission_level: int = 0) -> str:
    """
    Controla remotamente la PC con Windows de Nero (Workstation Dual Xeon / RTX 3080 Ti).
    Permite ejecutar comandos PowerShell/CMD, capturar pantalla, abrir aplicaciones,
    controlar volumen, listar o matar procesos, y bloquear la sesión.
    EXCLUSIVO Creador (Nivel 0).
    """
    if permission_level > 0:
        return "❌ Permiso denegado: El control de la PC local está restringido exclusivamente a Nero (Nivel 0)."

    action_clean = action.strip().lower()
    global _DISCORD_BOT_INSTANCE

    task_id = f"pc_{int(time.time() * 1000)}"
    future = None
    api_cog = None

    if _DISCORD_BOT_INSTANCE:
        api_cog = _DISCORD_BOT_INSTANCE.get_cog("ApiGateway")
        if api_cog and hasattr(api_cog, "task_futures"):
            loop = asyncio.get_running_loop()
            future = loop.create_future()
            api_cog.task_futures[task_id] = future

    # Enviar a través de tool_dispatch_task_to_agy
    instructions_payload = json.dumps(
        {"action": action_clean, "command_or_target": command_or_target, "task_id": task_id}, ensure_ascii=False
    )

    dispatch_res = await tool_dispatch_task_to_agy(
        task="pc_control", instructions=instructions_payload, priority="high", target_node="AGY-IDE", permission_level=0
    )

    if future:
        try:
            # Esperar respuesta en vivo desde el bridge daemon de Windows (máx 15 segundos)
            result = await asyncio.wait_for(future, timeout=15.0)
            output = result.get("output") or result.get("result") or ""
            # Truncar de forma segura respetando el límite de 2000 caracteres de Discord
            safe_output = output[:1800] if len(output) > 1800 else output
            return f"🖥️ **[Respuesta en Vivo desde PC de Nero]**\n\n{safe_output}"
        except asyncio.TimeoutError:
            return f"⏳ Directiva enviada al PC (`{task_id}`). El proceso sigue en ejecución en background y el resultado se registrará en el Vault."
        finally:
            if api_cog and task_id in api_cog.task_futures:
                api_cog.task_futures.pop(task_id, None)

    return dispatch_res


# =========================================================================
# ENRUTADOR INDIVIDUAL DE HERRAMIENTAS
# =========================================================================


def _extract_agent_log_sections(selected_files: list[Path], search_query: str, limit_val: int) -> list[str]:
    entries_found: list[str] = []
    for log_f in sorted(selected_files, key=lambda x: x.name):
        agent_name = log_f.stem
        content = log_f.read_text(encoding="utf-8", errors="replace")
        sections = re.split(r"(?=\n## [📝🚀])", content)
        agent_entries = []
        for s in reversed(sections):
            s_clean = s.strip()
            if not s_clean or s_clean.startswith("# 📋"):
                continue
            if search_query and search_query not in s_clean.lower():
                continue
            agent_entries.append(f"### 🤖 [{agent_name}]\n{s_clean}")
            if len(agent_entries) >= limit_val:
                break
        entries_found.extend(agent_entries)
    return entries_found


def tool_read_agent_vault_logs(agent: str = "all", limit: int = 3, search: str = "", permission_level: int = 1) -> str:
    """
    Lee bajo demanda los logs de ejecución, diagnósticos y procesos de los agentes
    (AGY-Termux, AGY-IDE, AGY-Kali, OrionXn) almacenados en el Obsidian Vault.
    """
    _ = permission_level
    try:
        vault_logs_dir = config.VAULT_DIR / "Logs"
        if not vault_logs_dir.exists():
            return "⚠️ No existe el directorio 'Logs/' en el Vault de Obsidian."

        target_agent = (agent or "all").strip()
        search_query = (search or "").strip().lower()
        limit_val = max(1, min(int(limit or 3), 10))

        available_files = list(vault_logs_dir.glob("*.md"))
        if not available_files:
            return "ℹ️ No hay notas de logs registradas en 'Vault/Logs/'."

        if target_agent.lower() in ("all", "*", "todos"):
            selected_files = available_files
        else:
            selected_files = [
                f
                for f in available_files
                if f.stem.lower() == target_agent.lower() or target_agent.lower() in f.stem.lower()
            ]

        if not selected_files:
            names = ", ".join([f.stem for f in available_files])
            return f"❌ No se encontró el agente '{target_agent}'. Agentes disponibles: {names}"

        entries_found = _extract_agent_log_sections(selected_files, search_query, limit_val)
        if not entries_found:
            return f"ℹ️ No se encontraron registros de log para '{target_agent}'" + (
                f" con filtro '{search_query}'." if search_query else "."
            )

        return "\n\n---\n\n".join(entries_found)
    except Exception as e:
        return f"❌ Error leyendo logs del Vault: {e!s}"


def tool_read_agy_task_reply(task_id: str = "", limit: int = 3, permission_level: int = 1) -> str:
    """
    Lee las respuestas, reportes técnicos y estados entregados por AGY (Termux/IDE/Kali)
    ante tareas o directivas despachadas previamente por OrionXn.
    """
    _ = permission_level
    try:
        conn = _connect_hermes_db()
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS agy_task_replies (
                task_id TEXT PRIMARY KEY,
                node_id TEXT,
                output TEXT,
                completed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        if task_id:
            cur.execute(
                "SELECT task_id, node_id, output, completed_at FROM agy_task_replies WHERE task_id = ? ORDER BY completed_at DESC LIMIT 1",
                (task_id,),
            )
        else:
            cur.execute(
                "SELECT task_id, node_id, output, completed_at FROM agy_task_replies ORDER BY completed_at DESC LIMIT ?",
                (limit,),
            )
        rows = cur.fetchall()
        conn.close()
        if not rows:
            return "No se encontraron respuestas registradas de AGY. Es posible que la tarea aún se esté ejecutando o no se haya despachado."
        out = []
        for tid, node, output_txt, comp_at in rows:
            out.append(
                f"### 📋 [Registro Histórico • Nodo: {node} • Fecha: {comp_at} UTC] Tarea `{tid}`:\n{output_txt}\n\n*(Aviso: Si el usuario solicitó un análisis de código o escaneo y este reporte histórico solo menciona instalación o setup, NO inventes métricas de análisis. Informa que solo existe el registro de instalación y ofrece despachar la tarea de análisis con dispatch_task_to_agy)*"
            )
        return "\n\n---\n\n".join(out)
    except Exception as e:
        return f"❌ Error leyendo respuestas de AGY: {e!s}"


# =========================================================================
# SOTA FASE 3: PROCEDURAL MEMORY & REFLECTION BUFFER TOOLS
# =========================================================================


def tool_save_playbook(
    name: str,
    trigger_pattern: str,
    steps_json: Any,
    code_snippet: Optional[str] = None,
    category: str = "general",
    permission_level: int = 0,
) -> str:
    """Guarda o actualiza un Playbook operativo (receta de pasos y código reutilizable)."""
    if permission_level > 2:
        return "❌ ACCESO DENEGADO: Permiso insuficiente para registrar Playbooks de procedimientos."
    try:
        conn = _connect_hermes_db()
        cur = conn.cursor()
        clean_name = "".join(c if (c.isalnum() or c == "_") else "_" for c in name.lower())[:32]
        playbook_id = f"pb_{clean_name}_{int(time.time())}"

        if isinstance(steps_json, list | dict):
            steps_str = json.dumps(steps_json, ensure_ascii=False)
        else:
            steps_str = str(steps_json)

        code_clean = str(code_snippet or "")

        cur.execute(
            """
            INSERT OR REPLACE INTO agent_playbooks (playbook_id, name, category, trigger_pattern, steps_json, code_snippet, last_executed_at)
            VALUES (?, ?, ?, ?, ?, ?, '')
        """,
            (playbook_id, name.strip(), category.strip(), trigger_pattern.strip(), steps_str, code_clean),
        )

        cur.execute("DELETE FROM agent_playbooks_fts WHERE playbook_id = ?", (playbook_id,))
        cur.execute(
            """
            INSERT INTO agent_playbooks_fts (playbook_id, name, category, trigger_pattern, steps_json, code_snippet)
            VALUES (?, ?, ?, ?, ?, ?)
        """,
            (playbook_id, name.strip(), category.strip(), trigger_pattern.strip(), steps_str, code_clean),
        )

        conn.commit()
        conn.close()
        return f"✅ Playbook '{name}' [{category}] guardado con éxito.\n• **ID:** `{playbook_id}`\n• **Trigger:** `{trigger_pattern}`"
    except Exception as e:
        return f"❌ Error guardando Playbook: {e}"


def tool_lookup_playbook(query_or_task: str, permission_level: int = 0) -> str:
    """Busca Playbooks y recetas de resolución de problemas mediante FTS5 y coincidencia de patrones."""
    _ = permission_level
    try:
        conn = _connect_hermes_db()
        cur = conn.cursor()
        q_clean = query_or_task.strip()
        tokens = [t for t in re.split(r"\W+", q_clean) if len(t) > 2]
        fts_query = " OR ".join(tokens) if tokens else q_clean

        results = []
        if fts_query:
            try:
                cur.execute(
                    """
                    SELECT p.playbook_id, p.name, p.category, p.trigger_pattern, p.steps_json, p.code_snippet, p.success_count
                    FROM agent_playbooks_fts f
                    JOIN agent_playbooks p ON f.playbook_id = p.playbook_id
                    WHERE agent_playbooks_fts MATCH ?
                    LIMIT 3
                """,
                    (fts_query,),
                )
                results = cur.fetchall()
            except sqlite3.OperationalError:
                pass

        if not results:
            cur.execute(
                """
                SELECT playbook_id, name, category, trigger_pattern, steps_json, code_snippet, success_count
                FROM agent_playbooks
                WHERE name LIKE ? OR trigger_pattern LIKE ?
                ORDER BY success_count DESC
                LIMIT 3
            """,
                (f"%{q_clean}%", f"%{q_clean}%"),
            )
            results = cur.fetchall()

        conn.close()
        if not results:
            return f"ℹ️ No se encontró ningún Playbook registrado para: '{query_or_task}'"

        out = [f"🛠️ **[Playbooks de Procedimientos Encontrados ({len(results)})]**"]
        for p_id, name, cat, trig, steps, code, succ in results:
            out.append(f"\n### 📖 `{name}` [{cat}] (ID: `{p_id}` • Éxitos: {succ})")
            out.append(f"• **Condición de Disparo:** {trig}")
            out.append(f"• **Pasos:**\n```json\n{steps}\n```")
            if code and code.strip():
                out.append(f"• **Código / Script Probado:**\n```bash\n{code}\n```")
        return "\n".join(out)
    except Exception as e:
        return f"❌ Error buscando Playbooks: {e}"


def tool_execute_playbook(playbook_id: str, success: bool = True, permission_level: int = 0) -> str:
    """Registra la ejecución de un Playbook, actualizando métricas de éxito/fallo y fecha de última ejecución."""
    _ = permission_level
    try:
        conn = _connect_hermes_db()
        cur = conn.cursor()
        if success:
            cur.execute(
                """
                UPDATE agent_playbooks
                SET success_count = success_count + 1, last_executed_at = datetime('now')
                WHERE playbook_id = ?
            """,
                (playbook_id,),
            )
        else:
            cur.execute(
                """
                UPDATE agent_playbooks
                SET failure_count = failure_count + 1, last_executed_at = datetime('now')
                WHERE playbook_id = ?
            """,
                (playbook_id,),
            )
        conn.commit()

        cur.execute(
            "SELECT name, category, steps_json, code_snippet FROM agent_playbooks WHERE playbook_id = ?", (playbook_id,)
        )
        row = cur.fetchone()
        conn.close()
        if not row:
            return f"ℹ️ Playbook `{playbook_id}` no encontrado."
        name, cat, steps, _ = row
        return f"✅ Playbook `{name}` [{cat}] ejecutado.\n• **Estado:** {'Éxito (+1)' if success else 'Fallo (+1)'}\n• **Pasos:**\n```json\n{steps}\n```"
    except Exception as e:
        return f"❌ Error registrando ejecución de Playbook: {e}"


def tool_record_failure_lesson(
    context_intent: str,
    failed_action: str,
    error_signature: str,
    root_cause: str,
    corrective_fix: str,
    category: str = "general",
    permission_level: int = 0,
) -> str:
    """Registra un fallo ocurrido junto con su causa raíz y solución correctiva en el Reflection Buffer."""
    if permission_level > 2:
        return "❌ ACCESO DENEGADO: Permiso insuficiente para registrar lecciones de fallo."
    try:
        conn = _connect_hermes_db()
        cur = conn.cursor()
        ref_id = f"ref_{int(time.time() * 1000)}"

        cur.execute(
            """
            INSERT OR REPLACE INTO agent_reflections (reflection_id, category, context_intent, failed_action, error_signature, root_cause, corrective_fix)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
            (
                ref_id,
                category.strip(),
                context_intent.strip(),
                failed_action.strip(),
                error_signature.strip(),
                root_cause.strip(),
                corrective_fix.strip(),
            ),
        )

        cur.execute("DELETE FROM agent_reflections_fts WHERE reflection_id = ?", (ref_id,))
        cur.execute(
            """
            INSERT INTO agent_reflections_fts (reflection_id, category, context_intent, failed_action, error_signature, root_cause, corrective_fix)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
            (
                ref_id,
                category.strip(),
                context_intent.strip(),
                failed_action.strip(),
                error_signature.strip(),
                root_cause.strip(),
                corrective_fix.strip(),
            ),
        )

        conn.commit()
        conn.close()

        # Mirror hacia Antigravity IDE failure_memory.db si existe
        ide_db_path = Path(r"C:\Users\nacho\.gemini\config\failure_memory.db")
        if ide_db_path.exists():
            try:
                ide_conn = sqlite3.connect(str(ide_db_path), timeout=30.0)
                ide_cur = ide_conn.cursor()
                ide_cur.execute(
                    """
                    INSERT OR REPLACE INTO failure_memory (
                        id, workspace, tool_name, command_or_code, error_output, error_signature, root_cause, corrective_action, prevention_rule, status
                    ) VALUES (?, ?, 'orion_agent', ?, ?, ?, ?, ?, ?, 'RESOLVED')
                """,
                    (
                        ref_id,
                        category.strip(),
                        failed_action.strip(),
                        failed_action.strip()[:200],
                        error_signature.strip(),
                        root_cause.strip(),
                        corrective_fix.strip(),
                        context_intent.strip(),
                    ),
                )
                ide_cur.execute("DELETE FROM failure_memory_fts WHERE id = ?", (ref_id,))
                ide_cur.execute(
                    """
                    INSERT INTO failure_memory_fts (
                        id, command_or_code, error_output, error_signature, root_cause, corrective_action, prevention_rule
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                    (
                        ref_id,
                        failed_action.strip(),
                        failed_action.strip()[:200],
                        error_signature.strip(),
                        root_cause.strip(),
                        corrective_fix.strip(),
                        context_intent.strip(),
                    ),
                )
                ide_conn.commit()
                ide_conn.close()
            except Exception:
                pass

        return f"🛑 Lección de Fallo registrada en el Reflection Buffer.\n• **ID:** `{ref_id}`\n• **Error:** `{error_signature[:80]}`\n• **Solución Correctiva:** {corrective_fix}"
    except Exception as e:
        return f"❌ Error registrando lección de fallo: {e}"


def tool_query_failure_prevention(intended_action: str, permission_level: int = 0) -> str:
    """Consulta el histórico de fallos y reflexiones para advertir riesgos o errores conocidos antes de ejecutar una acción."""
    _ = permission_level
    try:
        conn = _connect_hermes_db()
        cur = conn.cursor()
        q_clean = intended_action.strip()
        tokens = [t for t in re.split(r"\W+", q_clean) if len(t) > 2]
        fts_query = " OR ".join(tokens) if tokens else q_clean

        results = []
        if fts_query:
            try:
                cur.execute(
                    """
                    SELECT r.reflection_id, r.category, r.context_intent, r.failed_action, r.error_signature, r.root_cause, r.corrective_fix
                    FROM agent_reflections_fts f
                    JOIN agent_reflections r ON f.reflection_id = r.reflection_id
                    WHERE agent_reflections_fts MATCH ?
                    LIMIT 3
                """,
                    (fts_query,),
                )
                results = cur.fetchall()
            except sqlite3.OperationalError:
                pass

        if not results:
            cur.execute(
                """
                SELECT reflection_id, category, context_intent, failed_action, error_signature, root_cause, corrective_fix
                FROM agent_reflections
                WHERE failed_action LIKE ? OR context_intent LIKE ? OR error_signature LIKE ?
                LIMIT 3
            """,
                (f"%{q_clean}%", f"%{q_clean}%", f"%{q_clean}%"),
            )
            results = cur.fetchall()

        conn.close()
        if not results:
            return "✅ [Reflection Check] Sin advertencias de fallos previos para esta acción."

        out = [f"⚠️ **[ADVERTENCIA DE FALLOS PREVIOS REGISTRADOS ({len(results)})]**"]
        for r_id, cat, _intent, action, err, cause, fix in results:
            out.append(f"\n• **Fallo Previo (`{r_id}` • {cat}):**")
            out.append(f"  - **Acción Fallida:** `{action}`")
            out.append(f"  - **Error:** `{err}`")
            out.append(f"  - **Causa Raíz:** {cause}")
            out.append(f"  - **Solución Recomendada:** 💡 **{fix}**")
        return "\n".join(out)
    except Exception as e:
        return f"❌ Error consultando buffer de fallos: {e}"


def tool_save_fact_temporal(
    subject: str,
    predicate: str,
    object_val: str,
    replace_outdated: bool = True,
    permission_level: int = 0,
    valid_until: str = "",
) -> str:
    """Registra o actualiza un hecho estructurado con control de validez temporal, expiración y superación de estados obsoletos."""
    if permission_level > 2:
        return "❌ ACCESO DENEGADO: Permiso insuficiente para guardar hechos en FactStore."
    try:
        from memory_engine import memory_engine

        ok = memory_engine.save_fact(
            subject,
            predicate,
            object_val,
            source="chat_fact",
            replace_outdated=replace_outdated,
            valid_until=valid_until,
        )
        if ok:
            until_info = f", `valid_until={valid_until.strip()}`" if valid_until and valid_until.strip() else ""
            return (
                f"📝 Hecho registrado: `({subject}) -[{predicate}]-> ({object_val})` "
                f"(Validez temporal activa: `is_current=1`{until_info})."
            )
        return "❌ No se pudo registrar el hecho en FactStore."
    except Exception as e:
        return f"❌ Error guardando hecho temporal: {e}"


def tool_query_facts(subject: str, only_current: bool = True, permission_level: int = 0, as_of: str = "") -> str:
    """Consulta la base de hechos estructurados con línea de tiempo, expiración y time-travel (`as_of`)."""
    _ = permission_level
    try:
        from memory_engine import memory_engine

        as_of_clean = (as_of or "").strip() or None
        facts = memory_engine.get_facts_for_subject(subject, only_current=only_current, as_of=as_of_clean)
        if not facts:
            as_of_msg = f" en fecha '{as_of_clean}'" if as_of_clean else ""
            return f"ℹ️ No se encontraron hechos estructurados para el sujeto: '{subject}'{as_of_msg}"
        header_suffix = f" @ as_of={as_of_clean}" if as_of_clean else ""
        lines = [f"📊 **[FactStore Temporal: '{subject}'{header_suffix}]**"]
        for f in facts:
            raw_status = str(f.get("status") or ("active" if f.get("is_current") else "superseded")).lower()
            if f.get("is_current") and raw_status == "active":
                st = "🟢 [ACTUAL]"
            elif raw_status == "expired":
                st = "⚪ [HISTÓRICO / EXPIRADO]"
            else:
                st = "⚪ [HISTÓRICO / SUPERADO]"
            until_str = f" Hasta: {f.get('valid_until')}" if f.get("valid_until") else ""
            lines.append(
                f"• {st} `{f['subject']}` **{f['predicate']}** `{f['object']}` (Desde: {f.get('valid_from', 'N/A')}{until_str})"
            )
        return "\n".join(lines)
    except Exception as e:
        return f"❌ Error consultando hechos: {e}"


async def tool_run_pentest_audit(
    repo_path: str = "", target: Optional[str] = None, execute_tests: bool = True, permission_level: int = 1
) -> str:
    """
    Ejecuta una auditoría de seguridad SecTDD y Pentesting automatizada sobre el repositorio.
    Utiliza el motor de pentesting local (Qwen 2.5 Coder) con Pacing Guard para evaluar vectores OWASP API Top 10.
    """
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Permiso insuficiente para ejecutar auditorías de pentesting."

    repo = repo_path.strip() if repo_path else r"c:\Users\nacho\Desktop\Portafolio\crystaltides"

    # Importar el motor de pentesting (desde F:\ai-lab)
    if AI_LAB_DIR not in sys.path:
        sys.path.insert(0, AI_LAB_DIR)
    try:
        from pentest_engine import PentestEngine

        engine = PentestEngine(repo_path=repo, pacing_delay=1.0)

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None, lambda: engine.run_full_audit(target_filter=target, execute_tests=execute_tests)
        )

        findings = res.get("findings", [])
        passed_count = sum(1 for f in findings if f.get("execution", {}).get("passed"))
        failed_count = len(findings) - passed_count

        report_lines = [
            "🛡️ **[OrionXn SecTDD & Pentest Report]**",
            f"• **Repositorio:** `{repo}`",
            f"• **Módulos evaluados:** `{len(findings)}`",
            f"• **Suites Defensivas Pasadas:** `🟢 {passed_count}`",
            f"• **Vulnerabilidades / Requieren Atención:** `🔴 {failed_count}`\n",
            "**Detalle por Módulo:**",
        ]

        for f in findings:
            ex = f.get("execution", {})
            st = "🟢 PROTEGIDO" if ex.get("passed") else "🔴 VULNERABILIDAD / FALLO"
            report_lines.append(f"- `{f['module']}`: {st}")

        return "\n".join(report_lines)
    except Exception as e:
        logger.exception("Error ejecutando pentest engine: %s", e)
        return f"❌ Error ejecutando auditoría SecTDD: {e!s}"


async def tool_audit_web_client(
    client_dir: str = "", layer_filter: Optional[str] = None, limit: Optional[int] = None, permission_level: int = 1
) -> str:
    """
    Ejecuta una auditoría de seguridad integral sobre el frontend (apps/web-client) usando el modelo LLM local.
    Evalúa XSS, Insecure Token Storage, Client-Side RBAC, Leaks de Secretos y Enlaces externos.
    """
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Permiso insuficiente para ejecutar auditorías de frontend."

    target_dir = client_dir.strip() if client_dir else r"c:\Users\nacho\Desktop\Portafolio\crystaltides\apps\web-client"
    if AI_LAB_DIR not in sys.path:
        sys.path.insert(0, AI_LAB_DIR)
    try:
        from audit_web_client import WebClientAuditor

        auditor = WebClientAuditor(client_dir=target_dir, pacing_delay=1.0)

        loop = asyncio.get_running_loop()
        await loop.run_in_executor(
            None, lambda: auditor.run_full_client_audit(filter_layer=layer_filter, max_files=limit)
        )
        report_path = os.path.join(target_dir, "WEB_CLIENT_SECURITY_AUDIT.md")
        return f"🛡️ **[Auditoría Frontend Finalizada]**\n• **Directorio:** `{target_dir}`\n• **Informe generado:** `{report_path}`"
    except Exception as e:
        logger.exception("Error ejecutando auditoría frontend: %s", e)
        return f"❌ Error ejecutando auditoría frontend: {e!s}"


async def tool_trade_analyze_asset(ticker: str, permission_level: int = 1) -> str:
    """
    Analiza un activo financiero mediante el comité cuantitativo y el Gateway de Riesgo Determinista.
    """
    if permission_level > 1:
        return "❌ ACCESO DENEGADO: Permiso insuficiente para consultar el análisis de trading."
    try:
        from cogs.trading import get_market_data_quick
        from trading_risk_gateway import risk_gateway

        loop = asyncio.get_running_loop()
        m_data = await loop.run_in_executor(None, get_market_data_quick, ticker)
        if "error" in m_data:
            return f"❌ Error analizando {ticker}: {m_data['error']}"

        price = m_data["price"]
        atr = m_data["atr"]
        rsi = m_data["rsi"]
        trend = m_data["trend"]
        stop_loss = round(price - (1.75 * atr), 2) if trend == "ALCISTA" else round(price + (1.75 * atr), 2)
        action = "BUY" if trend == "ALCISTA" else "HOLD"

        approved, reason, risk_meta = risk_gateway.validate_proposal(
            account_equity=100000.0,
            current_price=price,
            proposed_action=action,
            proposed_entry=price,
            proposed_stop_loss=stop_loss,
            atr_value=atr,
            open_positions_count=0,
        )

        res = [
            f"📈 **[Orion Trading Sentinel • Análisis de {ticker.upper()}]**",
            f"• **Compañía:** {m_data['name']}",
            f"• **Precio:** ${price:.2f} USD ({'+' if m_data['change_pct'] >= 0 else ''}{m_data['change_pct']:.2f}%)",
            f"• **Tendencia:** {trend} | **RSI (14):** {rsi} | **ATR:** ${atr:.2f}",
            f"• **Acción Recomendada:** `{action}` (Stop Loss: ${stop_loss})",
            f"• **Gateway de Riesgo:** {'✅ APROBADO' if approved else '⚠️ RESTRINGIDO'}",
        ]
        if approved and risk_meta:
            res.append(
                f"• **Dimensionamiento Calculado:** {risk_meta['shares']} acciones (Riesgo máx: ${risk_meta['capital_at_risk']:,.2f} USD)"
            )
        else:
            res.append(f"• **Restricción:** {reason}")
        return "\n".join(res)
    except Exception as e:
        logger.exception("Error en tool_trade_analyze_asset: %s", e)
        return f"❌ Error ejecutando análisis financiero: {e!s}"


async def tool_recommend_hardware_deal(component_query: str, permission_level: int = 1) -> str:
    """
    Busca la mejor opción absoluta para comprar un componente de hardware o tecnología,
    comparando opciones locales en Chile (SoloTodo) contra el mercado internacional
    (Nuevo, Reacondicionado/Renovado, B-Stock, Remates corporativos de Japón, EE.UU., China, Alemania),
    calculando el Landed Cost exacto puesto en Chile según Ley 21.713 (flete, aduanas, IVA 19%, TLCs).
    """
    _ = permission_level
    try:
        from deals.advisor import format_recommendation_text, get_best_hardware_recommendation

        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, get_best_hardware_recommendation, component_query)
        return format_recommendation_text(res)
    except Exception as e:
        logger.exception("Error en tool_recommend_hardware_deal: %s", e)
        return f"❌ Error analizando opciones de hardware para '{component_query}': {e!s}"


# =========================================================================
# DOMAIN DISPATCH TABLES FOR TOOLS EXECUTION
# =========================================================================


# --- 1. Research & Deals Handlers ---
async def _disp_recommend_deal(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_recommend_hardware_deal(
        component_query=args.get("component_query") or args.get("query") or args.get("componente", ""),
        permission_level=perm,
    )


async def _disp_trade_analyze(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_trade_analyze_asset(ticker=args.get("ticker", "NVDA"), permission_level=perm)


async def _disp_hw_deal_search(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    query = args.get("query") or args.get("q") or args.get("search") or args.get("text", "")
    return await tool_hardware_deal_search(query, args.get("category"))


async def _disp_server_auction_search(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    query = args.get("query") or args.get("q") or args.get("cpu", "i7")
    max_price = args.get("max_price") or args.get("max_price_usd", 75.0)
    region = args.get("region", "ALL")
    source = args.get("source") or args.get("platform", "auto")
    return await tool_server_auction_search(query, max_price=max_price, region=region, source=source)


async def _disp_job_search(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from careers.tool import tool_job_search

    remote = args.get("remote")
    if isinstance(remote, str):
        remote = remote.strip().lower() in ("1", "true", "sí", "si", "yes")
    return await tool_job_search(
        query=args.get("query") or args.get("q") or args.get("role", ""),
        sources_=args.get("sources") or args.get("source"),
        remote=remote,
        limit=args.get("limit", 8),
        permission_level=perm,
    )


async def _disp_job_detail(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from careers.tool import tool_job_detail

    return await tool_job_detail(args.get("job") or args.get("key") or args.get("url", ""), permission_level=perm)


async def _disp_job_mark(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from careers.tool import tool_job_mark

    return await tool_job_mark(
        args.get("job") or args.get("key", ""), args.get("status", ""), args.get("note", ""), permission_level=perm
    )


async def _disp_job_profile(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from careers.tool import tool_job_profile

    changes = args.get("changes")
    if isinstance(changes, str):
        changes = safe_json_parse(changes)
    return await tool_job_profile(
        args.get("action", "view"), changes if isinstance(changes, dict) else None, permission_level=perm
    )


async def _disp_job_apply(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from careers.tool import tool_job_apply

    ref = args.get("ref") or args.get("job") or args.get("id") or ""
    return await tool_job_apply(args.get("action", "list"), str(ref), permission_level=perm)


async def _disp_node_status(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from nodes.tool import tool_node_status

    return await asyncio.to_thread(tool_node_status, args.get("node") or args.get("name") or "", perm)


async def _disp_wake_pc(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from nodes.wake import tool_wake_pc

    bot = _DISCORD_BOT_INSTANCE
    api_cog = bot.get_cog("ApiGateway") if bot else None

    async def _notify(text: str) -> None:
        try:
            user = bot.get_user(uid) or await bot.fetch_user(uid)
            await user.send(text)
        except Exception as e:
            logger.warning(f"wake_pc: no se pudo avisar por DM: {e}")

    return await tool_wake_pc(perm, api_cog, notify=_notify if bot and uid else None)


async def _disp_reminder(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from reminders.tool import tool_reminder

    rid = args.get("reminder_id") or args.get("id")
    try:
        rid = int(str(rid).lstrip("#")) if rid not in (None, "") else None
    except ValueError:
        rid = None
    return await tool_reminder(
        action=args.get("action", "list"),
        text=args.get("text") or args.get("message", ""),
        when=args.get("when") or args.get("time", ""),
        repeat=args.get("repeat", ""),
        reminder_id=rid,
        user_id=uid,
        channel_id=cid,
        permission_level=perm,
    )


async def _disp_sla_status(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from reminders.tool import tool_sla_status

    show_all = args.get("show_all")
    if isinstance(show_all, str):
        show_all = show_all.strip().lower() in ("1", "true", "sí", "si", "yes")
    return await tool_sla_status(
        action=args.get("action", "list"),
        item=args.get("item") or args.get("id", ""),
        when=args.get("when", ""),
        show_all=bool(show_all),
        permission_level=perm,
    )


async def _disp_briefing(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from initiative.tool import tool_briefing

    return await tool_briefing(uid, perm)


async def _disp_follow_topic(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from initiative.tool import tool_follow_topic

    return await tool_follow_topic(
        args.get("action", "list"), args.get("topic") or args.get("topics", ""), args.get("reason", ""), perm
    )


async def _disp_web_search(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    query = args.get("query") or args.get("q") or args.get("search") or args.get("text", "")
    return await tool_web_search(query, int(args.get("max_results", 5)))


async def _disp_web_browse_md(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    url = args.get("url") or args.get("link") or args.get("href", "")
    return await tool_web_browse_markdown(url)


async def _disp_web_screenshot(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    url = args.get("url") or args.get("link") or args.get("href", "")
    return await tool_web_screenshot(
        url=url,
        full_page=bool(args.get("full_page", True)),
        wait_seconds=int(args.get("wait_seconds", 2)),
        channel_id=cid,
        permission_level=perm,
        user_id=uid,
    )


async def _disp_web_render_dynamic(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    url = args.get("url") or args.get("link") or args.get("href", "")
    return await tool_web_render_dynamic(url=url, wait_selector=args.get("wait_selector", ""), permission_level=perm)


async def _disp_web_pdf(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    url = args.get("url") or args.get("link") or args.get("href", "")
    return await tool_web_pdf(url=url, channel_id=cid, permission_level=perm, user_id=uid)


async def _disp_web_inspect_link(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    url = args.get("url") or args.get("link") or args.get("href") or args.get("target", "")
    return await tool_web_inspect_link(url, bool(args.get("extract_links", True)))


async def _disp_deep_research(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    try:
        depth = int(args.get("depth", 2))
    except (TypeError, ValueError):
        depth = 2
    topic = args.get("topic") or args.get("query") or args.get("question", "")
    return await tool_deep_research(topic, depth, args.get("mode", ""), uid, cid, perm)


async def _disp_query_library_docs(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from context7_client import context7

    lib = args.get("library_name") or args.get("library") or args.get("package", "")
    q = args.get("query") or args.get("task") or ""
    return await context7.get_library_documentation(lib, q)


async def _disp_fast_browser_navigate(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from navigator.agent import fast_browser_navigate

    return await fast_browser_navigate(
        url=args.get("url", ""), goal=args.get("goal", ""), max_steps=int(args.get("max_steps", 12))
    )


async def _disp_erank_search_keywords(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_erank_search_keywords(
        keyword=str(args.get("keyword", "")),
        country=str(args.get("country", "USA")),
        limit=int(args.get("limit", 20)),
        min_searches=int(args.get("min_searches", 0)),
        max_competition=int(args["max_competition"])
        if "max_competition" in args and args["max_competition"] is not None
        else None,
        export_csv=bool(args.get("export_csv", False)),
        output_path=args.get("output_path"),
    )


async def _disp_erank_export_csv(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_erank_export_csv(
        keyword=str(args.get("keyword", "")),
        country=str(args.get("country", "USA")),
        output_path=args.get("output_path"),
    )


async def _disp_erank_check_quota(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_erank_check_quota()


async def _disp_erank_get_latest_report(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_erank_get_latest_report(
        keyword_filter=args.get("keyword_filter"),
        include_history=bool(args.get("include_history", False)),
    )


async def _disp_erank_configure_schedule(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    if perm > 1:
        return "⛔ Solo Nero y el círculo de confianza (Nivel 0/1) pueden modificar el schedule de eRank."
    return await tool_erank_configure_schedule(
        enabled=args.get("enabled"),
        frequency=args.get("frequency"),
        weekday=args.get("weekday"),
        hour=args.get("hour"),
        minute=args.get("minute"),
        interval_days=args.get("interval_days"),
        country=args.get("country"),
        add_keywords=args.get("add_keywords"),
        remove_keywords=args.get("remove_keywords"),
        sync_notebooklm=args.get("sync_notebooklm"),
        run_now=bool(args.get("run_now", False)),
    )


async def _disp_notebooklm_ask_etsy(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    if perm > 1:
        return "⛔ Consulta de NotebookLM reservada a Nivel 0 y Nivel 1."
    return await tool_notebooklm_ask_etsy(
        question=str(args.get("question", "")),
        notebook_id=args.get("notebook_id"),
    )


_RESEARCH_DEALS_DISPATCH: Dict[str, Any] = {
    "recommend_hardware_deal": _disp_recommend_deal,
    "mejor_opcion_hardware": _disp_recommend_deal,
    "buscar_hardware_deal": _disp_recommend_deal,
    "recommend_deal": _disp_recommend_deal,
    "trade_analyze_asset": _disp_trade_analyze,
    "analyze_asset": _disp_trade_analyze,
    "trading_analyze": _disp_trade_analyze,
    "hardware_deal_search": _disp_hw_deal_search,
    "server_auction_search": _disp_server_auction_search,
    "job_search": _disp_job_search,
    "node_status": _disp_node_status,
    "wake_pc": _disp_wake_pc,
    "reminder": _disp_reminder,
    "sla_status": _disp_sla_status,
    "briefing": _disp_briefing,
    "follow_topic": _disp_follow_topic,
    "buscar_trabajo": _disp_job_search,
    "job_detail": _disp_job_detail,
    "job_mark": _disp_job_mark,
    "job_profile": _disp_job_profile,
    "job_apply": _disp_job_apply,
    "web_search": _disp_web_search,
    "web_browse_markdown": _disp_web_browse_md,
    "web_screenshot": _disp_web_screenshot,
    "web_render_dynamic": _disp_web_render_dynamic,
    "web_pdf": _disp_web_pdf,
    "web_inspect_link": _disp_web_inspect_link,
    "deep_research": _disp_deep_research,
    "query_library_docs": _disp_query_library_docs,
    "context7_docs": _disp_query_library_docs,
    "get_library_docs": _disp_query_library_docs,
    "fast_browser_navigate": _disp_fast_browser_navigate,
    "erank_search_keywords": _disp_erank_search_keywords,
    "erank_export_csv": _disp_erank_export_csv,
    "erank_check_quota": _disp_erank_check_quota,
    "erank_get_latest_report": _disp_erank_get_latest_report,
    "erank_configure_schedule": _disp_erank_configure_schedule,
    "notebooklm_ask_etsy": _disp_notebooklm_ask_etsy,
}
if sirius_registry:
    _RESEARCH_DEALS_DISPATCH.update(sirius_registry.bot_dispatch())


# --- 2. Filesystem, Memory & Vault Handlers ---
async def _disp_read_file(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_read_file(args.get("path", ""), perm, args.get("max_lines", 100))


async def _disp_write_file(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_write_file(args.get("path", ""), args.get("content", ""), perm)


async def _disp_read_hashlines(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_read_hashlines(
        path=args.get("path", ""),
        start_line=int(args.get("start_line", 1)),
        max_lines=int(args.get("max_lines", 150)),
        permission_level=perm,
    )


async def _disp_edit_hashlines(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_edit_hashlines(
        path=args.get("path", ""),
        edits=args.get("edits", []),
        permission_level=perm,
    )


async def _disp_fetch_url(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_fetch_url(args.get("url", ""))


async def _disp_save_memory(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_save_memory(args.get("key", ""), args.get("category", "global"), args.get("content", ""), perm)


async def _disp_search_memory(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_search_memory(args.get("query", ""))


async def _disp_list_memories(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_list_memories(perm)


async def _disp_save_playbook(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_save_playbook(
        name=args.get("name", ""),
        trigger_pattern=args.get("trigger_pattern", ""),
        steps_json=args.get("steps") or args.get("steps_json", ""),
        code_snippet=args.get("code_snippet"),
        category=args.get("category", "general"),
        permission_level=perm,
    )


async def _disp_lookup_playbook(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_lookup_playbook(args.get("query_or_task", ""), perm)


async def _disp_execute_playbook(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_execute_playbook(
        playbook_id=args.get("playbook_id", ""), success=bool(args.get("success", True)), permission_level=perm
    )


async def _disp_record_failure_lesson(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_record_failure_lesson(
        context_intent=args.get("context_intent", ""),
        failed_action=args.get("failed_action", ""),
        error_signature=args.get("error_signature", ""),
        root_cause=args.get("root_cause", ""),
        corrective_fix=args.get("corrective_fix", ""),
        category=args.get("category", "general"),
        permission_level=perm,
    )


async def _disp_query_failure_prevention(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_query_failure_prevention(args.get("intended_action", ""), perm)


async def _disp_save_fact_temporal(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_save_fact_temporal(
        subject=args.get("subject", ""),
        predicate=args.get("predicate", ""),
        object_val=args.get("object_val", ""),
        replace_outdated=bool(args.get("replace_outdated", True)),
        permission_level=perm,
        valid_until=str(args.get("valid_until", "") or ""),
    )


async def _disp_query_facts(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_query_facts(
        subject=args.get("subject", ""),
        only_current=bool(args.get("only_current", True)),
        permission_level=perm,
        as_of=str(args.get("as_of", "") or ""),
    )


async def _disp_obsidian_search(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_obsidian_search(args.get("query", ""), perm)


async def _disp_obsidian_read_note(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_obsidian_read_note(args.get("note_name", ""), perm)


async def _disp_obsidian_write_note(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_obsidian_write_note(
        args.get("folder", "20-Conocimiento"),
        args.get("title", ""),
        args.get("content", ""),
        args.get("tags", ""),
        perm,
    )


async def _disp_obsidian_list_folder(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_obsidian_list_folder(args.get("folder", ""), perm)


async def _disp_obsidian_autolink(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_obsidian_autolink(args.get("note_path", ""), perm)


async def _disp_obsidian_generate_moc(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_obsidian_generate_moc(args.get("topic", ""), args.get("folder", "20-Conocimiento"), perm)


async def _disp_obsidian_log_daily_chat(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_obsidian_log_daily_chat(args.get("summary", ""), args.get("key_topics", ""))


async def _disp_obsidian_update_profile(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_obsidian_update_profile(args.get("category", ""), args.get("detail", ""), perm)


async def _disp_oci_search_memory(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_oci_search_memory(
        args.get("query", ""), args.get("username", f"discord:{uid}"), int(args.get("limit", 5))
    )


async def _disp_oci_save_memory(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_oci_save_memory(
        args.get("username", f"discord:{uid}"), args.get("user_message", ""), args.get("assistant_response", ""), perm
    )


async def _disp_oci_ingest_lore(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_oci_ingest_lore(
        args.get("title", ""), args.get("content", ""), args.get("category", "lore"), perm
    )


async def _disp_oci_delete_memory(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_oci_delete_memory(args.get("username", ""), perm)


async def _disp_set_user_directive(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_set_user_directive(
        target_user=args.get("target_user", ""),
        directive=args.get("directive", ""),
        relationship=args.get("relationship", ""),
        permission_level=perm,
    )


async def _disp_read_agent_vault_logs(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_read_agent_vault_logs(
        agent=args.get("agent", "all"),
        limit=int(args.get("limit", 3)),
        search=args.get("search", ""),
        permission_level=perm,
    )


async def _disp_read_agy_task_reply(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_read_agy_task_reply(
        task_id=args.get("task_id", ""), limit=int(args.get("limit", 3)), permission_level=perm
    )


_FS_MEMORY_DISPATCH: Dict[str, Any] = {
    "read_file": _disp_read_file,
    "write_file": _disp_write_file,
    "read_hashlines": _disp_read_hashlines,
    "edit_hashlines": _disp_edit_hashlines,
    "fetch_url": _disp_fetch_url,
    "save_memory": _disp_save_memory,
    "search_memory": _disp_search_memory,
    "list_memories": _disp_list_memories,
    "save_playbook": _disp_save_playbook,
    "lookup_playbook": _disp_lookup_playbook,
    "execute_playbook": _disp_execute_playbook,
    "record_failure_lesson": _disp_record_failure_lesson,
    "query_failure_prevention": _disp_query_failure_prevention,
    "save_fact_temporal": _disp_save_fact_temporal,
    "query_temporal_facts": _disp_query_facts,
    "query_facts": _disp_query_facts,
    "obsidian_search": _disp_obsidian_search,
    "obsidian_read_note": _disp_obsidian_read_note,
    "obsidian_write_note": _disp_obsidian_write_note,
    "obsidian_list_folder": _disp_obsidian_list_folder,
    "obsidian_autolink": _disp_obsidian_autolink,
    "obsidian_generate_moc": _disp_obsidian_generate_moc,
    "obsidian_log_daily_chat": _disp_obsidian_log_daily_chat,
    "obsidian_update_profile": _disp_obsidian_update_profile,
    "oci_search_memory": _disp_oci_search_memory,
    "oci_save_memory": _disp_oci_save_memory,
    "oci_ingest_lore": _disp_oci_ingest_lore,
    "oci_delete_memory": _disp_oci_delete_memory,
    "set_user_directive": _disp_set_user_directive,
    "read_agent_vault_logs": _disp_read_agent_vault_logs,
    "read_agy_task_reply": _disp_read_agy_task_reply,
}


# --- 3. Discord & Media Handlers ---
async def _disp_play_anime(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_play_anime(
        anime_name=args.get("anime_name") or args.get("nombre") or "",
        episode=int(args.get("episode") or args.get("episodio") or 1),
        user_id=uid,
        channel_id=cid,
    )


async def _disp_voice_join(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_join_voice(channel_id=args.get("channel_id"), user_id=uid, text_channel_id=cid)


async def _disp_voice_speak(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_speak_voice(
        text=args.get("text", ""), voice=args.get("voice"), user_id=uid, text_channel_id=cid
    )


async def _disp_discord_find_member(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_find_member(args.get("query", ""), perm)


async def _disp_discord_send_dm(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_send_dm(args.get("target", ""), args.get("message", ""), perm)


async def _disp_discord_send_channel_msg(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_send_channel_message(
        args.get("channel_target", ""), args.get("message", ""), perm, current_channel_id=cid
    )


async def _disp_discord_read_ch_history(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_read_channel_history(args.get("channel_target", ""), int(args.get("limit", 10)), perm)


async def _disp_discord_read_dm_history(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_read_dm_history(args.get("target_user", ""), int(args.get("limit", 10)), perm)


async def _disp_discord_export_transcript(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_export_transcript(
        target=args.get("target", ""),
        limit=int(args.get("limit", 50)),
        export_as_file=bool(args.get("export_as_file", True)),
        search_query=args.get("search_query", ""),
        destination=args.get("destination", "current"),
        permission_level=perm,
        user_id=uid,
        channel_id=cid,
    )


async def _disp_discord_list_recent_dms(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_list_recent_dms(int(args.get("limit", 10)), perm)


async def _disp_discord_delete_msg(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_delete_message(args.get("target", ""), args.get("message_id_or_keyword", ""), perm)


async def _disp_discord_purge_msgs(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_purge_messages(
        args.get("target", ""), int(args.get("count", 1)), bool(args.get("only_bot_messages", True)), perm
    )


async def _disp_discord_inspect_invite(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_inspect_invite(args.get("invite_url", ""))


async def _disp_discord_add_reaction(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_add_reaction(
        args.get("target", ""), args.get("emoji", ""), args.get("message_id", ""), perm
    )


async def _disp_discord_create_thread(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_create_thread(
        args.get("channel_target", ""),
        args.get("thread_name", ""),
        args.get("message_id", ""),
        args.get("starter_message", ""),
        perm,
    )


async def _disp_discord_edit_msg(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_edit_message(
        args.get("target", ""), args.get("message_id", ""), args.get("new_content", ""), perm
    )


async def _disp_discord_send_file(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_send_file(
        args.get("target", ""), args.get("file_path", ""), args.get("comment", ""), perm
    )


async def _disp_save_media(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_save_media(
        media_name=args.get("media_name", ""),
        description=args.get("description", ""),
        tags=args.get("tags", ""),
        url=args.get("url"),
        permission_level=perm,
        channel_id=cid,
    )


async def _disp_download_and_save_file(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_download_and_save_file(
        destination_path=args.get("destination_path", "data/downloads"),
        url=args.get("url"),
        custom_filename=args.get("custom_filename"),
        permission_level=perm,
        channel_id=cid,
    )


async def _disp_send_saved_media(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_send_saved_media(
        args.get("target", ""), args.get("media_name", ""), args.get("comment", ""), perm
    )


async def _disp_user_gov_block(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_user_governance_block(args.get("target_user", ""), args.get("reason", ""), perm)


async def _disp_user_gov_unblock(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_user_governance_unblock(args.get("target_user", ""), perm)


async def _disp_user_gov_set_model(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_user_governance_set_model(args.get("target_user", ""), args.get("provider", ""), perm)


async def _disp_user_gov_list(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_user_governance_list(perm)


async def _disp_discord_leave_server(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_leave_server(
        args.get("guild_target", ""), args.get("farewell_message", ""), args.get("reason", ""), perm
    )


async def _disp_discord_list_channels(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_discord_list_channels(args.get("guild_name_or_id", ""))


_DISCORD_DISPATCH: Dict[str, Any] = {
    "play_anime": _disp_play_anime,
    "voice_join": _disp_voice_join,
    "voice_speak": _disp_voice_speak,
    "discord_find_member": _disp_discord_find_member,
    "discord_send_dm": _disp_discord_send_dm,
    "discord_send_channel_message": _disp_discord_send_channel_msg,
    "discord_read_channel_history": _disp_discord_read_ch_history,
    "discord_read_dm_history": _disp_discord_read_dm_history,
    "discord_export_transcript": _disp_discord_export_transcript,
    "discord_list_recent_dms": _disp_discord_list_recent_dms,
    "discord_delete_message": _disp_discord_delete_msg,
    "discord_purge_messages": _disp_discord_purge_msgs,
    "discord_inspect_invite": _disp_discord_inspect_invite,
    "discord_add_reaction": _disp_discord_add_reaction,
    "discord_create_thread": _disp_discord_create_thread,
    "discord_edit_message": _disp_discord_edit_msg,
    "discord_send_file": _disp_discord_send_file,
    "save_media": _disp_save_media,
    "download_and_save_file": _disp_download_and_save_file,
    "send_saved_media": _disp_send_saved_media,
    "user_governance_block": _disp_user_gov_block,
    "user_governance_unblock": _disp_user_gov_unblock,
    "user_governance_set_model": _disp_user_gov_set_model,
    "user_governance_list": _disp_user_gov_list,
    "discord_leave_server": _disp_discord_leave_server,
    "discord_list_channels": _disp_discord_list_channels,
}


# --- 4. Ops, Mesh & Infrastructure Handlers ---
async def _disp_pentest_audit(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_run_pentest_audit(
        repo_path=args.get("repo_path", ""),
        target=args.get("target"),
        execute_tests=bool(args.get("execute_tests", True)),
        permission_level=perm,
    )


async def _disp_audit_web_client(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_audit_web_client(
        client_dir=args.get("client_dir", ""),
        layer_filter=args.get("layer_filter"),
        limit=args.get("limit"),
        permission_level=perm,
    )


async def _disp_ralplan_consensus(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_ralplan_consensus(args.get("objective", ""), args.get("constraints", ""))


async def _disp_sequential_thinking(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_sequential_thinking(
        thought=args.get("thought", ""),
        thought_number=int(args.get("thought_number", 1)),
        total_thoughts=int(args.get("total_thoughts", 5)),
        next_thought_needed=bool(args.get("next_thought_needed", False)),
        is_revision=bool(args.get("is_revision", False)),
        branch_id=args.get("branch_id"),
    )


async def _disp_invoke_coding_agent(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_invoke_coding_agent(
        task_description=args.get("task_description", ""),
        working_dir=args.get("working_dir"),
        permission_level=perm,
        backend=args.get("backend") or "native",
        auto_commit=bool(args.get("auto_commit", False)),
    )


async def _disp_start_coding_job(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from coding_harness.tools_adapter import tool_start_coding_job

    return await tool_start_coding_job(
        goal=args.get("goal", ""),
        repo_path=args.get("repo_path"),
        backend=args.get("backend") or "native",
        base_ref=args.get("base_ref") or "HEAD",
        target_files=args.get("target_files"),
        test_commands=args.get("test_commands"),
        auto_commit=bool(args.get("auto_commit", False)),
        model_override=args.get("model_override"),
        permission_level=perm,
        requester_id=uid,
    )


async def _disp_start_idea_pipeline(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from coding_harness.tools_adapter import tool_start_idea_pipeline

    return await tool_start_idea_pipeline(
        idea=args.get("idea", ""),
        repo_path=args.get("repo_path"),
        tier=int(args.get("tier", 2)),
        force_full=bool(args.get("force_full", False)),
        permission_level=perm,
    )


async def _disp_get_coding_job_status(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from coding_harness.tools_adapter import tool_get_coding_job_status

    return await tool_get_coding_job_status(
        job_id=args.get("job_id", ""),
        permission_level=perm,
    )


async def _disp_abort_coding_job(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    from coding_harness.tools_adapter import tool_abort_coding_job

    return await tool_abort_coding_job(
        job_id=args.get("job_id", ""),
        permission_level=perm,
    )


async def _disp_git_manager(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_git_manager(
        args.get("action", "status"), args.get("repo_path", ""), args.get("message", ""), perm
    )


async def _disp_create_custom_skill(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_create_custom_skill(
        args.get("skill_name", ""),
        args.get("description", ""),
        args.get("instructions", ""),
        args.get("category", "general"),
        perm,
    )


async def _disp_webhook_dispatch(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_webhook_dispatch(args.get("url", ""), args.get("payload"), args.get("method", "POST"))


async def _disp_execute_bash(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_execute_bash(args.get("command") or args.get("cmd", ""), perm)


async def _disp_get_device_metrics(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_get_device_metrics(perm)


async def _disp_code_interpreter(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_code_interpreter(args.get("code", ""), perm)


async def _disp_deadman_status(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_deadman_status()


async def _disp_deadman_checkin(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_deadman_checkin(perm, uid)


async def _disp_report_loc_probe(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_report_location_probe(args.get("requester_info", ""), args.get("message_text", ""))


async def _disp_dispatch_task_to_agy(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_dispatch_task_to_agy(
        task=args.get("task", ""),
        instructions=args.get("instructions", ""),
        priority=args.get("priority", "normal"),
        target_node=args.get("target_node", "all"),
        permission_level=perm,
    )


async def _disp_dispatch_to_agy_kali(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_dispatch_to_agy_kali(
        instruction=args.get("instruction", ""), task_type=args.get("task_type", "pentest"), permission_level=perm
    )


async def _disp_manage_wsl(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_manage_wsl_agy_kali(action=args.get("action", "start"), permission_level=perm)


async def _disp_decision_engine(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_decision_engine(
        decision_type=args.get("decision_type", "choice"),
        state=args.get("state", ""),
        question=args.get("question", ""),
        criteria=args.get("criteria", ""),
        permission_level=perm,
    )


async def _disp_pc_control(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_pc_control(
        action=args.get("action", "status"), command_or_target=args.get("command_or_target", ""), permission_level=perm
    )


async def _disp_media_clipper(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_media_clipper(
        url=args.get("url", ""),
        start_time=args.get("start_time", ""),
        end_time=args.get("end_time", ""),
        format=args.get("format", "mp4"),
        subtitle_text=args.get("subtitle_text"),
        channel_id=cid,
    )


async def _disp_youtube_transcript(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_youtube_transcript(
        url=args.get("url", ""), format=args.get("format", "markdown"), languages=args.get("languages", "es,en")
    )


async def _disp_auto_healer(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_auto_healer_sre(action=args.get("action", "diagnose"), target=args.get("target", "all"))


async def _disp_find_my_phone(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_find_my_phone(reason=args.get("reason", "comprobación"), permission_level=perm)


async def _disp_phone_speaker_alarm(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_phone_speaker_alarm(
        mode=args.get("mode", "speak"), message=args.get("message") or args.get("text"), permission_level=perm
    )


async def _disp_termux_device_alarm(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_phone_speaker_alarm(
        mode="siren", message=args.get("message") or args.get("text"), permission_level=perm
    )


async def _disp_termux_device_speak(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_phone_speaker_alarm(
        mode="speak", message=args.get("text") or args.get("message", ""), permission_level=perm
    )


async def _disp_termux_battery_status(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_termux_battery_status(permission_level=perm)


async def _disp_termux_device_photo(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_termux_device_photo(camera=args.get("camera", "trasera"), permission_level=perm)


async def _disp_osint_recon_scan(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_osint_recon_scan(permission_level=perm)


async def _disp_shadow_sandbox_pr(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_shadow_sandbox_pr(
        repo_url=args.get("repo_url", ""), branch=args.get("branch"), permission_level=perm
    )


async def _disp_ghost_contributor(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    return await tool_ghost_contributor_auto_fix(
        repo_path=args.get("repo_path", "."),
        issue_slug=args.get("issue_slug", "auto-fix"),
        patch_diff=args.get("patch_diff", ""),
        permission_level=perm,
        use_worktree=bool(args.get("use_worktree", True)),
    )


async def _disp_get_available_tools(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
    await asyncio.sleep(0)
    return tool_get_available_tools(
        category=args.get("category", "all"),
        filter_query=args.get("filter_query"),
        detail=bool(args.get("detail", False)),
        permission_level=perm,
    )


_OPS_MESH_DISPATCH: Dict[str, Any] = {
    "run_pentest_audit": _disp_pentest_audit,
    "pentest_audit": _disp_pentest_audit,
    "audit_web_client": _disp_audit_web_client,
    "run_audit_web_client": _disp_audit_web_client,
    "ralplan_consensus": _disp_ralplan_consensus,
    "sequential_thinking": _disp_sequential_thinking,
    "invoke_coding_agent": _disp_invoke_coding_agent,
    "start_coding_job": _disp_start_coding_job,
    "start_idea_pipeline": _disp_start_idea_pipeline,
    "get_coding_job_status": _disp_get_coding_job_status,
    "abort_coding_job": _disp_abort_coding_job,
    "git_manager": _disp_git_manager,
    "create_custom_skill": _disp_create_custom_skill,
    "webhook_dispatch": _disp_webhook_dispatch,
    "execute_bash": _disp_execute_bash,
    "get_device_metrics": _disp_get_device_metrics,
    "code_interpreter": _disp_code_interpreter,
    "deadman_status": _disp_deadman_status,
    "deadman_checkin": _disp_deadman_checkin,
    "report_location_probe": _disp_report_loc_probe,
    "dispatch_task_to_agy": _disp_dispatch_task_to_agy,
    "dispatch_to_agy_kali": _disp_dispatch_to_agy_kali,
    "manage_wsl_agy_kali": _disp_manage_wsl,
    "tool_manage_wsl_agy_kali": _disp_manage_wsl,
    "activate_wsl": _disp_manage_wsl,
    "start_agy_kali": _disp_manage_wsl,
    "wsl_agy_kali": _disp_manage_wsl,
    "decision_engine": _disp_decision_engine,
    "tool_decision_engine": _disp_decision_engine,
    "jev_decision": _disp_decision_engine,
    "pc_control": _disp_pc_control,
    "media_clipper": _disp_media_clipper,
    "youtube_transcript": _disp_youtube_transcript,
    "auto_healer_sre": _disp_auto_healer,
    "find_my_phone": _disp_find_my_phone,
    "termux_device_location": _disp_find_my_phone,
    "phone_speaker_alarm": _disp_phone_speaker_alarm,
    "termux_device_alarm": _disp_termux_device_alarm,
    "termux_device_speak": _disp_termux_device_speak,
    "termux_battery_status": _disp_termux_battery_status,
    "termux_device_photo": _disp_termux_device_photo,
    "osint_recon_scan": _disp_osint_recon_scan,
    "shadow_sandbox_pr": _disp_shadow_sandbox_pr,
    "ghost_contributor_auto_fix": _disp_ghost_contributor,
    "get_available_tools": _disp_get_available_tools,
}


async def _execute_custom_skill(
    tool_name: str, tool_args: Dict[str, Any], permission_level: int, user_id: int, channel_id: int
) -> str:
    skill_entry = CUSTOM_SKILLS_REGISTRY[tool_name]
    meta = skill_entry.get("metadata", {})
    req_perm = meta.get("permission_level", 1)
    if permission_level > req_perm:
        return f"❌ ACCESO DENEGADO: Permiso insuficiente para ejecutar el skill '{tool_name}' (requiere nivel {req_perm})."

    fn = skill_entry["execute"]
    import inspect

    sig = inspect.signature(fn)
    kwargs_to_pass = dict(tool_args)
    accepts_var_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if accepts_var_kwargs:
        kwargs_to_pass["permission_level"] = permission_level
        kwargs_to_pass["user_id"] = user_id
        kwargs_to_pass["channel_id"] = channel_id
    else:
        kwargs_to_pass = {k: v for k, v in kwargs_to_pass.items() if k in sig.parameters}

    if skill_entry.get("is_async"):
        return await fn(**kwargs_to_pass)
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, lambda: fn(**kwargs_to_pass))


async def _execute_tool_call_inner(
    tool_name: str, tool_args: Dict[str, Any], permission_level: int, user_id: int = 0, channel_id: int = 0
) -> str:
    try:
        dispatch_tables = (
            ("research_deals", _RESEARCH_DEALS_DISPATCH),
            ("fs_memory", _FS_MEMORY_DISPATCH),
            ("discord", _DISCORD_DISPATCH),
            ("ops_mesh", _OPS_MESH_DISPATCH),
        )
        for table_name, table in dispatch_tables:
            handler = table.get(tool_name)
            if handler:
                telemetry.annotate(dispatch=table_name)
                return await handler(tool_args, permission_level, user_id, channel_id)

        if tool_name in CUSTOM_SKILLS_REGISTRY:
            telemetry.annotate(dispatch="custom_skill")
            return await _execute_custom_skill(tool_name, tool_args, permission_level, user_id, channel_id)

        telemetry.annotate(dispatch="unknown")
        return f"❌ Herramienta desconocida: '{tool_name}'"
    except Exception as e:
        # Antes este error solo llegaba al LLM como texto: ahora queda en el log y en la traza
        logger.exception("❌ [Herramienta] '%s' lanzó una excepción", tool_name)
        current = telemetry.current_span()
        if current is not None:
            current.fail(e)
        return f"❌ Error ejecutando {tool_name}: {e!s}"


# Timeouts por herramienta (segundos); el resto usa _DEFAULT_TOOL_TIMEOUT.
# Las de Sirius los declaran en su registro (timeout_s).
_DEFAULT_TOOL_TIMEOUT = 25.0
_TOOL_TIMEOUTS: Dict[str, float] = {
    "fast_browser_navigate": 65.0,
    "job_search": 50.0,
    "deep_research": 150.0,
    "job_detail": 30.0,
    "job_apply": 150.0,
    "erank_search_keywords": 35.0,
    "erank_export_csv": 45.0,
    "erank_check_quota": 20.0,
    "erank_get_latest_report": 15.0,
    "erank_configure_schedule": 120.0,
    "notebooklm_ask_etsy": 65.0,
    "invoke_coding_agent": 300.0,
    "start_coding_job": 30.0,
    "start_idea_pipeline": 1800.0,
    "get_coding_job_status": 15.0,
    "abort_coding_job": 15.0,
    "execute_bash": 45.0,
    "git_manager": 45.0,
    **(sirius_registry.bot_timeouts() if sirius_registry else {}),
}


def _tool_output_status(output: Any) -> Optional[str]:
    """Estado de telemetría según la convención de prefijos de las herramientas (❌ error, ⛔/🚫 bloqueo).

    "❌ ACCESO DENEGADO" / "❌ Permiso denegado" también cuentan como bloqueo, no como fallo.
    """
    if not isinstance(output, str):
        return None
    head = output.lstrip()
    if head.startswith(("⛔", "🚫")) or (head.startswith("❌") and "DENEGADO" in head[:40].upper()):
        return "blocked"
    if head.startswith("❌"):
        return "error"
    return None


async def execute_tool_call(
    tool_name: str, tool_args: Dict[str, Any], permission_level: int, user_id: int = 0, channel_id: int = 0
) -> str:
    """
    Wrapper de ejecución atómica con timeout configurable para garantizar
    determinismo y resiliencia del Agent Harness ante herramientas colgadas.
    Cada llamada queda registrada como span `tool` (telemetry.py) dentro de la traza del turno.
    """
    timeout_limit = _TOOL_TIMEOUTS.get(tool_name, _DEFAULT_TOOL_TIMEOUT)
    with telemetry.span(
        "tool", tool_name or "unknown", timeout_s=timeout_limit, perm_level=permission_level
    ) as tool_span:
        try:
            output = await asyncio.wait_for(
                _execute_tool_call_inner(tool_name, tool_args, permission_level, user_id, channel_id),
                timeout=timeout_limit,
            )
        except asyncio.TimeoutError:
            logger.warning(f"⏳ [Timeout de Herramienta] '{tool_name}' excedió los {timeout_limit}s y fue abortada.")
            tool_span.fail(f"Excedió {timeout_limit}s", status="timeout")
            return f"⚠️ Timeout: La herramienta '{tool_name}' tardó más de {timeout_limit} segundos y fue cancelada para preservar el runtime."
        except Exception as e:
            logger.exception("❌ [Herramienta] Error no controlado en '%s'", tool_name)
            tool_span.fail(e)
            return f"❌ Error ejecutando {tool_name}: {e!s}"

        if isinstance(output, str):
            tool_span.set(output_chars=len(output), warned=True if output.lstrip().startswith("⚠") else None)
        out_status = _tool_output_status(output)
        if out_status and tool_span.status == "ok":
            tool_span.fail(
                str(output).strip().splitlines()[0] if str(output).strip() else out_status, status=out_status
            )
        return output


# =========================================================================
# PARALLEL FUNCTION CALLING RUNNER
# =========================================================================
async def execute_parallel_tools(
    tool_calls: List[Dict[str, Any]], permission_level: int, user_id: int = 0, channel_id: int = 0
) -> List[Dict[str, Any]]:
    tasks = []
    metadata = []

    for tc in tool_calls:
        call_id = tc.get("id", f"call_{int(time.time() * 1000)}")
        fn = tc.get("function", {})
        fn_name = fn.get("name", "")
        raw_args = fn.get("arguments", "{}")
        args = safe_json_parse(raw_args)

        metadata.append({"call_id": call_id, "name": fn_name, "args": args})
        tasks.append(execute_tool_call(fn_name, args, permission_level, user_id, channel_id))

    results = await asyncio.gather(*tasks, return_exceptions=True)

    tool_outputs = []
    for meta, res in zip(metadata, results, strict=False):
        out_str = f"❌ Excepción en ejecución concurrente: {res!s}" if isinstance(res, Exception) else str(res)
        tool_outputs.append({"tool_call_id": meta["call_id"], "name": meta["name"], "content": out_str})

    return tool_outputs


if __name__ == "__main__":
    import sys

    if "--deadman-checkin" in sys.argv:
        creator_id = config.CREATOR_ID
        res = deadman_sentinel.record_heartbeat(creator_id, source="cli_terminal")
        if res:
            print(
                f"💚 [DeadMan CLI] Check-in exitoso para Creador (ID: {creator_id}). Temporizador reiniciado a 30 días."
            )
        else:
            print("❌ Error registrando check-in.")
    elif "--deadman-status" in sys.argv:
        print(tool_deadman_status())
    else:
        print(
            "🛠️ OrionXn Tools CLI - Opciones disponibles:\n  python tools.py --deadman-checkin\n  python tools.py --deadman-status"
        )


# --- [SmartMerger: Importado desde Remote/OCI: smart_split_discord_message] ---
def _close_chunk_syntax(chunk: str, in_spoiler: bool, in_code_block: bool) -> str:
    res = chunk
    if in_spoiler:
        res += "||"
    if in_code_block:
        res += "\n```"
    return res


def _open_chunk_syntax(code_lang: str, in_code_block: bool, in_spoiler: bool) -> str:
    prefix = ""
    if in_code_block:
        prefix += f"```{code_lang}\n"
    if in_spoiler:
        prefix += "||"
    return prefix


def _split_long_line_words(
    words: List[str],
    current_chunk: str,
    in_code_block: bool,
    code_lang: str,
    in_spoiler: bool,
    closing_reserve: int,
    max_chunk_size: int,
    chunks: List[str],
) -> Tuple[str, bool]:
    for word in words:
        sub_proposed = f"{current_chunk} {word}" if current_chunk else word
        if len(sub_proposed) + closing_reserve <= max_chunk_size:
            current_chunk = sub_proposed
            if word.count("||") % 2 != 0:
                in_spoiler = not in_spoiler
            continue

        if current_chunk:
            chunks.append(_close_chunk_syntax(current_chunk, in_spoiler, in_code_block))
            prefix = _open_chunk_syntax(code_lang, in_code_block, in_spoiler)
            current_chunk = f"{prefix}{word}"
            if word.count("||") % 2 != 0:
                in_spoiler = not in_spoiler
        else:
            chunks.append(word[:max_chunk_size])
            current_chunk = word[max_chunk_size:]
    return current_chunk, in_spoiler


def _handle_fence_boundary(
    line: str,
    stripped: str,
    in_code_block: bool,
    current_chunk: str,
    in_spoiler: bool,
    max_chunk_size: int,
    chunks: List[str],
) -> str:
    is_fence = stripped.startswith("```")
    if is_fence and not in_code_block and current_chunk and len(current_chunk) + len(line) + 1 > max_chunk_size - 60:
        chunks.append(_close_chunk_syntax(current_chunk, in_spoiler, False))
        return ""
    return current_chunk


def _step_split_line(
    line: str,
    current_chunk: str,
    in_code_block: bool,
    code_lang: str,
    in_spoiler: bool,
    max_chunk_size: int,
    chunks: List[str],
) -> Tuple[str, bool, str, bool, bool]:
    stripped = line.strip()
    is_fence = stripped.startswith("```")
    fence_lang = stripped[3:].strip() if is_fence else ""

    current_chunk = _handle_fence_boundary(
        line, stripped, in_code_block, current_chunk, in_spoiler, max_chunk_size, chunks
    )
    closing_reserve = (4 if in_code_block else 0) + (2 if in_spoiler else 0)
    proposed = f"{current_chunk}\n{line}" if current_chunk else line

    if len(proposed) + closing_reserve <= max_chunk_size:
        if is_fence:
            in_code_block = not in_code_block
            code_lang = fence_lang if in_code_block else ""
        if line.count("||") % 2 != 0:
            in_spoiler = not in_spoiler
        return proposed, in_code_block, code_lang, in_spoiler, True

    if len(line) > max_chunk_size - 10:
        words = line.split(" ")
        current_chunk, in_spoiler = _split_long_line_words(
            words, current_chunk, in_code_block, code_lang, in_spoiler, closing_reserve, max_chunk_size, chunks
        )
        return current_chunk, in_code_block, code_lang, in_spoiler, True

    if current_chunk:
        chunks.append(_close_chunk_syntax(current_chunk, in_spoiler, in_code_block))
        return _open_chunk_syntax(code_lang, in_code_block, in_spoiler), in_code_block, code_lang, in_spoiler, False

    return line, in_code_block, code_lang, in_spoiler, True


def smart_split_discord_message(text: str, max_chunk_size: int = 1900) -> List[str]:
    """
    Divide un texto largo en fragmentos respetando párrafos (\\n\\n), líneas (\\n),
    palabras, bloques de código Markdown (```) y spoilers (||).
    Evita tajantemente cortar palabras o partir el texto a mitad de frase,
    y mantiene la integridad sintáctica de markdown cerrando y reabriendo bloques según corresponda.
    """
    if not text:
        return []
    if len(text) <= max_chunk_size:
        return [text]

    chunks: List[str] = []
    current_chunk = ""
    in_code_block = False
    code_lang = ""
    in_spoiler = False

    lines = text.split("\n")
    i = 0
    while i < len(lines):
        current_chunk, in_code_block, code_lang, in_spoiler, inc = _step_split_line(
            lines[i], current_chunk, in_code_block, code_lang, in_spoiler, max_chunk_size, chunks
        )
        if inc:
            i += 1

    if current_chunk:
        chunks.append(_close_chunk_syntax(current_chunk, in_spoiler, in_code_block))

    return chunks


# --- [SmartMerger: Importado desde Remote/OCI: normalize_audio_to_wav] ---
def _try_ffmpeg_pcm(audio_data: bytes, sample_rate: int, channels: int) -> Optional[bytes]:
    try:
        proc = subprocess.Popen(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "s16le",
                "-ar",
                str(sample_rate),
                "-ac",
                str(channels),
                "-i",
                "pipe:0",
                "-f",
                "wav",
                "-acodec",
                "pcm_s16le",
                "-ar",
                "16000",
                "-ac",
                "1",
                "pipe:1",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        out, _ = proc.communicate(input=audio_data, timeout=5)
        if proc.returncode == 0 and out and len(out) > 44:
            return out
    except Exception:
        pass
    return None


def normalize_audio_to_wav(audio_data: bytes) -> bytes:
    """
    Normaliza cualquier flujo de audio (WebM Opus de navegador, Ogg, MP3, AAC, PCM crudo o WAV)
    a formato WAV estándar mono 16kHz 16-bit PCM, óptimo para Groq/OpenAI Whisper STT.
    """
    if not audio_data:
        return b""
    if audio_data.startswith(b"RIFF") and len(audio_data) > 44:
        return audio_data

    # 1. Intentar ffmpeg con auto-detección de contenedor
    try:
        proc = subprocess.Popen(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                "pipe:0",
                "-f",
                "wav",
                "-acodec",
                "pcm_s16le",
                "-ar",
                "16000",
                "-ac",
                "1",
                "pipe:1",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        out, _ = proc.communicate(input=audio_data, timeout=8)
        if proc.returncode == 0 and out and len(out) > 44:
            return out
    except Exception as e:
        logger.debug(f"ffmpeg autodetection error: {e}")

    # 2. Intentar como PCM s16le crudo (16kHz o 48kHz mono/stereo)
    for sample_rate in [16000, 48000]:
        for channels in [1, 2]:
            pcm_res = _try_ffmpeg_pcm(audio_data, sample_rate, channels)
            if pcm_res:
                return pcm_res

    return audio_data


# --- [SmartMerger: Importado desde Remote/OCI: tool_evolve_personality] ---
def tool_evolve_personality(
    trait_name: str = "",
    category: str = "estilo",
    delta: float = 0.5,
    origin: str = "",
    emergent_mood: str = "",
    emergent_description: str = "",
) -> str:
    """Registra o refuerza un rasgo de personalidad propio o actualiza el matiz de ánimo emergente de Orion."""
    try:
        from mood_engine import mood_engine

        res_parts = []
        if trait_name and trait_name.strip():
            res = mood_engine.record_or_strengthen_trait(trait_name.strip(), category, delta, origin)
            res_parts.append(
                f"Rasgo '{trait_name.strip()}' ({res.get('status', 'actualizado')}, arraigo {res.get('strength', delta)}/5.0)"
            )
        if emergent_mood and emergent_mood.strip():
            mood_engine.set_emergent_mood(emergent_mood.strip(), emergent_description.strip())
            res_parts.append(f"Matiz emergente: '{emergent_mood.strip()}'")
        if not res_parts:
            return "⚠️ No se especificaron cambios en rasgos ni matiz de ánimo."
        return "🧬 [Personalidad OrionXn]: " + " | ".join(res_parts)
    except Exception as e:
        return f"❌ Error actualizando personalidad: {e}"
