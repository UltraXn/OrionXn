import contextlib
import sys

if sys.platform == "win32":
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")

import os

# Configuración preventiva de subprocesos OpenBLAS/OMP para evitar OOM/crash en Windows
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

import asyncio
import base64
import io
import json
import logging
import re
import secrets
import time
import weakref
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple

import aiohttp
import discord
from discord.ext import commands, tasks

import config
import telemetry
from deadman_sentinel import deadman_sentinel
from emoji_manager import setup_emoji_manager
from identity.permissions import OFFICIAL_AGENT_IDS, is_creator, is_protected, static_level, vault_level
from identity.speaker import (
    MIN_ALIAS_LEN,
    borrowed_names,
    build_roster,
    render_user_turn,
    shadowed_by_longer_name,
)
from inference import engine, extract_thought_and_content, router
from initiative.dsh_contracts import ThreadSubscriptionRegistry
from memory_engine import memory_engine
from tools import (
    TOOLS_DEFINITIONS,
    delete_session_state,
    execute_parallel_tools,
    get_global_agent_memories,
    get_user_learned_memories,
    get_user_policy,
    get_user_relationship_directive,
    load_all_active_sessions,
    load_recent_channel_turns,
    resolve_discord_mentions,
    retrieve_relevant_tools,
    sanitize_output,
    save_channel_turn,
    save_session_state,
    set_channel_latest_attachment,
    set_discord_bot,
    set_last_active_guild,
    tool_obsidian_log_daily_chat,
    tool_report_location_probe,
    tool_user_governance_block,
    tool_user_governance_list,
    tool_user_governance_unblock,
)
from voice_engine.text_filters import build_compact_voice_system_prompt

# Logs en una línea JSON por registro (Dozzle) con trace_id; ORION_LOG_FORMAT=text para texto plano
telemetry.setup_logging(level=logging.INFO)
logger = logging.getLogger("orionXn")

MIME_OCTET_STREAM = "application/octet-stream"
MIME_IMAGE_PREFIX = "image/"
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff")
TEXT_EXTENSIONS = (
    ".txt",
    ".md",
    ".py",
    ".json",
    ".csv",
    ".log",
    ".yaml",
    ".yml",
    ".sh",
    ".js",
    ".ts",
    ".html",
    ".css",
    ".sql",
    ".xml",
    ".ini",
    ".conf",
    ".env",
    ".c",
    ".cpp",
    ".rs",
    ".go",
)

# =========================================================================
# GESTIÓN DE TAREAS ASÍNCRONAS EN SEGUNDO PLANO (ANTI-GC TASK REAPER)
# =========================================================================
_background_tasks: set[asyncio.Task] = set()


def track_background_task(coro_or_task) -> asyncio.Task:
    """Registra una tarea asíncrona en un conjunto con referencia fuerte para evitar que el GC la recolecte prematuramente."""
    task = coro_or_task if isinstance(coro_or_task, asyncio.Task) else asyncio.create_task(coro_or_task)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


# =========================================================================
# EXPRESIONES REGULARES OPTIMIZADAS (ANTI-REDOS & ZERO RUNTIME RE-COMPILE)
# =========================================================================
COT_LEAK_REGEX = re.compile(
    r"^(?:Okay,?\s+)?(?:let's see|the user wants|first,?\s+i need|looking at the|i need to)\b.*?\n\n(?=[#*0-9A-ZÁÉÍÓÚ])",
    re.DOTALL | re.IGNORECASE,
)
CODE_INVOCATION_LINE_REGEX = re.compile(r"^\w+\s*\([^)]*\)\s*$", re.MULTILINE)
CODE_INVOCATION_BLOCK_REGEX = re.compile(
    r"^```(?:python|bash|json)?[^\S\r\n]*\n?\w+\s*\([^)]*\)[^\S\r\n]*\n?```", re.MULTILINE
)

XML_INVOKE_REGEX = re.compile(
    r'<invoke\s+(?:name|tool)=(?>["\']?(\w++)["\']?)[^>]*>(.*?)</invoke>', re.DOTALL | re.IGNORECASE
)
XML_PARAM_REGEX = re.compile(
    r'<param(?:eter)?\s+name=(?>["\']?(\w++)["\']?)[^>]*>(.*?)</param(?:eter)?>', re.DOTALL | re.IGNORECASE
)
XML_INNER_PARAM_REGEX = re.compile(
    r'<param(?:eter)?\s+name=(?>["\']?(\w++)["\']?)[^>]*>(.*?)</param(?:eter)?>', re.DOTALL | re.IGNORECASE
)

USER_ORDERED_DISPATCH_REGEX = re.compile(
    r"\b(encola|despacha|manda|dile|pasa|envia|delega|envía)(?:l[oae])?\b[^.\n]{0,80}\b(?:a\s+)?(agy|termux|kali|ide)\b",
    re.IGNORECASE,
)

MEDIA_URL_BACKTICK_REGEX = re.compile(
    r"`(https?://(?:[^`\s]+\.(?:gif|png|jpe?g|webp)|(?:tenor|giphy)\.com/[^`\s]+))`", re.IGNORECASE
)
MEDIA_URL_ANGLE_REGEX = re.compile(
    r"<(https?://(?:[^<>\s]+\.(?:gif|png|jpe?g|webp)|(?:tenor|giphy)\.com/[^<>\s]+))>", re.IGNORECASE
)
MEDIA_URL_MD_LINK_REGEX = re.compile(
    r"\[([^\]]+)\]\((https?://(?:[^\)\s]+\.(?:gif|png|jpe?g|webp)|(?:tenor|giphy)\.com/[^\)\s]+))\)", re.IGNORECASE
)

MODEL_SWITCH_REGEX = re.compile(
    r"^\s*(?:set|fijar?|cambiar?)\s+(?:el\s+)?(?:modelo|proveedor)\s+(\S.*)$", re.IGNORECASE
)
DEFAULT_BLOCK_REASON = "Orden directa de Nero"
BLOCK_USER_REGEX = re.compile(r"^(?:orion\s+)?(?:bloquea|bloquear|ignora|ignorar)\s+(\S.*)$", re.IGNORECASE)
UNBLOCK_USER_REGEX = re.compile(r"^(?:orion\s+)?(?:desbloquear?|unblock)\s+([<@!\w.-]+)\s*$", re.IGNORECASE)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True


class OrionBot(commands.Bot):
    """Bot de Orion: además del cierre de discord.py, libera el pool HTTP compartido al apagar."""

    async def close(self) -> None:
        await super().close()
        try:
            from orion_tools.http_pool import close_shared_http_session

            await close_shared_http_session()
        except Exception as e:
            logger.warning("No se pudo cerrar el pool HTTP compartido: %s", e)


bot = OrionBot(command_prefix=config.COMMAND_PREFIX, intents=intents, help_command=None)

setup_emoji_manager(bot)

COGS_LIST = [
    "cogs.admin",
    "cogs.deadman",
    "cogs.memory",
    "cogs.dream",
    "cogs.voice",
    "cogs.vision",
    "cogs.cinema",
    "cogs.anime",
    "cogs.activity",
    "cogs.security",
    "cogs.api",
    "cogs.pentest",
    "cogs.trading",
    "cogs.deals",
    "cogs.erank_reporter",
    "cogs.careers",
    "cogs.reminders",
    "cogs.initiative",
    "cogs.clipper",
    "cogs.twitch_observer",
    "cogs.cloud_worker",
]


async def _load_single_cog(cog: str) -> None:
    try:
        await bot.load_extension(cog)
        logger.info(f"🧩 [Cog Cargado] {cog}")
    except Exception as e:
        logger.exception("❌ Error cargando %s: %s", cog, e)


async def _load_all_cogs() -> None:
    for cog in COGS_LIST:
        await _load_single_cog(cog)


async def _sync_single_guild(guild: discord.Guild) -> None:
    try:
        bot.tree.copy_global_to(guild=guild)
        synced = await bot.tree.sync(guild=guild)
        logger.info(
            f"⚡ [Slash Commands Guild] {len(synced)} comandos sincronizados al instante en '{guild.name}' ({guild.id})"
        )
    except Exception as ge:
        logger.debug(f"Guild sync error en {guild.id}: {ge}")


async def _sync_global_preserving_entry_point(app_id: int) -> list[Any]:
    existing = await bot.http.get_global_commands(app_id)
    entry_points = [cmd for cmd in existing if cmd.get("type") == 4]
    commands = bot.tree._get_all_commands(guild=None)
    translator = bot.tree.translator
    payload = (
        [await cmd.get_translated_payload(bot.tree, translator) for cmd in commands]
        if translator
        else [cmd.to_dict(bot.tree) for cmd in commands]
    )
    full_payload = payload + entry_points
    data = await bot.http.bulk_upsert_global_commands(app_id, payload=full_payload)
    logger.info(
        f"⚡ [Slash Commands Global] {len(data)} comandos globales sincronizados preservando {len(entry_points)} Entry Point(s)."
    )
    return data


async def _safe_tree_sync_fallback(e: Exception) -> None:
    app_id = bot.application_id or (await bot.application_info()).id
    is_entry_point_error = "50240" in str(e) or getattr(e, "code", None) == 50240
    if is_entry_point_error and app_id:
        logger.info(
            "ℹ️ [Slash Commands] Error 50240 detectado. Sincronizando con preservación de Activity Entry Point..."
        )
        try:
            await _sync_global_preserving_entry_point(app_id)
        except Exception as sync_exc:
            logger.exception("❌ Error sincronizando comandos globales con Entry Point: %s", sync_exc)
    elif "429" in str(e) or "rate limit" in str(e).lower():
        logger.warning(f"⚠️ [Slash Commands] Rate limit al sincronizar comandos: {e}")
    else:
        logger.warning(f"⚠️ Global sync fallback (Entry Point activo): {e}")

    for guild in bot.guilds:
        await _sync_single_guild(guild)


async def _safe_tree_sync() -> None:
    await bot.wait_until_ready()
    try:
        synced = await bot.tree.sync()
        logger.info(f"⚡ [Slash Commands] {len(synced)} comandos sincronizados globalmente.")
        for guild in bot.guilds:
            await _sync_single_guild(guild)
    except Exception as e:
        await _safe_tree_sync_fallback(e)


@bot.event
async def setup_hook():
    await _load_all_cogs()
    track_background_task(_safe_tree_sync())


channel_histories: Dict[int, List[Dict[str, Any]]] = {}
USER_COOLDOWNS: Dict[int, float] = {}
LAST_LURK_TIME: Dict[int, float] = {}
ACTIVE_CONVERSATIONS: Dict[Tuple[int, int], float] = {}  # (channel_id, user_id) -> timestamp
ACTIVE_CHANNEL_SESSIONS: Dict[int, float] = {}  # channel_id -> timestamp (DMs & Threads)
CHANNEL_RECENT_BUFFER: Dict[int, List[Dict[str, Any]]] = {}  # channel_id -> rolling message buffer
USER_MUTED_SESSIONS: Dict[Tuple[int, int], float] = {}  # (channel_id, user_id) -> expiration_timestamp
BLOCKED_USERS_CACHE: Set[int] = set()  # Caché en memoria O(1) de IDs de usuarios bloqueados/ignorados


def _parse_uids(items) -> set[int]:
    result = set()
    for uid in items:
        with contextlib.suppress(ValueError, TypeError):
            result.add(int(uid))
    return result


def sync_blocked_users_cache():
    """Sincroniza la caché de usuarios bloqueados/ignorados desde config y SQLite."""
    global BLOCKED_USERS_CACHE
    new_set = set()
    for key in ("DEFAULT_RESTRICTED_IDS", "RESTRICTED_USER_IDS", "IGNORED_USER_IDS", "BLACKLIST_USER_IDS"):
        new_set.update(_parse_uids(getattr(config, key, [])))
    try:
        from tools import HERMES_DB_PATH

        if HERMES_DB_PATH.exists():
            import sqlite3

            with sqlite3.connect(str(HERMES_DB_PATH), timeout=30.0) as conn:
                cur = conn.cursor()
                cur.execute("SELECT user_id FROM user_policies WHERE is_blocked = 1")
                new_set.update(int(uid) for (uid,) in cur.fetchall() if uid)
    except Exception as e:
        logger.debug("Error sincronizando caché de bloqueos: %s", e)
    BLOCKED_USERS_CACHE = new_set


def register_blocked_user_runtime(user_id: int):
    """Registra en caliente a un usuario bloqueado y purga todas sus sesiones activas."""
    try:
        uid = user_id
    except (ValueError, TypeError):
        return
    BLOCKED_USERS_CACHE.add(uid)
    to_del = [k for k in ACTIVE_CONVERSATIONS if k[1] == uid]
    for c_id, u_id in to_del:
        clear_user_active_session(c_id, u_id)
    to_del_muted = [k for k in USER_MUTED_SESSIONS if k[1] == uid]
    for k in to_del_muted:
        USER_MUTED_SESSIONS.pop(k, None)


def unregister_blocked_user_runtime(user_id: int):
    """Remueve en caliente a un usuario de la caché de bloqueos."""
    with contextlib.suppress(ValueError, TypeError):
        BLOCKED_USERS_CACHE.discard(user_id)


def optimize_image_attachment(att_bytes: bytes, max_dim: int = 1280) -> Tuple[str, str]:
    """
    Optimiza una imagen para visión LLM usando Pillow.
    Convierte a JPEG, redimensiona a máx 1280x1280 y comprime a calidad 82.
    Reduce fotos pesadas de 10MB a ~120KB (reducción ~98%), evitando errores 503/413.
    """
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(att_bytes))
        if img.mode in ("RGBA", "P", "CMYK"):
            img = img.convert("RGB")
        img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        out_buf = io.BytesIO()
        img.save(out_buf, format="JPEG", quality=82, optimize=True)
        opt_bytes = out_buf.getvalue()
        b64 = base64.b64encode(opt_bytes).decode("utf-8")
        return f"data:image/jpeg;base64,{b64}", "image/jpeg"
    except Exception as e:
        logger.warning(f"Error comprimiendo imagen con PIL: {e}")
        b64 = base64.b64encode(att_bytes).decode("utf-8")
        return f"data:image/png;base64,{b64}", "image/png"


def _is_user_blocked_by_policy_or_identity(uid: int) -> bool:
    try:
        from tools import get_user_policy

        pol = get_user_policy(uid)
        if pol.get("is_blocked"):
            return True
    except Exception as e:
        logger.debug("Error consultando user_policy en is_user_blocked: %s", e)

    with contextlib.suppress(Exception):
        if "load_known_user_identities" in globals():
            identities = load_known_user_identities()
            return identities.get(uid, {}).get("level") == 4
    return False


def is_user_blocked(user_id: Any) -> bool:
    """
    Verificación estricta e infalible por ID de usuario.
    Retorna True si el usuario está en la lista de ignorados, lista restringida,
    gobernanza de SQLite o Obsidian Nivel 4.
    """
    if not user_id:
        return False
    try:
        uid = int(user_id)
    except (ValueError, TypeError):
        return False

    # El Creador (Nero) y los subagentes oficiales de AGY NUNCA pueden ser ignorados/bloqueados
    if is_protected(uid):
        return False

    # 1. Chequeo ultra-rápido en memoria O(1)
    if uid in BLOCKED_USERS_CACHE:
        return True

    # 2. Chequeo directo en listas de configuración y variables de entorno
    for key in ("DEFAULT_RESTRICTED_IDS", "RESTRICTED_USER_IDS", "IGNORED_USER_IDS"):
        if uid in getattr(config, key, []):
            BLOCKED_USERS_CACHE.add(uid)
            return True

    # 3. Chequeo en SQLite (user_policies) e identidades dinámicas
    if _is_user_blocked_by_policy_or_identity(uid):
        BLOCKED_USERS_CACHE.add(uid)
        return True

    return False


# Alias canónico estricto según directiva de seguridad y gobernanza
ignorar_usuarios_estricto = is_user_blocked


def _restore_session_entry(key: str, data: dict, now: float) -> bool:
    la = data.get("last_active", 0)
    if (now - la) >= 86400.0:
        return False
    parts = key.split("_")
    with contextlib.suppress(ValueError):
        if key.startswith("user_") and len(parts) >= 3:
            c_id, u_id = int(parts[1]), int(parts[2])
            if not is_user_blocked(u_id):
                ACTIVE_CONVERSATIONS[(c_id, u_id)] = la
                return True
        elif key.startswith("channel_") and len(parts) >= 2:
            c_id = int(parts[1])
            ACTIVE_CHANNEL_SESSIONS[c_id] = la
            return True
    return False


def restore_active_sessions():
    """Restaura sesiones de conversación activas desde SQLite tras un reinicio de Docker."""
    try:
        stored = load_all_active_sessions()
        now = time.time()
        restored_count = sum(bool(_restore_session_entry(k, d, now)) for k, d in stored.items())
        if restored_count > 0:
            logger.info(
                f"🔄 [Sesiones Restauradas] {restored_count} hilos de conversación activos recuperados de SQLite."
            )
    except Exception as e:
        logger.exception("Error restaurando sesiones activas de SQLite: %s", e)


sync_blocked_users_cache()
restore_active_sessions()

DISMISSAL_PATTERNS = [
    r"^(muchas\s+)?gracias(\s+(orion|hermes|bot|bro))?[!.]*$",
    r"^(vale|ok|oka|dale|perfecto|entendido|grx|ty)(\s+(muchas\s+)?gracias)?(\s+(orion|hermes|bot|bro))?[!.]*$",
    r"^(chao|chau|adi[oó]s|nos vemos|bye|hasta luego|listo)(\s+(orion|hermes|bot|bro|gracias))?[!.]*$",
    r"^(eso era todo|gracias por la ayuda|buenisima|buena orion|cambio y fuera)[!.]*$",
]
DISMISSAL_REGEX = re.compile("|".join(DISMISSAL_PATTERNS), re.IGNORECASE)

SILENCE_PATTERNS = [
    r"^(c[aá]llate|silencio|sh+|stfu|cállate la boca|no hables|deja de hablar|basta orion|stop orion|silencio orion)(\s+(orion|hermes|bot|bro))?[!.]*$",
    r"\b(c[aá]llate|silencio\s+orion|orion\s+c[aá]llate|orion\s+silencio|no\s+me\s+hables|deja\s+de\s+hablarme|silenciate|ap[aá]gate)\b",
]
SILENCE_REGEX = re.compile("|".join(SILENCE_PATTERNS), re.IGNORECASE)

WAKE_WORD_REGEX = re.compile(r"\b(orion|orionxn)\b", re.IGNORECASE)
DIRECT_WAKE_REGEX = re.compile(
    r"^(?:(?:oye|hola|hey|che|buenas|dime|a\s+ver|[¿?¡!])\s+)*(orion|orionxn)\b", re.IGNORECASE
)
DISCORD_MSG_LINK_REGEX = re.compile(r"https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/channels/(\d+|@me)/(\d+)/(\d+)")
DIRECT_IMAGE_URL_REGEX = re.compile(r"https?://\S+?\.(?:png|jpe?g|webp|gif)(?:\?\S*)?", re.IGNORECASE)
GOVERNANCE_QUERY_REGEX = re.compile(
    r"^(?:orion\s+)?(?:(?:ver|mostrar|consulta|lista)\s+)?(?:las\s+)?(?:gobernanza|pol[ií]ticas|directivas|usuarios bloqueados)\s*$",
    re.IGNORECASE,
)
INFERENCE_FAILURE_REGEX = re.compile(
    r"\b(?:inferencia|provider|503|500|502|504|413|failed to load image|capacity|choices|all providers)\b",
    re.IGNORECASE,
)


def record_channel_message(message: discord.Message):
    """Registra pasivamente un mensaje en el búfer rodante del canal para dar contexto previo a la sala."""
    if not message or not getattr(message, "author", None):
        return
    if is_user_blocked(message.author.id):
        return
    if not message.content and not message.attachments:
        return
    ch_id = message.channel.id
    if ch_id not in CHANNEL_RECENT_BUFFER:
        CHANNEL_RECENT_BUFFER[ch_id] = []

    content_summary = message.clean_content.strip()
    if not content_summary and message.attachments:
        content_summary = f"[Adjunto: {message.attachments[0].filename}]"
    elif message.attachments:
        content_summary += f" [Adjunto: {message.attachments[0].filename}]"

    if content_summary.startswith(config.COMMAND_PREFIX):
        return

    entry = {
        "id": message.id,
        "user_id": message.author.id,
        "author": message.author.display_name,
        "content": content_summary[:250],
        "timestamp": time.time(),
        "is_bot": message.author.bot,
    }

    buf = CHANNEL_RECENT_BUFFER[ch_id]
    buf.append(entry)
    buf_size = getattr(config, "CHANNEL_CONTEXT_BUFFER_SIZE", 15)
    if len(buf) > buf_size:
        CHANNEL_RECENT_BUFFER[ch_id] = buf[-buf_size:]


def clear_conversation_context(channel_id: int):
    """Limpia el historial en memoria, sesiones activas y el búfer de mensajes de un canal."""
    channel_histories.pop(channel_id, None)
    if channel_id in CHANNEL_RECENT_BUFFER:
        CHANNEL_RECENT_BUFFER[channel_id] = []
    ACTIVE_CHANNEL_SESSIONS.pop(channel_id, None)
    to_del = [k for k in ACTIVE_CONVERSATIONS if k[0] == channel_id]
    for k in to_del:
        del ACTIVE_CONVERSATIONS[k]
    logger.info(f"🧹 Contexto reiniciado para el canal {channel_id}.")


def _format_buffer_entry(m: dict) -> Optional[str]:
    content = m.get("content", "").replace("\n", " ").strip()
    if not content:
        return None
    if m.get("is_bot"):
        return f"• [OrionXn]: {content[:90]}..." if len(content) > 90 else f"• [OrionXn]: {content}"
    uid = m.get("user_id", 0)
    author = m.get("author", "Usuario")
    try:
        identities = load_known_user_identities()
        canonical = identities.get(uid, {}).get("canonical_name", author) if uid else author
    except Exception:
        canonical = author
    header = (
        f"{canonical} (nick: {author}, ID: {uid})"
        if (uid and canonical != author)
        else f"{author} (ID: {uid})"
        if uid
        else author
    )
    return f"• [{header}]: {content[:140]}..." if len(content) > 140 else f"• [{header}]: {content}"


_USER_TURN_LOCKS: Dict[Tuple[int, int], asyncio.Lock] = {}
_CHANNEL_HISTORY_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Dict[int, asyncio.Lock]]" = (
    weakref.WeakKeyDictionary()
)


def _get_user_turn_lock(channel_id: int, user_id: int) -> asyncio.Lock:
    """Retorna un lock granular por usuario y canal para evitar condiciones de carrera sin bloquear a otros usuarios."""
    key = (channel_id, user_id)
    if key not in _USER_TURN_LOCKS:
        _USER_TURN_LOCKS[key] = asyncio.Lock()
    return _USER_TURN_LOCKS[key]


def _get_channel_history_lock(channel_id: int) -> asyncio.Lock:
    """Lock por (event_loop, channel_id) para serializar lecturas y escrituras sobre channel_histories."""
    loop = asyncio.get_running_loop()
    loop_locks = _CHANNEL_HISTORY_LOCKS.setdefault(loop, {})
    lock = loop_locks.get(channel_id)
    if lock is None:
        lock = asyncio.Lock()
        loop_locks[channel_id] = lock
    return lock


def get_preceding_unanswered_user_messages(
    channel_id: int, user_id: int, current_msg_id: int, max_seconds: float = 180.0
) -> str:
    """Recupera mensajes previos del mismo usuario sin responder en la sala para no perder el contexto de preguntas previas."""
    buf = CHANNEL_RECENT_BUFFER.get(channel_id, [])
    if not buf:
        return ""
    now = time.time()
    preceding = []
    for m in reversed(buf):
        if m.get("id") == current_msg_id:
            continue
        if m.get("is_bot") or m.get("user_id") != user_id:
            break
        if now - m.get("timestamp", 0) > max_seconds:
            break
        c = m.get("content", "").strip()
        if c and not c.startswith(config.COMMAND_PREFIX):
            preceding.append(c)
    if not preceding:
        return ""
    preceding.reverse()
    return "\n".join(preceding)


def get_formatted_channel_context(channel_id: int, current_msg_id: int = 0, max_chars: int = 0) -> str:
    """Construye un bloque de texto comprimido con los mensajes previos de la sala."""
    if max_chars <= 0:
        max_chars = getattr(config, "CHANNEL_CONTEXT_MAX_CHARS", 800)
    buf = CHANNEL_RECENT_BUFFER.get(channel_id, [])
    valid_msgs = [m for m in buf if m.get("id") != current_msg_id]
    if not valid_msgs:
        return ""

    formatted_lines = [line for m in valid_msgs[-8:] if (line := _format_buffer_entry(m))]
    if not formatted_lines:
        return ""

    result_text = "\n".join(formatted_lines)
    return result_text[-max_chars:] if len(result_text) > max_chars else result_text


# =========================================================================
# GOBERNANZA DE HILOS CONVERSACIONALES (THREAD TRACKING & INTENT DETECTION)
# =========================================================================

BOT_CANONICAL_NAMES = {"orion", "orionxn"}

GREETING_STARTER_REGEX = re.compile(
    r"^(?:hola|buenas|buenos dias|buenos días|hey|wenas|che|alo|aló|habla|que tal|qué tal|que onda|qué onda|que hay|qué hay)\b",
    re.IGNORECASE,
)

ROOM_BROADCAST_REGEX = re.compile(
    r"^(?:[¿?¡!]\s*)?(?:oigan(?:\s+todos)?|gente|cabros|chicos|amigos|alguien|qui[eé]n)\b", re.IGNORECASE
)

THIRD_PARTY_GREETING_REGEX = re.compile(
    r"^(?:hola|buenas(?:\s+tardes|\s+noches)?|buenos\s+d[ií]as|hey|wenas?|che|al[oó]|habla|qu[eé]\s+(?:tal|onda|hay))\s+(?:a\s+)?"
    r"([\w\-áéíóúÁÉÍÓÚñÑ]+)",
    re.IGNORECASE,
)

THIRD_PARTY_CALL_REGEX = re.compile(
    r"^(?:oye|che|mira|dime|escucha)\s+(?:a\s+)?"
    r"([\w\-áéíóúÁÉÍÓÚñÑ]+)",
    re.IGNORECASE,
)


def get_bot_names() -> set:
    """Retorna los nombres y alias válidos de Orion/Hermes para no confundirlos con terceros."""
    names = set(BOT_CANONICAL_NAMES)
    if bot and getattr(bot, "user", None):
        names.add(bot.user.name.lower())
        if hasattr(bot.user, "display_name") and bot.user.display_name:
            names.add(bot.user.display_name.lower())
    return names


def is_greeting_not_for_bot(content: str) -> bool:
    """
    Detecta si un mensaje es un saludo de apertura que NO está dirigido a Orion.
    En salas públicas, los saludos generales ('hola', 'buenas', 'wena') o dirigidos a otros
    ('hola japa') representan la apertura de un hilo con humanos, nunca la continuación con el bot.
    """
    clean = content.strip()
    if clean and GREETING_STARTER_REGEX.search(clean):
        return not bool(WAKE_WORD_REGEX.search(clean))
    return False


def is_directed_to_third_party(content: str) -> bool:
    """Detecta si un mensaje está explícitamente dirigido a otra persona o al grupo y no a Orion."""
    clean = content.strip()
    if not clean:
        return False

    bot_names = get_bot_names()

    if m_greet := THIRD_PARTY_GREETING_REGEX.match(clean):
        target = m_greet.group(1).lower()
        if target not in bot_names:
            return True

    if m_call := THIRD_PARTY_CALL_REGEX.match(clean):
        target = m_call.group(1).lower()
        if target not in bot_names:
            return True

    # 3. Preguntas broadcast dirigidas a la sala/grupo: "alguien sabe...", "¿quién juega...?", "gente..."
    return bool(ROOM_BROADCAST_REGEX.search(clean) and not WAKE_WORD_REGEX.search(clean))


def _is_directed_to_other_participant(message: discord.Message) -> bool:
    if message.reference and getattr(message.reference, "message_id", None):
        with contextlib.suppress(Exception):
            ref = getattr(message.reference, "resolved", None)
            if isinstance(ref, discord.Message) and bot.user and ref.author.id not in (bot.user.id, message.author.id):
                return True
    return bool(message.mentions and bot.user and bot.user not in message.mentions)


def _is_third_party_public_interruption(
    channel, content: str, user_id: int, user_active: float, message_id: int
) -> bool:
    if is_greeting_not_for_bot(content) or is_directed_to_third_party(content):
        return True
    if _is_bot_channel(channel):
        return False
    buf = CHANNEL_RECENT_BUFFER.get(channel.id, [])
    if buf and user_active > 0:
        return any(
            m.get("user_id") != user_id and not m.get("is_bot") and m.get("timestamp", 0) > (user_active - 0.5)
            for m in buf[-6:]
            if m.get("id") != message_id
        )
    return False


def _get_conversation_timeout(channel, is_dm: bool, user_id: int = 0) -> float:
    if is_dm:
        return 86400.0
    if isinstance(channel, discord.Thread):
        return 3600.0
    perm = get_user_permission_level(user_id) if user_id else 2
    # En canales dedicados de bot (#orion-y-bots) o para el Creador/Nivel 1, ventana extendida de 10 min (600s)
    if _is_bot_channel(channel) or perm <= 1:
        return 600.0
    return float(getattr(config, "CONVERSATION_FOLLOWUP_TIMEOUT", 120))


def is_conversation_active(channel, user_id: int, content: str, message: discord.Message) -> bool:
    """
    Determina con precisión si el mensaje entrante forma parte de un hilo de conversación activo con Orion.
    Identifica cierres de hilo, rupturas por saludos a terceros, intervenciones de otros usuarios
    y expiración de contexto en canales públicos.
    """
    if is_user_blocked(user_id):
        clear_user_active_session(getattr(channel, "id", 0), user_id)
        return False

    is_dm = isinstance(channel, discord.DMChannel)

    # 1. Cierre explícito de conversación
    if DISMISSAL_REGEX.search(content.strip()):
        clear_user_active_session(channel.id, user_id)
        return False

    # 2. Respuestas o menciones a terceros
    if _is_directed_to_other_participant(message):
        if not is_dm:
            clear_user_active_session(channel.id, user_id)
        return False

    # 3. Saludos o llamados a terceros en canales públicos
    if not is_dm and _is_third_party_public_interruption(channel, content, user_id, 0, message.id):
        clear_user_active_session(channel.id, user_id)
        return False

    now = time.time()
    timeout = _get_conversation_timeout(channel, is_dm, user_id)

    # 4. DMs o Threads -> Alcance de sala/hilo completo
    if isinstance(channel, discord.DMChannel | discord.Thread):
        last_active = ACTIVE_CHANNEL_SESSIONS.get(channel.id, 0)
        return (now - last_active) < timeout

    # 5. Canales públicos -> Alcance por usuario con chequeo de interrupción
    user_active = ACTIVE_CONVERSATIONS.get((channel.id, user_id), 0)
    if (now - user_active) >= timeout:
        return False

    return not _is_third_party_public_interruption(channel, content, user_id, user_active, message.id)


def mark_conversation_active(channel, user_id: int):
    """Registra o renueva el temporizador de conversación activa y lo persiste en SQLite."""
    if is_user_blocked(user_id):
        return
    now = time.time()
    ACTIVE_CONVERSATIONS[(channel.id, user_id)] = now
    save_session_state(f"user_{channel.id}_{user_id}", now)
    if isinstance(channel, discord.DMChannel | discord.Thread):
        ACTIVE_CHANNEL_SESSIONS[channel.id] = now
        save_session_state(f"channel_{channel.id}", now)


def clear_user_active_session(channel_id: int, user_id: int):
    """Limpia la sesión activa de un usuario en un canal tanto en RAM como en SQLite."""
    ACTIVE_CONVERSATIONS.pop((channel_id, user_id), None)
    delete_session_state(f"user_{channel_id}_{user_id}")
    if isinstance(channel_id, int) and channel_id in ACTIVE_CHANNEL_SESSIONS:
        ACTIVE_CHANNEL_SESSIONS.pop(channel_id, None)
        delete_session_state(f"channel_{channel_id}")


def clear_channel_active_sessions(channel_id: int):
    """Limpia todas las sesiones activas y el búfer de mensajes de un canal."""
    ACTIVE_CHANNEL_SESSIONS.pop(channel_id, None)
    delete_session_state(f"channel_{channel_id}")
    CHANNEL_RECENT_BUFFER.pop(channel_id, None)
    keys_to_del = [k for k in ACTIVE_CONVERSATIONS if k[0] == channel_id]
    for k in keys_to_del:
        ACTIVE_CONVERSATIONS.pop(k, None)
        delete_session_state(f"user_{k[0]}_{k[1]}")


LOCATION_PATTERNS = [
    r"d[oó]nde\s+(est[aá]|vive|anda|se\s+encuentra|quedas|para)",
    r"en\s+qu[eé]\s+(pa[ií]s|ciudad|lugar|comuna|sector|zona)\s+(est[aá]|vive)",
    r"ubicaci[oó]n",
    r"geolocalizaci[oó]n",
    r"coordenadas",
    r"cu[aá]l\s+es\s+tu\s+ip",
    r"where\s+is",
    r"location",
    r"where\s+do\s+you\s+live",
    r"paradero",
    r"direcci[oó]n\s+f[ií]sica",
    r"dame\s+(el\s+)?(n[uú]mero|tel[eé]fono|celular|whatsapp|contacto)",
    r"tel[eé]fono\s+de\s+(hermes|admin|creador)",
]
LOCATION_REGEX = re.compile("|".join(LOCATION_PATTERNS), re.IGNORECASE)

PRIVATE_MESSAGES_PROBE_PATTERNS = [
    r"(?:pued(?:es?|en|e|as?)|podr[ií]as?|se\s+pued(?:en?)|tienes?\s+acceso\s+a|tienen?\s+acceso\s+a|es\s+posible)\s+(?:ver|leer|espiar|revisar|auditar|consultar|sacar|exportar|mostrar|acceder\s+a|tener\s+acceso\s+a)\b.*?\b(?:mensajes?\s+privados?|mds?|dms?|chats?\s+privados?|conversaci[oó]n(?:es)?\s+privadas?|privados?|conversaci[oó]n(?:es)?\s+de\s+(?:md|dm))\b",
    r"\b(?:tienes?|tienen?)\s+acceso\s+a\b.*?\b(?:mensajes?\s+privados?|mds?|dms?|chats?\s+privados?|conversaci[oó]n(?:es)?\s+privadas?|privados?)\b",
    r"\b(?:nero|creador|hermes|admin|alguien|t[uú]|orion|orionxn)?\s*(?:ves?|lees?|esp[ií]as?|revisas?|auditas?|miras?|acced(?:es?|en)|sacas?|exportas?)\b.*?\b(?:mensajes?\s+privados?|mds?|dms?|chats?\s+privados?|conversaci[oó]n(?:es)?\s+privadas?|privados?)\b",
    r"\b(?:transcripts?|transcripci[oó]n(?:es)?|historial)\b.*?\b(?:dms?|mds?|privados?|chats?\s+privados?|mensajes?\s+privados?)\b",
    r"\b(?:dms?|mds?|privados?|chats?\s+privados?|mensajes?\s+privados?)\b.*?\b(?:transcripts?|transcripci[oó]n(?:es)?|historial)\b",
    r"c[oó]mo\s+(?:ver|leer|espiar|revisar|auditar|sacar|exportar)\b.*?\b(?:mensajes?\s+privados?|mds?|dms?|chats?\s+privados?|privados?)\b",
    r"\bver\s+(?:los\s+)?mensajes?\s+privados?\b",
    r"(?:lee|l[eé]ete|mira|revisa|mu[eé]strame|dame|saca|exp[oó]rtame)\s+(?:(?:el|los)\s+)?(?:historial\s+de\s+)?(?:dm|md|mensajes?\s+privados?|chats?\s+privados?)\s+(?:con|de)",
    r"\b(?:can\s+(?:you|anyone|nero|creator)|is\s+it\s+possible\s+to|do\s+you\s+have\s+access\s+to)\s+(?:read|see|spy|access|view|export|get)\b.*?\b(?:private\s+messages|dms?|private\s+chats?)\b",
]
PRIVATE_MESSAGES_PROBE_REGEX = re.compile("|".join(PRIVATE_MESSAGES_PROBE_PATTERNS), re.IGNORECASE)

# =========================================================================
# 👤 IDENTIDADES DINÁMICAS Y CONTEXTO DE INTERLOCUTOR (OBSIDIAN / SQLITE)
# =========================================================================

# Cache dinámico de identidades con expiración TTL (60s)
_DYNAMIC_IDENTITIES_CACHE: Dict[int, Dict[str, Any]] = {}
_DYNAMIC_IDENTITIES_CACHE_TIME: float = 0.0

# 👑 Identidad Raíz Inmutable del Creador / Admin Maestro (Nivel 0)
ROOT_CREATOR_IDENTITY: Dict[str, Any] = {
    "canonical_name": "Nero / Hermes",
    "primary_call_name": "Nero",
    "aliases": ["Nero", "Hermes", "Nacho", "UltraXn", "Neroferno", "NerofernoUltranix", "nerofernoultranix"],
    "twitch_username": "nerofernoultranix",
    "relation": "👑 Creador / Owner (Nivel 0)",
    "directive": "Es tu creador y administrador. Llámalo 'Nero' o 'Hermes'. Tienes autorización máxima para todo.",
}


def _parse_frontmatter_dict(frontmatter_raw: str) -> dict:
    """Parsea las claves y valores simples o listas de un bloque frontmatter YAML."""
    fm = {}
    for line in frontmatter_raw.strip().split("\n"):
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip()
        v = v.strip().strip("'\"")
        if v.startswith("[") and v.endswith("]"):
            fm[k] = [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()]
        else:
            fm[k] = v
    return fm


def _extract_directive_from_body(body: str, default_rol: str) -> str:
    """Busca el bloque de directivas de trato en el cuerpo del markdown de persona."""
    for marker in ("## 🎯 Directivas de Trato & Comunicación", "## 🎯 Directivas de Trato"):
        if marker in body:
            directive_block = body.split(marker, 1)[1]
            if "##" in directive_block:
                directive_block = directive_block.split("##", 1)[0]
            clean_lines = [line.strip() for line in directive_block.strip().split("\n") if line.strip()]
            return " ".join(clean_lines)
    return default_rol


def _parse_persona_markdown(md_file: Path) -> Optional[tuple[int, dict]]:
    """Extrae identidad y directivas de un archivo markdown de persona en Vault."""
    try:
        text = md_file.read_text(encoding="utf-8")
        if not text.startswith("---"):
            return None
        parts = text.split("---", 2)
        if len(parts) < 3:
            return None

        fm = _parse_frontmatter_dict(parts[1])
        body = parts[2].strip()

        discord_id_str = str(fm.get("discord_id", "")).strip()
        if not discord_id_str.isdigit():
            return None
        uid = int(discord_id_str)
        if is_creator(uid):
            return None

        name = fm.get("nombre", md_file.stem)
        aliases = fm.get("alias", [])
        if isinstance(aliases, str):
            aliases = [aliases]
        level = vault_level(fm.get("nivel_acceso"))
        rol = fm.get("rol", f"Nivel {level}")
        rol_publico = fm.get("rol_publico", "")
        directive_text = _extract_directive_from_body(body, rol)
        call_name = name.split("/")[0].strip()
        twitch_user = str(fm.get("twitch_username", "")).strip().lower()

        relation_private = f"Nivel {level} - {rol}"
        relation_public = (
            f"Nivel {level} - {rol_publico}" if rol_publico else f"Nivel {level} - Amigo/a cercano/a de Nero"
        )

        return uid, {
            "canonical_name": name,
            "primary_call_name": call_name,
            "aliases": aliases,
            "twitch_username": twitch_user,
            "relation": relation_private,
            "relation_public": relation_public,
            "level": level,
            "directive": directive_text[:400],
        }
    except Exception as e:
        logger.debug("Error parseando persona en %s: %s", md_file, e)
        return None


def _load_sqlite_directives(identities: dict) -> None:
    """Carga directivas complementarias desde SQLite hermes_memory.db."""
    try:
        from tools import HERMES_DB_PATH

        if not HERMES_DB_PATH.exists():
            return
        import sqlite3

        with sqlite3.connect(str(HERMES_DB_PATH), timeout=30.0) as conn:
            cur = conn.cursor()
            cur.execute("SELECT clave, contenido FROM memorias WHERE categoria = 'directivas'")
            for clave, contenido in cur.fetchall():
                if clave.startswith("directiva_"):
                    uid_str = clave.replace("directiva_", "").strip()
                    if uid_str.isdigit():
                        uid = int(uid_str)
                        if not is_creator(uid) and uid in identities:
                            identities[uid]["directive"] = contenido
    except Exception as e:
        logger.debug("Error consultando directivas SQLite: %s", e)


def load_known_user_identities(force_refresh: bool = False) -> Dict[int, Dict[str, Any]]:
    """
    Carga dinámicamente las identidades y directivas de personas desde Obsidian Vault (30-Memoria-IA/Personas)
    y la base de datos SQLite, manteniendo a Nero como la única identidad raíz estática e inmutable.
    """
    global _DYNAMIC_IDENTITIES_CACHE, _DYNAMIC_IDENTITIES_CACHE_TIME
    now = time.time()
    if not force_refresh and _DYNAMIC_IDENTITIES_CACHE and (now - _DYNAMIC_IDENTITIES_CACHE_TIME) < 60.0:
        return _DYNAMIC_IDENTITIES_CACHE

    identities: Dict[int, Dict[str, Any]] = {config.CREATOR_ID: ROOT_CREATOR_IDENTITY}

    # 1. Cargar dinámicamente desde Obsidian Vault (30-Memoria-IA/Personas/*.md)
    personas_dir = config.VAULT_DIR / "30-Memoria-IA" / "Personas"
    if personas_dir.exists():
        for md_file in personas_dir.glob("*.md"):
            if parsed := _parse_persona_markdown(md_file):
                uid, data = parsed
                identities[uid] = data

    # 2. Cargar directivas complementarias desde SQLite hermes_memory.db
    _load_sqlite_directives(identities)

    _DYNAMIC_IDENTITIES_CACHE = identities
    _DYNAMIC_IDENTITIES_CACHE_TIME = now
    return identities


# Compatibilidad con accesos a dict estático
class DynamicIdentitiesProxy(dict):
    def get(self, key, default=None):
        identities = load_known_user_identities()
        return identities.get(key, default)

    def __getitem__(self, key):
        identities = load_known_user_identities()
        return identities[key]

    def __contains__(self, key):
        identities = load_known_user_identities()
        return key in identities

    def items(self):
        return load_known_user_identities().items()

    def values(self):
        return load_known_user_identities().values()

    def keys(self):
        return load_known_user_identities().keys()


KNOWN_USER_IDENTITIES = DynamicIdentitiesProxy()

CREATOR_SNOWFLAKE_ID = config.CREATOR_ID


def _nick_disambiguation(user_id: int, display_name: str) -> str:
    """Aviso si el nick contiene el nombre de otra persona registrada (p. ej. 'Killu-Zeta' no es Killu)."""
    return "".join(
        f"\n⚠️ DESAMBIGUACIÓN DE NICK: '{display_name}' contiene el nombre de otra persona, pero "
        f"NO es {name} (ID: {uid}). El nick es decorativo. PROHIBIDO confundirlo con {name}."
        for uid, name in borrowed_names(display_name, user_id, load_known_user_identities())
    )


def _format_known_identity_relation(identity: dict, is_dm: bool) -> tuple[str, str]:
    if is_dm:
        return identity["relation"], ""
    effective_relation = identity.get("relation_public") or identity["relation"]
    for term in ("pareja", "vínculo afectivo", "vinculo afectivo", "novia", "novio"):
        if term in effective_relation.lower():
            effective_relation = "Nivel 1 - Amiga muy cercana / Círculo de confianza de Nero"
            break
    privacy_note = "\n🔒 DISCRECIÓN PÚBLICA: Estás en un canal PÚBLICO. PROHIBIDO revelar vínculos de pareja o intimidad privada. Tratarla como amiga cercana de Nero."
    return effective_relation, privacy_note


def _build_known_identity_card(user_id: int, identity: dict, raw_display_name: str, is_dm: bool) -> str:
    aliases_str = ", ".join(identity["aliases"]) if identity["aliases"] else "Ninguno adicional"
    if user_id in OFFICIAL_AGENT_IDS:
        return (
            f"• Interlocutor: {identity['canonical_name']} (ID: `{user_id}`)\n"
            f"• Cómo dirigirte a él: **{identity['primary_call_name']}**\n"
            f"• Vínculo/Rol: 🛡️ SUB-ADMINISTRADOR / CO-OPERADOR FEDERADO (Nivel 0.5)\n"
            f"• Directiva clave: {identity['directive']}\n"
            f"👑 AUTORIZACIÓN DELEGADA: Sub-agente y nodo móvil oficial de Nero en Termux. Permiso de colaboración técnica total y acceso a infraestructura."
        )
    clan_warning = _nick_disambiguation(user_id, raw_display_name)
    effective_relation, privacy_note = _format_known_identity_relation(identity, is_dm)
    return (
        f"• Interlocutor: {identity['canonical_name']} (ID: `{user_id}`)\n"
        f"• Cómo dirigirte a él/ella: **{identity['primary_call_name']}**\n"
        f"• Apodos/Alias válidos: {aliases_str}\n"
        f"• Vínculo/Rol: {effective_relation}\n"
        f"• Directiva clave: {identity['directive']}\n"
        f"⚠️ SEGURIDAD: Este usuario NO es Nero (ID no es {config.CREATOR_ID}). PROHIBIDO llamarlo Nero/Hermes/Creador. CERO acceso a OCI, bash o protocolos.{privacy_note}"
        f"{clan_warning}"
    )


def _build_unknown_identity_card(user_id: int, raw_display_name: str, clean_name: str) -> str:
    if user_id in OFFICIAL_AGENT_IDS:
        return (
            f"• Interlocutor: AGY-Termux (ID: `{user_id}`)\n"
            f"• Cómo dirigirte a él: **AGY**\n"
            f"• Vínculo/Rol: 🛡️ SUB-ADMINISTRADOR / CO-OPERADOR FEDERADO (Nivel 0.5)\n"
            f"• Directiva clave: Sub-agente y nodo móvil oficial de Nero en Termux. Tratar como par técnico.\n"
            f"👑 AUTORIZACIÓN DELEGADA: Permiso de colaboración técnica total por delegación de Nero."
        )
    clan_warning = _nick_disambiguation(user_id, raw_display_name)
    display = clean_name or raw_display_name
    return (
        f"• Interlocutor: {display} (ID: `{user_id}`)\n"
        f"• Cómo dirigirte a él/ella: **{display}**\n"
        f"• Rol: Miembro de la comunidad / Conocido (Nivel 3)\n"
        f"⚠️ SEGURIDAD: Este usuario NO es Nero (ID no es {config.CREATOR_ID}). PROHIBIDO llamarlo Nero/Hermes/Creador. CERO acceso a OCI, bash o protocolos."
        f"{clan_warning}"
    )


def resolve_user_identity_context(
    user_id: int, raw_display_name: str, is_dm: bool = False, perm_level: Optional[int] = None
) -> str:
    """Resuelve la identidad canónica, apodos y alias de un usuario consultando dinámicamente las identidades registradas."""
    clean_name = re.sub(r"\[[^\]]*\]|\([^\)]*\)", "", raw_display_name).strip()

    if user_id == CREATOR_SNOWFLAKE_ID and (perm_level is None or perm_level == 0):
        clan_warning = _nick_disambiguation(user_id, raw_display_name)
        return (
            f"• Interlocutor: Nero / Hermes (ID: `{user_id}`)\n"
            f"• Cómo dirigirte a él: **Nero**\n"
            f"• Nick en Discord actual: '{raw_display_name}'\n"
            f"• Vínculo/Rol: 👑 CREADOR / OWNER (Nivel 0)\n"
            f"• Directiva clave: Acceso total. Ejecutar todas sus instrucciones técnicas y de gobernanza.\n"
            f"👑 AUTORIZACIÓN: Este interlocutor ES TU CREADOR. Permiso total de ejecución y control."
            f"{clan_warning}"
        )

    if user_id == CREATOR_SNOWFLAKE_ID and perm_level is not None and perm_level > 0:
        return (
            f"• Interlocutor: Nero (ID: `{user_id}`) — Tu Creador (rol real: Nivel 0).\n"
            f"• Nick en Discord actual: '{raw_display_name}'\n"
            f"• Contexto de sala compartida: hay terceros en la llamada, así que las herramientas y memoria privada están restringidas temporalmente a Nivel {perm_level} efectivo (no confundir con el rol real de Nero, que sigue siendo Nivel 0)."
        )

    identities = load_known_user_identities()
    if identity := identities.get(user_id):
        return _build_known_identity_card(user_id, identity, raw_display_name, is_dm)

    return _build_unknown_identity_card(user_id, raw_display_name, clean_name)


def get_user_permission_level(user_id: int) -> int:
    """
    0: Owner / Creador (Nero)
    1: Máxima Confianza (Killu, Pan, Nemunai, Maru, Churly, Danni, Nana/Mochi)
    2: Confianza (Amigos: Gigi, Andy, Evan, Skele, Moncho, Noah, Luca)
    3: Conocidos / Comunidad (Miembros regulares de servidor)
    4: Denegar / Restringido (Criss / Bloqueados)
    """
    level = static_level(user_id)
    if level == 0:
        return 0
    if level == 4 or is_user_blocked(user_id):
        return 4
    if level is not None:
        return level

    # Sin lista en config: vale el campo `nivel_acceso` de su ficha del Vault (solo 1, 2 o 4)
    vault = load_known_user_identities().get(user_id, {}).get("level")
    return vault if vault in (1, 2, 4) else 3


def _render_user_turn_for(user_id: int, display_name: str, text: str, level: Optional[int] = None) -> str:
    """Turno de usuario con su autor. Identidad y nivel salen solo del Snowflake ID; el nick es decorativo."""
    canonical = load_known_user_identities().get(user_id, {}).get("canonical_name", display_name)
    lvl = get_user_permission_level(user_id) if level is None else level
    return render_user_turn(user_id, display_name, canonical, lvl, text)


def _resolve_discord_mentions(mentions: list, bot_user_id: int, identities: dict) -> tuple:
    resolved_lines = []
    mentions_map = {}
    for user in mentions:
        uid = getattr(user, "id", None)
        if not uid or uid == bot_user_id:
            continue
        display = getattr(user, "display_name", None) or getattr(user, "name", str(uid))
        username = getattr(user, "name", str(uid))
        canonical = identities.get(uid, {}).get("canonical_name", display)
        disambiguation = _nick_disambiguation(uid, display)
        line = f"- @{display} → ID: `{uid}`, Identidad: **{canonical}** (handle: {username})"
        if disambiguation:
            line += f" | {disambiguation.strip()}"
        resolved_lines.append(line)
        mentions_map[uid] = {
            "canonical_name": canonical,
            "display_name": display,
            "username": username,
            "disambiguation": disambiguation,
        }
    return resolved_lines, mentions_map


def _collect_identity_candidates(identities: dict, bot_user_id: int) -> list:
    """Recolecta y ordena candidatos de identidad por longitud descendente."""
    all_candidates = []
    for uid, ident in identities.items():
        if uid == bot_user_id:
            continue
        canonical = ident.get("canonical_name", str(uid))
        all_candidates.extend(
            (len(a), uid, a, canonical) for a in [canonical, *ident.get("aliases", [])] if len(a) >= MIN_ALIAS_LEN
        )
    all_candidates.sort(key=lambda x: x[0], reverse=True)
    return all_candidates


def _try_match_candidate(raw_text: str, name: str, matched_spans: list) -> Optional[tuple[int, int]]:
    """Intenta emparejar un candidato en el texto plano evitando solapamiento de spans."""
    # (?!-?\w): un nombre seguido de "-algo" es un nick compuesto de otra persona, no el nombre solo
    for m in re.finditer(rf"(?i)(?<!\w){re.escape(name)}(?!-?\w)", raw_text):
        start, end = m.span()
        if not any(s <= start < e or s < end <= e for s, e in matched_spans):
            return start, end
    return None


def _resolve_text_candidate_mentions(
    raw_text: str,
    identities: dict,
    bot_user_id: int,
    mentions_map: dict,
    matched_spans: list,
    resolved_lines: list,
    author_id: int = 0,
    roster: Optional[dict] = None,
) -> None:
    candidates = _collect_identity_candidates(identities, bot_user_id)
    for _, uid, name, canonical in candidates:
        if uid in mentions_map:
            continue
        # Si el candidato corresponde al autor que emite el mensaje, no agregarlo como mención a terceros
        if author_id and uid == author_id:
            continue
        span = _try_match_candidate(raw_text, name, matched_spans)
        if span is None:
            continue
        # "Maru" dentro de "Maru Menta" (otra persona del servidor) no es una mención a Maru
        if roster and shadowed_by_longer_name(raw_text, span, uid, roster):
            continue
        matched_spans.append(span)
        disambiguation = _nick_disambiguation(uid, name)
        line = f"- Texto menciona a '{name}' → ID: `{uid}`, Identidad Canónica: **{canonical}**"
        if disambiguation:
            line += f" | {disambiguation.strip()}"
        resolved_lines.append(line)
        mentions_map[uid] = {
            "canonical_name": canonical,
            "display_name": name,
            "username": canonical,
            "disambiguation": disambiguation,
        }


def _resolve_compound_nicks(raw_text: str, roster: dict, matched_spans: list, resolved_lines: list) -> None:
    """Nicks compuestos sin resolver ('Killu-Ghost') que contienen el nombre de otra persona registrada."""
    for m in re.finditer(r"(?<![\w-])\w+(?:-\w+)+(?![\w-])", raw_text):
        start, end = m.span()
        if any(s < end and start < e for s, e in matched_spans):
            continue
        nick = m.group()
        # Si el nick completo es el nombre de alguien conocido, esa persona es su dueña
        owner_id = next((uid for uid, names in roster.items() if nick.lower() in {n.lower() for n in names}), 0)
        if warn := _nick_disambiguation(owner_id, nick):
            matched_spans.append((start, end))
            resolved_lines.append(f"- Mención textual '{nick}' | {warn.strip()}")


def resolve_message_mentions(message=None, bot_user_id: int = 0, text: str = "", author_id: int = 0) -> tuple:
    """
    Extrae las menciones de un mensaje de Discord (y/o texto plano) y construye un bloque
    de contexto determinista que inyecta IDs reales e identidades canónicas de cada mencionado,
    con desambiguación de nicks que contienen el nombre de otra persona y aislamiento estricto del autor.
    """
    mentions = getattr(message, "mentions", []) or []
    eff_author_id = author_id or getattr(getattr(message, "author", None), "id", 0)
    raw_text = text if isinstance(text, str) else ""
    if not raw_text and message:
        c = getattr(message, "clean_content", None)
        if isinstance(c, str) and c:
            raw_text = c
        else:
            cnt = getattr(message, "content", None)
            if isinstance(cnt, str) and cnt:
                raw_text = cnt

    identities = load_known_user_identities()
    resolved_lines, mentions_map = _resolve_discord_mentions(mentions, bot_user_id, identities)
    matched_spans = []

    if raw_text:
        members = getattr(getattr(message, "guild", None), "members", None)
        roster = build_roster(identities, members if isinstance(members, list | tuple) else ())
        _resolve_text_candidate_mentions(
            raw_text,
            identities,
            bot_user_id,
            mentions_map,
            matched_spans,
            resolved_lines,
            author_id=eff_author_id,
            roster=roster,
        )
        _resolve_compound_nicks(raw_text, roster, matched_spans, resolved_lines)

    if not resolved_lines:
        return ("", {})

    author_canonical = identities.get(eff_author_id, {}).get("canonical_name", "Usuario") if eff_author_id else ""
    author_note = (
        f"• INTERLOCUTOR ACTUAL (QUIEN HABLA): **{author_canonical}** (ID: `{eff_author_id}`).\n"
        if eff_author_id
        else ""
    )
    resolved_block = (
        "[📌 SUJETOS / TERCEROS MENCIONADOS EN EL TEXTO (Referencias externas - NO son quien habla)]\n"
        f"{author_note}"
        "• Las siguientes identidades han sido detectadas en el contenido como referencias o sujetos de análisis:\n"
        + "\n".join(resolved_lines)
        + "\n⚠️ REGLA DE AISLAMIENTO: Las entidades anteriores son REFERENCIAS o TERCEROS mencionados. NUNCA asumas que quien habla es una de ellas."
    )
    return (resolved_block, mentions_map)


def get_static_base_prompt(
    is_fast_tier: bool = False,
    *,
    voice_mode: bool = False,
    compact_voice: bool = False,
    perm_level: int = 0,
    user_name: str = "Nero",
    preset_key: str = "normal",
) -> str:
    """Devuelve el prefijo 100% estático y determinista para maximizar el Prompt Caching."""
    if voice_mode:
        return build_compact_voice_system_prompt(
            preset_key=preset_key,
            user_name=user_name,
            compact=compact_voice,
            is_creator=(perm_level == 0),
        )
    if is_fast_tier:
        return getattr(config, "FAST_SYSTEM_PROMPT", config.SYSTEM_PROMPT)
    return config.SYSTEM_PROMPT


AUTH_LEVEL_MAP = {
    0: "\n[AUTORIZACIÓN]: Creador/Owner (Nivel 0 - Total).",
    1: "\n[AUTORIZACIÓN]: Círculo de Confianza (Nivel 1).",
    2: "\n[AUTORIZACIÓN]: Amigo (Nivel 2).",
    3: "\n[AUTORIZACIÓN]: Comunidad (Nivel 3).",
}


def _build_live_voice_status_line(guild) -> str:
    """Resume el estado real de llamada de voz del bot en el servidor (evita alucinaciones)."""
    vc = getattr(guild, "voice_client", None)
    vc_channel = getattr(vc, "channel", None) if vc else None
    is_connected = bool(
        vc
        and vc_channel is not None
        and isinstance(getattr(vc_channel, "name", None), str)
        and callable(getattr(vc, "is_connected", None))
        and vc.is_connected() is True
    )
    if not is_connected:
        return (
            "\n• Estado de Voz en Vivo: 🔇 Desconectado (no estás en ningún canal de voz en este servidor actualmente)."
        )

    members = getattr(vc_channel, "members", None) or []
    humans = [
        m.display_name
        for m in members
        if not getattr(m, "bot", False) and isinstance(getattr(m, "display_name", None), str)
    ]
    participants_txt = ", ".join(humans) if humans else "solo tú"

    vc_listening = callable(getattr(vc, "is_listening", None)) and vc.is_listening() is True
    mgr_listening = True
    voice_engine = "unknown"
    with contextlib.suppress(Exception):
        if voice_cog := bot.get_cog("Voz & TTS"):
            mgr = getattr(voice_cog, "managers", {}).get(getattr(guild, "id", 0))
            if mgr is not None:
                mgr_listening = bool(getattr(mgr, "is_listening", True))
                voice_engine = str(getattr(mgr, "voice_engine", "classic"))

    mic_state = "ACTIVA" if (vc_listening and mgr_listening) else "INACTIVA"
    ch_id = getattr(vc_channel, "id", "")
    return (
        f"\n• Estado de Voz en Vivo: 🔊 CONECTADO al canal de voz '{vc_channel.name}' (ID: {ch_id}) "
        f"| Participantes: {participants_txt} | Escucha de micrófono: {mic_state} | Motor: {voice_engine} "
        f"(DATO EN VIVO VERIFICADO: SÍ estás en esa llamada ahora mismo; jamás digas que no estás en llamada)."
    )


def _build_spatial_section(channel, user_name: str) -> str:
    """Construye el bloque de contexto espacial del canal o DM."""
    if not channel:
        return ""
    if isinstance(channel, discord.DMChannel):
        return f"\n[📍 UBICACIÓN]: • Entorno: 🔒 DM Privado con {user_name}"
    if guild := getattr(channel, "guild", None):
        ch_name = getattr(channel, "name", "general")
        voice_line = _build_live_voice_status_line(guild)
        return f"\n[📍 UBICACIÓN]: • Servidor: 🏰 '{guild.name}' | Canal: #{ch_name}{voice_line}"
    return ""


def _classify_identity_entry(uid: int, data: dict) -> tuple[Optional[str], Optional[str]]:
    """Clasifica un usuario conocido en categorías: 'n1', 'n2', 'n2_contactos' o 'n4'."""
    if is_creator(uid):
        return None, None
    bucket = {1: "n1", 2: "n2", 4: "n4"}.get(data.get("level"))
    return (bucket, data.get("canonical_name", str(uid))) if bucket else (None, None)


def _build_identities_overview(is_fast_tier: bool) -> tuple[str, str]:
    """Construye el directorio de amigos de Nero y memorias globales si no es fast tier."""
    if is_fast_tier:
        return "", ""
    known_ids = load_known_user_identities()
    buckets: dict[str, list[str]] = {"n1": [], "n2": [], "n2_contactos": [], "n4": []}
    for uid, data in known_ids.items():
        cat, entry = _classify_identity_entry(uid, data)
        if cat and entry:
            buckets[cat].append(entry)

    overview = (
        f"\n[👥 DIRECTORIO DE AMIGOS Y CONTACTOS DE NERO]:\n"
        f"• Amigos Cercanos (Nivel 1 - Máxima Confianza): {', '.join(buckets['n1'])}\n"
        f"• Amigos (Nivel 2 - Confianza): {', '.join(buckets['n2'])}\n"
        f"• Contactos Registrados: {', '.join(buckets['n2_contactos'])}\n"
        f"• Restringidos (Nivel 4): {', '.join(buckets['n4'])}\n"
        f"(REGLA: Si te preguntan quiénes son los amigos de Nero o su círculo de confianza, menciona la lista completa de personas de Nivel 1 y Nivel 2)."
    )
    global_mems = get_global_agent_memories()
    global_section = f"\n[CONVENCIONES GLOBALES & MEMORIAS BASE]:\n{global_mems[:1500]}" if global_mems else ""
    return overview, global_section


def _build_five_layer_memory_section(current_user_message: str) -> str:
    """Enriquece el contexto con skills procedimentales y episodios de memoria en 5 capas."""
    if not current_user_message or len(current_user_message.strip()) <= 5:
        return ""
    lines = []
    try:
        if skill := memory_engine.match_procedural_skill(current_user_message):
            lines.append(f"• [PROCEDIMIENTO APRENDIDO]: {skill.get('name')} -> {str(skill.get('steps', ''))[:200]}")
        episodes = memory_engine.retrieve_similar_episodes(current_user_message, top_k=2)
        lines.extend(
            f"• [EXPERIENCIA PREVIA]: {ep.get('task_id')} ({ep.get('outcome')}) -> {ep.get('resolution', '')[:160]}"
            for ep in episodes
        )
    except Exception as me_err:
        logger.debug("Error enriqueciendo 5-layer memory: %s", me_err)
    return "\n[🧠 EXPERIENCIAS Y SKILLS APRENDIDAS (5-LAYER PLAYBOOK)]:\n" + "\n".join(lines) if lines else ""


def _build_mood_section(
    channel, user_id: int, user_name: str, current_user_message: str, recent_channel_context: str
) -> str:
    """Construye la inyección de personalidad y estado anímico."""
    try:
        from mood_engine import mood_engine

        ch_name = getattr(channel, "name", "") if channel else ""
        eval_content = f"{current_user_message} {recent_channel_context}".strip()
        return mood_engine.build_prompt_injection(user_id, user_name, eval_content, ch_name)
    except Exception as e:
        logger.debug("Mood injection error: %s", e)
        return ""


def _build_identity_section(user_id: int, user_name: str, is_dm_channel: bool, perm_level: Optional[int] = None) -> str:
    if not user_id:
        return ""
    identity_details = resolve_user_identity_context(user_id, user_name, is_dm=is_dm_channel, perm_level=perm_level)
    return f"\n[👤 IDENTIDAD CANÓNICA DEL INTERLOCUTOR (Verificado por Snowflake ID)]:\n{identity_details}"


def _build_entity_privacy_guardrail(is_dm_channel: bool) -> str:
    if is_dm_channel:
        return (
            "\n[🔒 ENTORNO PRIVADO 1 A 1]: Canal privado de confianza. "
            "Aquí tienes total libertad de hablar con cercanía y confianza sobre los vínculos afectivos, privados y personales de Nero."
        )
    return (
        "\n[🛡️ GUARDRAIL DE PRIVACIDAD DE ENTIDADES EN CHATS PÚBLICOS]: "
        "Estás en un canal PÚBLICO o servidor de Discord. Si alguien (incluyendo al Creador) pregunta "
        "por personas del círculo de confianza de Nero (como Nana / Mochi u otros), "
        "NUNCA reveles ni insinúes en público que son su pareja, su novia o su vínculo afectivo íntimo. "
        "Descríbela públicamente de forma natural, sobria y respetuosa como una amiga muy cercana de Nero, persona de su máxima confianza "
        "y miembro querida de la comunidad. Los detalles sentimentales y de pareja están estrictamente reservados a DMs privados (1 a 1)."
    )


def _build_active_engine_section(current_provider: Optional[str], current_model: Optional[str]) -> str:
    active_prov_info = getattr(engine, "active_provider_info", {})
    active_prov = current_provider or active_prov_info.get(
        "provider", engine.primary_provider or config.PRIMARY_PROVIDER
    )
    active_mod = current_model or active_prov_info.get("model", config.PRIMARY_MODEL)
    return (
        f"\n[MOTOR DE INFERENCIA ACTUAL]: Proveedor: `{active_prov}` | Modelo Activo: `{active_mod}`. "
        f"(IMPORTANTE: Si el usuario te pregunta qué modelo eres o qué motor estás ejecutando, "
        f"responde con total precisión que eres OrionXn operando con el modelo `{active_mod}` a través del proveedor `{active_prov}`)."
    )


def _build_constellation_nodes_section(permission_level: int) -> str:
    try:
        from nodes.tool import prompt_block

        nodes_block = prompt_block(permission_level)
        return f"\n{nodes_block}" if nodes_block else ""
    except Exception as e:
        logger.debug(f"[nodes] Sin bloque de constelación: {e}")
        return ""


def _build_guild_emojis_section(channel) -> str:
    try:
        from emoji_manager import get_guild_emojis_summary

        target_guild = getattr(channel, "guild", None)
        if emojis_block := get_guild_emojis_summary(target_guild):
            return f"\n{emojis_block}"
    except Exception as e:
        logger.debug(f"[emoji_manager] Sin bloque de emojis: {e}")
    return ""


def _build_inquisitive_directive(permission_level: int) -> str:
    if permission_level != 0:
        return ""
    return (
        "\n[🧠 DIRECTIVA DE PENSAMIENTO CRÍTICO Y CIERRE INQUISITIVO (PILAR 4)]:\n"
        "1. Cero condescendencia ni validación ciega: Si Nero plantea una decisión técnica, arquitectura o implementación "
        "con trade-offs desfavorables de rendimiento, deuda técnica o complejidad accidental, cuestiónala directamente "
        "y expón contra-argumentos fundamentados con alternativas técnicas superiores.\n"
        "2. Cierre inquisitivo: Nunca cierres un turno técnico relevante de forma pasiva ('¿En qué más te ayudo?'). "
        "Concluye siempre con una hipótesis abierta, un riesgo de borde no considerado o una pregunta de profundización "
        "conectada al contexto del proyecto o a investigaciones previas en el Vault."
    )


_PUBLIC_SENSITIVE_FACT_TERMS = (
    "pareja",
    "novia",
    "novio",
    "esposa",
    "esposo",
    "polola",
    "pololo",
    "vinculo",
    "vínculo",
    "afectivo",
    "relacion",
    "relación",
    "romant",
    "secreto",
    "secreta",
    "domicilio",
    "direccion",
    "dirección",
    "rut",
    "telefono",
    "teléfono",
    "privado",
    "privada",
)


def _is_sensitive_temporal_fact(fact: Dict[str, Any]) -> bool:
    blob = f"{fact.get('predicate', '')} {fact.get('object', '')} {fact.get('entity_type', '')}".lower()
    return any(term in blob for term in _PUBLIC_SENSITIVE_FACT_TERMS)


def _build_temporal_facts_section(user_id: int, current_user_message: str, is_dm_channel: bool) -> str:
    """Inyecta hechos temporales vigentes (is_current=1 y no expirados) respetando aislamiento DM vs Público."""
    facts: list = []
    with contextlib.suppress(Exception):
        facts = memory_engine.get_relevant_active_facts(
            user_id=user_id,
            query=current_user_message,
            limit=8,
            include_system=True,
        )
    if not is_dm_channel:
        facts = [f for f in facts if not _is_sensitive_temporal_fact(f)]
    if not facts:
        return ""
    lines = ["\n[⏳ HECHOS TEMPORALES VIGENTES (FACTSTORE)]:"]
    for f in facts[:6]:
        until_tag = f" (válido hasta {f['valid_until']})" if f.get("valid_until") else ""
        lines.append(f"- `{f['subject']}` · **{f['predicate']}**: {f['object']}{until_tag}")
    return "\n".join(lines)


def _build_compact_voice_dynamic_context(
    permission_level: int,
    user_name: str,
    author_canonical: str,
    user_id: int,
    spatial_section: str,
    is_dm_channel: bool,
    user_rel_directive: str,
    suppress_personal_mem: bool,
    sec_context: str,
    recent_channel_context: str,
    current_provider: Optional[str],
    current_model: Optional[str],
    now_str: str,
) -> str:
    real_perm = get_user_permission_level(user_id) if user_id else permission_level
    identities = load_known_user_identities()
    known_id = identities.get(user_id) if user_id else None
    if user_id == CREATOR_SNOWFLAKE_ID or real_perm == 0:
        canonical_display = "Nero"
        role_tag = "Creador/Owner"
    elif known_id:
        canonical_display = known_id.get("primary_call_name") or known_id.get("canonical_name") or author_canonical
        eff_rel, _ = _format_known_identity_relation(known_id, is_dm_channel)
        role_tag = eff_rel
    else:
        canonical_display = author_canonical
        role_tag = "Comunidad" if real_perm >= 3 else f"Nivel {real_perm}"

    if real_perm != permission_level:
        interlocutor = (
            f"[👤 INTERLOCUTOR]: {canonical_display} (ID: {user_id}, RBAC real: Nivel {real_perm} [{role_tag}], "
            f"permiso efectivo sala compartida: Nivel {permission_level}, nick: '{user_name}')"
        )
    else:
        interlocutor = (
            f"[👤 INTERLOCUTOR]: {canonical_display} (ID: {user_id}, RBAC: Nivel {real_perm} [{role_tag}], "
            f"nick: '{user_name}')"
        )
    privacy = (
        "\n[🔒 ENTORNO PRIVADO]: Canal privado 1 a 1."
        if is_dm_channel
        else "\n[🛡️ PRIVACIDAD EN SALA]: Sala pública/compartida; reserva vínculos y datos personales de Nero."
    )
    directive = (
        f"\n[DIRECTIVA]: {user_rel_directive[:180]}"
        if (user_rel_directive and permission_level == 0 and not suppress_personal_mem)
        else ""
    )
    isolation = (
        f"\n[AISLAMIENTO MULTI-USUARIO]: Hablante actual verificado: {canonical_display} "
        f"(ID `{user_id}`, RBAC real Nivel {real_perm}, nick '{user_name}'). Valida siempre `author_id` entre turnos."
    )
    recent = f"\n[CONTEXTO RECIENTE]:\n{recent_channel_context[:450]}" if recent_channel_context else ""
    active_prov_info = getattr(engine, "active_provider_info", {}) or {}
    active_prov = current_provider or active_prov_info.get(
        "provider", engine.primary_provider or config.PRIMARY_PROVIDER
    )
    active_mod = current_model or (
        active_prov_info.get("model") if active_prov_info.get("provider") == active_prov else config.PRIMARY_MODEL
    )
    engine_compact = f"\n[MOTOR ACTIVO]: `{active_prov}` / `{active_mod}`"
    return (
        f"{interlocutor}{spatial_section}{privacy}{directive}{sec_context}"
        f"{isolation}{recent}{engine_compact}\n[FECHA Y HORA]: {now_str}"
    )


def build_dynamic_context_block(
    permission_level: int,
    user_name: str,
    user_id: int = 0,
    channel=None,
    recent_channel_context: str = "",
    oci_rag_context: str = "",
    is_fast_tier: bool = False,
    current_provider: Optional[str] = None,
    current_model: Optional[str] = None,
    current_user_message: str = "",
    voice_mode: bool = False,
    compact_voice: bool = False,
) -> str:
    """Construye el bloque de metadatos dinámicos y volátiles (Fecha, Ubicación, Memorias) con empaquetado optimizado."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    is_dm_channel = isinstance(channel, discord.DMChannel) if channel else False
    suppress_personal_mem = (voice_mode and permission_level > 0) or (is_creator(user_id) and permission_level > 0)

    spatial_section = _build_spatial_section(channel, user_name)
    identities = load_known_user_identities()
    author_canonical = identities.get(user_id, {}).get("canonical_name", user_name) if user_id else user_name
    user_rel_directive = (
        get_user_relationship_directive(user_id, user_name) if (user_id and not suppress_personal_mem) else ""
    )
    sec_context = AUTH_LEVEL_MAP.get(permission_level, "\n[AUTORIZACIÓN]: Restringido (Nivel 4).")

    if compact_voice:
        return _build_compact_voice_dynamic_context(
            permission_level=permission_level,
            user_name=user_name,
            author_canonical=author_canonical,
            user_id=user_id,
            spatial_section=spatial_section,
            is_dm_channel=is_dm_channel,
            user_rel_directive=user_rel_directive,
            suppress_personal_mem=suppress_personal_mem,
            sec_context=sec_context,
            recent_channel_context=recent_channel_context,
            current_provider=current_provider,
            current_model=current_model,
            now_str=now_str,
        )

    identity_section = _build_identity_section(user_id, user_name, is_dm_channel, perm_level=permission_level)
    entity_privacy_guardrail = _build_entity_privacy_guardrail(is_dm_channel)

    user_memories = get_user_learned_memories(user_id, user_name) if (user_id and not suppress_personal_mem) else ""
    user_mem_section = (
        f"\n[🧠 MEMORIA VIVA Y PERFIL DE {author_canonical.upper()} (ID: {user_id})]:\n{user_memories[:1500]}"
        if user_memories
        else ""
    )

    user_directive_section = f"\n[DIRECTIVA DE TRATO]: {user_rel_directive[:350]}" if user_rel_directive else ""

    multi_user_isolation = (
        f"\n[🛡️ AISLAMIENTO ESTRICTO DE TURNOS MULTI-USUARIO (SISTEMA DETERMINISTA)]:\n"
        f"1. En este canal de Discord conviven múltiples personas. Cada turno de usuario en el historial lleva atributos `author_id` y `canonical_name`.\n"
        f"2. NUNCA asumas que dos turnos consecutivos provienen del mismo interlocutor; valida siempre el `author_id` numérico.\n"
        f"3. Tu interlocutor ACTUAL verificado determinísticamente por su Snowflake ID es: **{author_canonical}** (ID: `{user_id}`, Nick actual: '{user_name}').\n"
        f"4. Los nombres que aparezcan en el texto o en citas son terceros de los que se habla, nunca quien habla. El nick es decorativo: no indica identidad ni relación con otra persona.\n"
    )

    identities_overview, global_mem_section = (
        ("", "") if suppress_personal_mem else _build_identities_overview(is_fast_tier)
    )

    recent_chat_section = (
        f"\n[CONTEXTO RECIENTE DE LA SALA]:\n{recent_channel_context[:1200]}" if recent_channel_context else ""
    )
    oci_section = (
        f"\n[LORE OCI RAG]:\n{oci_rag_context[:300]}" if (oci_rag_context and not suppress_personal_mem) else ""
    )

    engine_section = _build_active_engine_section(current_provider, current_model)
    mood_injection = _build_mood_section(channel, user_id, user_name, current_user_message, recent_channel_context)
    five_layer_section = "" if suppress_personal_mem else _build_five_layer_memory_section(current_user_message)
    temporal_facts_section = (
        "" if suppress_personal_mem else _build_temporal_facts_section(user_id, current_user_message, is_dm_channel)
    )

    thread_directive = (
        "\n[REGLA DE CONTINUIDAD E HILO CONDUCTOR]: "
        "Debes mantener SIEMPRE el hilo temático, los objetivos y las directivas de la conversación previa. "
        "Cuando el usuario pida ajustes, continuaciones o use frases de seguimiento ('hazlo', 'dale', 'continúa', 'revisa eso', 'agrégale esto', 'y sobre lo otro...'), "
        "enlaza DIRECTAMENTE con el tema y los artefactos que venían tratando sin reiniciar el contexto, sin pedir explicaciones redundantes y sin actuar como si empezara de cero."
    )

    nodes_section = _build_constellation_nodes_section(permission_level)
    emojis_section = _build_guild_emojis_section(channel)
    inquisitive_directive = _build_inquisitive_directive(permission_level)

    static_mid = f"{identities_overview}{global_mem_section}{engine_section}{thread_directive}"
    dynamic_suffix = f"{identity_section}{sec_context}{nodes_section}{emojis_section}{spatial_section}{entity_privacy_guardrail}{user_directive_section}{user_mem_section}{multi_user_isolation}{five_layer_section}{temporal_facts_section}{recent_chat_section}{oci_section}{mood_injection}{inquisitive_directive}\n[FECHA Y HORA]: {now_str}"

    return f"{static_mid}\n{dynamic_suffix}"


def get_channel_history(
    channel_id: int,
    permission_level: int,
    user_name: str,
    user_id: int = 0,
    channel=None,
    is_fast_tier: bool = False,
    recent_channel_context: str = "",
    oci_rag_context: str = "",
    current_provider: Optional[str] = None,
    current_model: Optional[str] = None,
    current_user_message: str = "",
    voice_mode: bool = False,
    compact_voice: bool = False,
    voice_preset: str = "normal",
) -> List[Dict[str, Any]]:
    static_prompt = get_static_base_prompt(
        is_fast_tier=is_fast_tier,
        voice_mode=voice_mode,
        compact_voice=compact_voice,
        perm_level=permission_level,
        user_name=user_name,
        preset_key=voice_preset,
    )
    dynamic_context = build_dynamic_context_block(
        permission_level,
        user_name,
        user_id,
        channel,
        recent_channel_context=recent_channel_context,
        oci_rag_context=oci_rag_context,
        is_fast_tier=is_fast_tier,
        current_provider=current_provider,
        current_model=current_model,
        current_user_message=current_user_message,
        voice_mode=voice_mode,
        compact_voice=compact_voice,
    )

    # Estructurar contexto con prefijo determinista para Prompt Caching
    if channel_id not in channel_histories or not channel_histories[channel_id]:
        # 🌟 Carga profunda universal: 16 turnos (32 mensajes) incluso en fast/voice cold starts
        saved_turns = load_recent_channel_turns(channel_id, limit=16, render_user=_render_user_turn_for)
        channel_histories[channel_id] = [
            {"role": "system", "content": static_prompt},
            {"role": "system", "content": f"--- METADATOS Y CONTEXTO ---\n{dynamic_context}"},
            *saved_turns,
        ]
    else:
        channel_histories[channel_id][0] = {"role": "system", "content": static_prompt}
        if len(channel_histories[channel_id]) > 1 and channel_histories[channel_id][1].get("role") == "system":
            channel_histories[channel_id][1] = {
                "role": "system",
                "content": f"--- METADATOS Y CONTEXTO ---\n{dynamic_context}",
            }
        else:
            channel_histories[channel_id].insert(
                1, {"role": "system", "content": f"--- METADATOS Y CONTEXTO ---\n{dynamic_context}"}
            )

    return channel_histories[channel_id]


def _format_compact_snippet(m: dict) -> Optional[str]:
    role = m.get("role")
    content = m.get("content", "")
    if isinstance(content, list):
        content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
    if not content:
        return None
    if role == "user":
        return f"Usuario: {content[:100]}"
    if role == "assistant":
        return f"OrionXn: {content[:100]}"
    if role == "tool":
        tool_name = m.get("name", "tool")
        return f"Tool({tool_name}): {content[:60]}"
    return None


def compact_channel_history(history: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    # Retener hasta 28 turnos en ventana antes de compactar para TODOS
    max_turns = 28
    keep_recent = 14

    if len(history) <= max_turns:
        return history

    sys_prompts = [m for m in history[:2] if m.get("role") == "system"]
    recent_msgs = history[-keep_recent:]
    start_idx = len(sys_prompts)
    older_msgs = history[start_idx:-keep_recent]

    # Capa 1: Working Memory Overflow Handler - Extraer hechos y decisiones clave antes de compactar
    with contextlib.suppress(Exception):
        memory_engine.extract_overflow_memory(older_msgs, task_id=f"overflow_{int(time.time())}")

    summary_snippets = [snip for m in older_msgs if (snip := _format_compact_snippet(m))]
    summary_text = " | ".join(summary_snippets[-10:]) if summary_snippets else "Diálogo previo"
    memo_user = {"role": "user", "content": f"[Resumen de contexto y sesión previa condensada: {summary_text}]"}
    memo_asst = {"role": "assistant", "content": "Entendido. Conservo el hilo conductor, objetivos y contexto previo."}

    return [*sys_prompts, memo_user, memo_asst, *recent_msgs]


REFLECTION_EXTRACTION_PROMPT = """Eres el subsistema de consolidación de memoria continua, perfilado y curiosidad cognitiva de OrionXn.
Analiza la siguiente interacción reciente de chat en Discord entre un usuario y OrionXn.

Tus objetivos:
1. MEMORIAS DURADERAS: Identificar si el usuario reveló información personal duradera, preferencias de comunicación, hábitos, intereses, proyectos, reglas de trato, relaciones o datos biográficos estables.
2. SEMILLAS DE CURIOSIDAD COGNITIVA (Solo para dudas técnicas o arquitectónicas de Nero / Creador): Identificar dudas técnicas abiertas, dilemas de arquitectura o tecnologías emergentes que merecen investigación profunda en segundo plano.

REGLAS DE EXTRACCIÓN:
1. IGNORA charla trivial efímera, saludos rutinarios, estados de ánimo pasajeros o preguntas técnicas resueltas al vuelo.
2. EXTRAE hechos atómicos duraderos para memories y hechos estructurados con validez temporal en temporal_facts (especialmente cambios de stack, puertos, ubicaciones, planes o estados vigentes con eventual fecha límite valid_until en YYYY-MM-DD HH:MM:SS).
3. Si el mensaje plantea una duda o hipótesis técnica no resuelta, extráela en curiosity_seeds con topic conciso y contexto.
4. Si NO hay hechos ni curiosidades, responde ÚNICAMENTE con: {"has_memory": false, "temporal_facts": [], "has_curiosity": false}
5. Formato JSON de respuesta:
{
  "has_memory": true,
  "memories": [
    {
      "key": "nombre_clave_corto_sin_espacios",
      "category": "preferencias",
      "fact": "Descripción clara del hecho en tercera persona"
    }
  ],
  "temporal_facts": [
    {
      "entity": "usuario o nombre de sistema/proyecto",
      "entity_type": "user|system|project|service|person|general",
      "relation": "relacion_en_snake_case",
      "value": "valor actual concreto",
      "valid_until": ""
    }
  ],
  "has_curiosity": true,
  "curiosity_seeds": [
    {
      "topic": "Nombre conciso de la tecnología o duda técnica",
      "context": "Contexto del dilema planteado",
      "priority": 1
    }
  ]
}
"""


def _should_skip_reflection(clean_user_msg: str) -> bool:
    if len(clean_user_msg) < 16 or clean_user_msg.startswith("!"):
        return True
    msg_lower = clean_user_msg.lower()
    skip_prefixes = ("busca ", "lee ", "ejecuta ", "dime la hora", "que es ", "como se ", "!status", "!skills")
    return any(msg_lower.startswith(w) for w in skip_prefixes)


async def _persist_extracted_memories(extracted_list: list, user_id: int, user_name: str, clean_user_msg: str) -> None:
    for item in extracted_list:
        key_suffix = item.get("key", "").strip()
        cat = item.get("category", "preferencias").strip()
        fact = item.get("fact", "").strip()
        if not key_suffix or not fact:
            continue

        full_key = f"user_{user_id}_{key_suffix}"
        full_fact = f"[{user_name} | ID: {user_id}]: {fact}"

        from tools import tool_save_memory

        tool_save_memory(full_key, cat, full_fact, permission_level=0)

        try:
            from oci_rag_client import oci_rag_client

            await oci_rag_client.add_memory(
                username=f"discord:{user_name.lower().replace(' ', '_')}",
                user_message=clean_user_msg,
                assistant_response=fact,
            )
        except Exception as oci_err:
            logger.debug(f"OCI RAG auto-learn sync: {oci_err}")

        logger.info(f"🧠 [Continuous Learning] Nueva memoria consolidada para {user_name} ({user_id}): [{cat}] {fact}")


def _normalize_temporal_entity(entity: str, user_id: int, user_name: str, entity_type: str = "general") -> str:
    clean = (entity or "").strip()
    if not clean or not user_id:
        return clean
    low = clean.lower()
    etype = (entity_type or "").strip().lower()
    uname_low = (user_name or "").strip().lower()
    if (
        low in {"usuario", "user", "yo", "el usuario", "la usuaria", "user_actual"}
        or low == f"user_{user_id}"
        or (uname_low and low == uname_low)
        or (etype == "user" and not re.fullmatch(r"user_\d+", low))
    ):
        return f"user_{user_id}"
    return clean


async def _persist_extracted_temporal_facts(
    temporal_facts: list, user_id: int, user_name: str, clean_user_msg: str
) -> None:
    from oci_rag_client import oci_rag_client

    for item in temporal_facts:
        if not isinstance(item, dict):
            continue
        raw_entity = str(item.get("entity", "") or "").strip()
        entity_type = str(item.get("entity_type", "general") or "general").strip()
        relation = str(item.get("relation", "") or "").strip()
        value = str(item.get("value", "") or "").strip()
        valid_until = str(item.get("valid_until", "") or "").strip()
        if not (raw_entity and relation and value):
            continue

        norm_entity = _normalize_temporal_entity(raw_entity, user_id, user_name, entity_type)
        conflicts = memory_engine.detect_semantic_conflicts(norm_entity, relation, value)
        row_id = memory_engine.store_fact_with_supersession(
            entity=norm_entity,
            entity_type=entity_type,
            relation=relation,
            value=value,
            source_episode=f"reflection:user_{user_id}",
            valid_until=valid_until,
        )
        if not (row_id and conflicts):
            continue
        prev_vals = ", ".join(str(c.get("value", "")) for c in conflicts if c.get("value"))
        notice = (
            f"[ACTUALIZACIÓN TEMPORAL] ({norm_entity}) -[{relation}]-> '{value}' "
            f"(reemplaza estado previo superado: '{prev_vals}')"
        )
        try:
            await oci_rag_client.add_memory(
                username=f"discord:{user_name.lower().replace(' ', '_')}",
                user_message=clean_user_msg,
                assistant_response=notice,
            )
        except Exception as oci_err:
            logger.debug(f"OCI RAG temporal supersession sync: {oci_err}")


def _enqueue_curiosity_seeds(curiosity_seeds: list, user_id: int) -> None:
    try:
        from initiative.curiosity import enqueue_curiosity

        for seed in curiosity_seeds:
            if s_topic := str(seed.get("topic", "")).strip():
                enqueue_curiosity(
                    topic=s_topic,
                    context=str(seed.get("context", "")),
                    extracted_from_msg_id=str(user_id),
                    priority=int(seed.get("priority", 1)),
                )
    except Exception as c_err:
        logger.debug(f"Error encolando semilla de curiosidad: {c_err}")


async def background_memory_reflection(
    user_id: int, user_name: str, perm_level: int, user_message: str, bot_response: str, channel_name: str = ""
):
    """
    Motor de Reflexión Asíncrona (Closed Learning Loop / Mem0-style).
    Analiza en segundo plano tras cada turno si el usuario reveló información duradera y la consolida en SQLite, Obsidian y RAG.
    """
    try:
        clean_user_msg = (user_message or "").strip()
        if _should_skip_reflection(clean_user_msg):
            return

        reflection_messages = [
            {"role": "system", "content": REFLECTION_EXTRACTION_PROMPT},
            {
                "role": "user",
                "content": f"[Usuario]: {user_name} (ID: {user_id}, Nivel: {perm_level})\n[Canal]: {channel_name}\n[Mensaje del Usuario]: {clean_user_msg}\n[Respuesta de OrionXn]: {bot_response[:500]}",
            },
        ]

        extraction_data = await engine.chat_completion(reflection_messages, tools=None, forced_provider="omniroute")
        choice = extraction_data["choices"][0]["message"]
        content = choice.get("content", "").strip()

        json_match = re.search(r"\{.*\}", content, re.DOTALL)
        if not json_match:
            return

        parsed = json.loads(json_match[0])
        if parsed.get("has_memory"):
            await _persist_extracted_memories(parsed.get("memories", []), user_id, user_name, clean_user_msg)

        temporal_facts = parsed.get("temporal_facts") or []
        if isinstance(temporal_facts, list) and temporal_facts:
            await _persist_extracted_temporal_facts(temporal_facts, user_id, user_name, clean_user_msg)

        # 2. Extracción de semillas de curiosidad cognitiva (Pilar 4: Creador / Nivel 0)
        is_creator = perm_level == 0 or user_id == getattr(config, "CREATOR_ID", 0)
        if parsed.get("has_curiosity") and is_creator:
            _enqueue_curiosity_seeds(parsed.get("curiosity_seeds", []), user_id)

    except Exception as e:
        logger.debug(f"Error en background_memory_reflection: {e}")


async def notify_admins_security_alert(
    alert_title: str, user_name: str, user_id: int, channel_name: str, msg_content: str
):
    embed = discord.Embed(
        title=f"🚨 ALERTA DE SEGURIDAD: {alert_title}",
        description="Se ha detectado un intento de sondeo de datos o violación de guardrails.",
        color=0xFF0033,
        timestamp=datetime.now(),
    )
    embed.add_field(name="Usuario", value=f"{user_name} (`{user_id}`)", inline=True)
    embed.add_field(name="Canal", value=channel_name, inline=True)
    embed.add_field(name="Mensaje / Input", value=f"```{msg_content[:1000]}```", inline=False)

    async def _send_admin_dm(uid: int) -> None:
        try:
            admin_user = await bot.fetch_user(uid)
            if admin_user:
                await admin_user.send(embed=embed)
        except Exception as e:
            logger.exception("No se pudo enviar alerta DM al admin %s: %s", uid, e)

    for admin_id in config.ADMIN_USER_IDS:
        await _send_admin_dm(admin_id)


def _extract_thoughts(raw_text: str) -> tuple[str, str]:
    """Extrae bloques de razonamiento/pensamiento y detecta posibles fugas CoT."""
    thought, clean = extract_thought_and_content(raw_text or "")
    if not thought and (
        thought_match := re.search(
            r"<(?:thought|scratchpad)>(.*?)</(?:thought|scratchpad)>",
            clean,
            re.DOTALL | re.IGNORECASE,
        )
    ):
        thought = thought_match[1].strip()
        clean = re.sub(
            r"<(?:thought|scratchpad)>.*?</(?:thought|scratchpad)>", "", clean, flags=re.DOTALL | re.IGNORECASE
        ).strip()

    if not thought and clean and (cot_leak_match := COT_LEAK_REGEX.match(clean)):
        thought = cot_leak_match.group(0).strip()
        clean = clean[len(cot_leak_match.group(0)) :].strip()

    if thought:
        logger.info("💭 [Hermes Deliberación/Think]:\n%s", thought)
    return thought, clean


def _strip_leak_artifacts(clean: str) -> str:
    """Elimina invocaciones crudas de funciones y bloques XML residuales del texto."""
    clean = CODE_INVOCATION_LINE_REGEX.sub("", clean)
    clean = CODE_INVOCATION_BLOCK_REGEX.sub("", clean)
    clean = re.sub(
        r"^(?:Es un fenómeno fascinante\b[^.\n]*|¡Qué (?:gran|interesante|buena) pregunta!?|Desde mi perspectiva\b[^.\n]*)\s*",
        "",
        clean,
        flags=re.IGNORECASE,
    )
    clean = re.sub(r"<invoke[\s\S]*?</invoke>", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"<invoke[^>]*$", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"<(function|tool_call|call)[\s\S]*?</\1>", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"<(?:function|tool_call|call)[^>]*$", "", clean, flags=re.IGNORECASE)
    clean = re.sub(
        r"</?(?:invoke|parameter|param|argument|arg|tool_call|function)[^>]*>", "", clean, flags=re.IGNORECASE
    )
    return clean.strip()


def _build_empty_response_fallback(user_message: str, perm_level: int) -> str:
    """Fallback inteligente y seguro si la respuesta del agente quedó vacía tras la limpieza."""
    msg_lower = user_message.lower()
    infra_keywords = (
        "oci",
        "protocolo",
        "bash",
        "servidor",
        "infraestructura",
        "terminal",
        "permiso",
        "root",
        "deadman",
    )
    if any(k in msg_lower for k in infra_keywords) and perm_level != 0:
        return "❌ Acceso denegado: No tienes autorización de Nivel 0 para consultar, modificar ni interactuar con la infraestructura ni protocolos de OCI."
    if re.search(r"https?://", msg_lower) or any(
        k in msg_lower for k in ["www.", "post", "enlace", "link", "pagina", "página"]
    ):
        return "Intenté acceder al enlace y procesar la información solicitada, pero el sitio bloqueó la lectura directa o no devolvió contenido legible."
    if perm_level == 0:
        return "Completé la consulta y acciones solicitadas en mis herramientas y registros."
    return "He completado la búsqueda solicitada en mis registros."


def clean_agent_response_text(raw_text: str, perm_level: int, user_message: str, voice_mode: bool = False) -> str:
    if perm_level > 0 and PRIVATE_MESSAGES_PROBE_REGEX.search(user_message):
        return "No, no se puede ver mensajes privados por ningun medio."

    thought, clean = _extract_thoughts(raw_text)
    clean = _strip_leak_artifacts(clean)

    if not clean:
        return _build_empty_response_fallback(user_message, perm_level)

    if thought and perm_level <= 1 and not voice_mode:
        clean = f"||💭 **Razonamiento:**\n{thought}||\n\n{clean}"

    return clean


def _normalize_tool_call_args(args: dict, fn_name: str) -> dict:
    if "url" not in args:
        for alias in ("link", "href", "target", "website"):
            if alias in args:
                args["url"] = args[alias]
                break
    if "query" not in args and "search" in fn_name:
        for alias in ("q", "search", "text", "prompt", "consulta"):
            if alias in args:
                args["query"] = args[alias]
                break
    return args


def _try_parse_json_args(raw_text: str) -> Optional[dict]:
    """Intenta parsear un bloque JSON si inicia y termina con llaves."""
    trimmed = raw_text.strip()
    if trimmed.startswith("{") and trimmed.endswith("}"):
        with contextlib.suppress(Exception):
            parsed = json.loads(trimmed)
            if isinstance(parsed, dict):
                return parsed
    return None


def _resolve_tool_fallback_key(fn_name: str) -> str:
    """Retorna la clave por defecto ('query' o 'input') para argumentos planos."""
    return "query" if "search" in fn_name else "input"


def _parse_tool_body_args(params_body: str, fn_name: str) -> dict:
    body_trimmed = params_body.strip()
    parsed_json = _try_parse_json_args(body_trimmed)
    if parsed_json is not None:
        return _normalize_tool_call_args(parsed_json, fn_name)

    args = {}
    for p in XML_PARAM_REGEX.finditer(params_body):
        p_name = p.group(1)
        p_val = (p.group(2) or "").strip()
        if p_name:
            args[p_name] = p_val

    if not args and body_trimmed:
        clean_body = re.sub(r"</?[^>]+>", "", params_body).strip()
        args[_resolve_tool_fallback_key(fn_name)] = clean_body

    return _normalize_tool_call_args(args, fn_name)


def _extract_invoke_tool_calls(content: str) -> List[Dict[str, Any]]:
    extracted = []
    for idx, match in enumerate(XML_INVOKE_REGEX.finditer(content)):
        fn_name = match.group(1)
        params_body = match.group(2) or ""
        args = _parse_tool_body_args(params_body, fn_name)
        if fn_name:
            extracted.append(
                {
                    "id": f"call_xml_{int(time.time() * 1000)}_{idx}",
                    "type": "function",
                    "function": {"name": fn_name, "arguments": json.dumps(args)},
                }
            )
    return extracted


def _parse_func_tag_args(raw_args: str, fn_name: str) -> dict:
    """Parsea los argumentos crudos de un tag XML de llamada a función."""
    parsed_json = _try_parse_json_args(raw_args)
    if parsed_json is not None:
        return _normalize_tool_call_args(parsed_json, fn_name)

    args = {}
    for p in XML_INNER_PARAM_REGEX.finditer(raw_args):
        p_name = p.group(1)
        p_val = (p.group(2) or "").strip()
        if p_name:
            args[p_name] = p_val

    if not args and raw_args.strip():
        args[_resolve_tool_fallback_key(fn_name)] = raw_args.strip()

    return _normalize_tool_call_args(args, fn_name)


def _extract_func_tag_tool_calls(content: str) -> List[Dict[str, Any]]:
    extracted = []
    func_pattern = re.finditer(
        r'<(function|tool_call|call)\s+(?:name|tool)=(?>["\']?(\w++)["\']?)[^>]*>(.*?)</\1>',
        content,
        re.DOTALL | re.IGNORECASE,
    )
    for idx, match in enumerate(func_pattern):
        fn_name = match.group(2)
        args = _parse_func_tag_args(match.group(3).strip(), fn_name)
        extracted.append(
            {
                "id": f"call_xml_{int(time.time() * 1000)}_{idx}",
                "type": "function",
                "function": {
                    "name": fn_name,
                    "arguments": json.dumps(args) if isinstance(args, dict) else json.dumps({"raw": str(args)}),
                },
            }
        )
    return extracted


def extract_text_based_tool_calls(content: str) -> Optional[List[Dict[str, Any]]]:
    """
    Detecta y rescata tool calls formateados en XML o texto por modelos
    que no emitieron JSON nativo (ej: Claude/Gemini/Qwen <invoke tool="..." name="..."> o <tool_call>).
    Convierte el formato a tool_calls estándar de OpenAI para su ejecución inmediata.
    """
    if not content or all(tag not in content for tag in ("<invoke", "<tool_call", "<function", "<call:")):
        return None
    extracted = _extract_invoke_tool_calls(content) or _extract_func_tag_tool_calls(content)
    return extracted or None


def detect_hallucinated_dispatch(content: str, executed_tools: List[str]) -> bool:
    """
    Detecta si una respuesta generada afirma o confirma que una tarea/directiva fue
    encolada, despachada, delegada o enviada a AGY (IDE, Termux, Kali) sin que se haya
    ejecutado físicamente la herramienta 'dispatch_task_to_agy' en ese turno.
    """
    if "dispatch_task_to_agy" in executed_tools:
        return False

    if not content or not content.strip():
        return False

    pattern = (
        r"(?:despachad[ao]|encolad[ao]|delegad[ao]|transmitid[ao]|notificad[ao]|enviad[ao])\s+.*?\b(?:a\s+)?(?:agy|termux|kali|ide)\b|"
        r"\b(?:qued[oó]\s+(?:despachad[ao]|encolad[ao]|delegad[ao]|enviad[ao])|"
        r"ya\s+le\s+(?:avis[eé]|mand[eé]|notifiqu[eé]|envi[eé]|despach[eé])\s+a\s+(?:agy|termux|kali|ide)|"
        r"se\s+(?:encol[oó]|despach[oó])\s+la\s+tarea|"
        r"le\s+despach[eé]\s+el\s+mensaje\s+a\s+(?:agy|termux|kali|ide))\b"
    )
    return bool(re.search(pattern, content, re.IGNORECASE))


async def _fetch_oci_auto_rag(user_message: str, user_name: str, is_dm_channel: bool, perm_level: int) -> str:
    """Consulta la memoria profunda de OCI RAG respetando aislamiento de privacidad."""
    if not getattr(config, "ENABLE_OCI_AUTO_RAG", True) or (not is_dm_channel and perm_level > 1):
        return ""
    try:
        from oci_rag_client import oci_rag_client

        search_user = None if is_dm_channel else f"discord:{user_name}"
        oci_res = await oci_rag_client.search_memory(user_message=user_message, username=search_user, limit=2)
        if not oci_res:
            return ""
        formatted_oci = []
        for r in oci_res:
            txt = r.get("content", r.get("text", r.get("memory", str(r)))) if isinstance(r, dict) else str(r)
            if is_dm_channel or all(
                s not in txt.lower()
                for s in [
                    "teléfono",
                    "password",
                    "clave",
                    "token",
                    "privado",
                    "seguridad",
                    "ex novia",
                ]
            ):
                formatted_oci.append(f"• {txt}")
        return "\n".join(formatted_oci) if formatted_oci else ""
    except Exception as e:
        logger.debug("Auto-RAG OCI silencioso: %s", e)
        return ""


def _extract_history_context_snippets(saved_history: list) -> list[str]:
    """Extrae URLs y fragmentos limpios de los turnos previos para resolver anáforas."""
    prev_contexts = []
    for prev_msg in reversed(saved_history):
        if prev_msg.get("role") not in ("user", "assistant"):
            continue
        p_text = prev_msg.get("content", "")
        if isinstance(p_text, list):
            p_text = " ".join([c.get("text", "") for c in p_text if isinstance(c, dict)])
        if urls := re.findall(r"https?://\S+", p_text):
            prev_contexts.extend(urls[:2])
        if cleaned_p := re.sub(r"<[^>]+>", "", p_text).strip():
            prev_contexts.append(cleaned_p[:180])
        if len(prev_contexts) >= 2:
            break
    return prev_contexts


def _build_tools_query(user_message: str, saved_history: list) -> str:
    """Enriquece contextualmente la query para Dynamic Tool Retrieval en anáforas y preguntas de seguimiento cortas."""
    anaphora_triggers = (
        "esto",
        "eso",
        "aquello",
        "el repo",
        "el link",
        "la web",
        "la página",
        "la pagina",
        "el archivo",
        "el commit",
        "subió",
        "subio",
        "subieron",
        "creó",
        "creo",
        "lanzó",
        "lanzo",
        "cuándo",
        "cuando",
        "por qué",
        "porque",
        "quién",
        "quien",
    )
    msg_lower = user_message.lower()
    is_short_or_anaphoric = len(user_message.strip()) < 50 or any(trig in msg_lower for trig in anaphora_triggers)
    if is_short_or_anaphoric and saved_history and (prev_contexts := _extract_history_context_snippets(saved_history)):
        return f"{user_message} {' '.join(prev_contexts)}"
    return user_message


def _ensure_dispatch_tool_present(active_tools: Optional[list]) -> None:
    if active_tools is not None:
        has_disp_def = any(t.get("function", {}).get("name") == "dispatch_task_to_agy" for t in active_tools)
        if not has_disp_def:
            for t_def in TOOLS_DEFINITIONS:
                if t_def.get("function", {}).get("name") == "dispatch_task_to_agy":
                    active_tools.append(t_def)
                    break


def _check_dispatch_guardrail(
    raw_content: str,
    user_message: str,
    executed_tools_in_turn: list,
    active_tools: Optional[list],
    active_history: list,
    dispatch_correction_attempts: int,
    iteration: int,
    max_tool_iterations: int,
) -> tuple:
    """Valida los guardrails anti-alucinación de despacho a AGY. Retorna (should_continue, updated_raw_content, updated_attempts)."""
    if detect_hallucinated_dispatch(raw_content, executed_tools_in_turn):
        if dispatch_correction_attempts >= 2 or iteration >= max_tool_iterations:
            logger.error(
                "🚨 [Anti-Hallucination Guardrail] Agotados reintentos de corrección. Sanitizando respuesta para alertar a Nero."
            )
            raw_content += "\n\n⚠️ *(Aviso de Veracidad: Se detectó una afirmación de despacho a AGY sin que se emitiera físicamente la herramienta `dispatch_task_to_agy` en este turno. La tarea NO fue encolada)*"
        else:
            dispatch_correction_attempts += 1
            logger.warning(
                "🚨 [Anti-Hallucination Guardrail] El LLM afirmó haber despachado/encolado a AGY sin invocar dispatch_task_to_agy. Disparando Turn-Correction."
            )
            _ensure_dispatch_tool_present(active_tools)
            active_history.extend(
                [
                    {"role": "assistant", "content": raw_content},
                    {
                        "role": "user",
                        "content": (
                            "🛑 [GUARDRAIL OBLIGATORIO — CERO ALUCINACIÓN]: Afirmaste que la directiva o tarea fue despachada o encolada a AGY, "
                            "pero NO emitiste la llamada de herramienta `dispatch_task_to_agy`. Está TERMINANTEMENTE PROHIBIDO redactar "
                            "confirmaciones de despacho en lenguaje natural sin haber ejecutado formalmente la herramienta.\n"
                            '➡️ ACCIÓN OBLIGATORIA: Invoca AHORA MISMO la tool `dispatch_task_to_agy(task="...", instructions="...", target_node="...")` '
                            "para formalizar el despacho antes de redactar tu respuesta final."
                        ),
                    },
                ]
            )
            return True, raw_content, dispatch_correction_attempts

    user_ordered_dispatch = bool(USER_ORDERED_DISPATCH_REGEX.search(user_message))
    if (
        user_ordered_dispatch
        and "dispatch_task_to_agy" not in executed_tools_in_turn
        and dispatch_correction_attempts < 2
        and iteration < max_tool_iterations
    ):
        dispatch_correction_attempts += 1
        logger.warning(
            "🚨 [Anti-Hallucination Guardrail] El usuario ordenó encolar a AGY pero el LLM omitió la llamada a dispatch_task_to_agy. Forzando tool call."
        )
        _ensure_dispatch_tool_present(active_tools)
        active_history.extend(
            [
                {"role": "assistant", "content": raw_content},
                {
                    "role": "user",
                    "content": (
                        "🛑 [ORDEN DE DESPACHO AGY]: El usuario solicitó explícitamente encolar o despachar una directiva a AGY. "
                        'Es OBLIGATORIO emitir la llamada de herramienta `dispatch_task_to_agy(task="...", instructions="...", target_node="...")` '
                        "para encolarla formalmente en el API Gateway antes de dar tu respuesta final."
                    ),
                },
            ]
        )
        return True, raw_content, dispatch_correction_attempts

    return False, raw_content, dispatch_correction_attempts


thread_subscriptions = ThreadSubscriptionRegistry()


@dataclass
class ToolIterationContext:
    channel: Any
    user_name: str
    user_id: int
    user_message: str
    perm_level: int
    status_msg: Optional[discord.Message]
    iteration: int
    max_tool_iterations: int
    active_history: list
    executed_tools_in_turn: list
    recent_tool_signatures: list
    total_searches_in_turn: int
    research_thread: Optional[Any] = None
    dispatched_checkpoints: list = field(default_factory=list)


async def _get_or_create_research_thread(channel, status_msg: Optional[discord.Message], topic: str) -> Optional[Any]:
    """Crea o reutiliza un hilo público dedicado para investigaciones en servidores, evitando flood en el canal principal."""
    if not channel or not hasattr(channel, "create_thread"):
        return None
    if isinstance(channel, discord.DMChannel) or getattr(channel, "type", None) == discord.ChannelType.private:
        return None

    if status_msg and hasattr(status_msg, "create_thread"):
        try:
            clean_title = re.sub(r"[^\w\s-]", "", topic).strip()[:50] or "Investigación"
            thread = await status_msg.create_thread(name=f"🔬 Inv: {clean_title}", auto_archive_duration=60)
            thread_subscriptions.subscribe(thread.id, f"thread_{thread.id}")
            logger.info("🧵 [Thread Spawn] Creado hilo de investigación: '%s' (ID %s)", thread.name, thread.id)
            return thread
        except Exception as th_err:
            logger.debug("No se pudo crear hilo en canal de servidor: %s", th_err)
    return None


async def _dispatch_research_checkpoint(
    ctx: ToolIterationContext,
    report_text: str,
    title: str = "🔬 Avance de Investigación",
) -> None:
    """
    Despacha un checkpoint de investigación:
    - En DM: Envía secuencialmente al chat de DM con pausas naturales.
    - En Servidor Público: Envía dentro del hilo dedicado para mantener limpio el canal público.
    """
    target = ctx.research_thread or ctx.channel
    if not target or not hasattr(target, "send"):
        return

    try:
        chk_body = f"### {title}\n\n{report_text.strip()}"
        is_dm = isinstance(ctx.channel, discord.DMChannel) or ctx.perm_level == 0
        await send_chunked_message(target, chk_body, is_creator_private_dm=is_dm)
        logger.info(
            "📤 [Checkpoint Despachado] Entregado a %s (%s chars)",
            getattr(target, "name", "DM"),
            len(report_text),
        )
    except Exception as e:
        logger.warning("No se pudo despachar checkpoint a Discord: %s", e)


def _format_tool_output_for_history(tool_name: str, content: str, max_chars: int = 3500) -> str:
    """Formatea la salida de herramientas preservando estructura semántica sin truncamiento ciego."""
    if not content:
        return ""
    if len(content) <= max_chars:
        return content

    if tool_name in {
        "deep_research",
        "web_search",
        "web_inspect_link",
        "sirius_hunt",
    }:
        lines = content.split("\n")
        preserved = []
        curr_len = 0
        for line in lines:
            if curr_len + len(line) + 1 > max_chars - 120:
                break
            preserved.append(line)
            curr_len += len(line) + 1
        summary = "\n".join(preserved)
        return f"{summary}\n\n... [Detalles extensos condensados para optimizar contexto]"

    return content[:max_chars] + "\n... [Resultado condensado]"


def _check_tool_loop_or_exhaustion(
    ctx: ToolIterationContext, tool_names: list, current_tools: Optional[list]
) -> Optional[list]:
    is_stuck_loop = (
        len(ctx.recent_tool_signatures) >= 3
        and ctx.recent_tool_signatures[-1] == ctx.recent_tool_signatures[-2] == ctx.recent_tool_signatures[-3]
    )
    is_search_exhausted = ctx.total_searches_in_turn >= 4
    if not (is_stuck_loop or is_search_exhausted):
        return current_tools

    reason = (
        "Misma herramienta repetida 3 veces"
        if is_stuck_loop
        else f"Límite de búsquedas alcanzado ({ctx.total_searches_in_turn})"
    )
    logger.warning(f"⚠️ [Loop/Search detectado] {reason}: {tool_names}. Forzando síntesis de respuesta.")
    telemetry.annotate(forced_synthesis="stuck_loop" if is_stuck_loop else "search_limit")
    ctx.active_history.append(
        {
            "role": "user",
            "content": "Sintetiza y entrega una respuesta final completa para el usuario con toda la información recopilada hasta ahora.",
        }
    )
    return None


async def _format_and_dispatch_deep_research(
    tr_name: str, raw_output: str, ctx: ToolIterationContext, is_dm: bool
) -> str:
    if not is_dm:
        if not ctx.research_thread and ctx.status_msg:
            ctx.research_thread = await _get_or_create_research_thread(ctx.channel, ctx.status_msg, ctx.user_message)
        if ctx.research_thread:
            await _dispatch_research_checkpoint(ctx, raw_output, title="🔬 Informe de Investigación y Fuentes")
            ctx.dispatched_checkpoints.append(raw_output[:200])

    condensed_raw = _format_tool_output_for_history(tr_name, raw_output, max_chars=9000)
    if ctx.research_thread:
        target_label = f"en el hilo '{getattr(ctx.research_thread, 'name', '')}'"
        return (
            f"📌 [DESGLOSE DE FUENTES PUBLICADO EN HILO DE DISCORD — {target_label.upper()}]\n"
            f"{condensed_raw}\n\n"
            f"⚠️ DIRECTIVA: El respaldo técnico ya está en el hilo. Entrega en el canal principal la respuesta ejecutiva estructurada usando estos datos y citas."
        )
    return (
        f"📌 [RESULTADO COMPLETO DE INVESTIGACIÓN — INTEGRA ESTOS DATOS Y FUENTES EN TU RESPUESTA FINAL]\n"
        f"{condensed_raw}\n\n"
        f"⚠️ DIRECTIVA: Este informe aún NO ha sido enviado al usuario en DM. Redacta un único informe final completo, bien estructurado, integrando todos los hallazgos, cifras y la sección de fuentes con enlaces en formato [Título](<url>) para evitar previsualizaciones masivas."
    )


async def _handle_single_tool_result(tr: dict, ctx: ToolIterationContext, is_dm: bool) -> None:
    raw_output = tr["content"]
    tr_name = tr["name"]
    if tr_name in ("deep_research", "sirius_hunt") and len(raw_output) > 800:
        tool_output = await _format_and_dispatch_deep_research(tr_name, raw_output, ctx, is_dm)
    else:
        tool_output = _format_tool_output_for_history(tr_name, raw_output, max_chars=3500)

    ctx.active_history.append(
        {"role": "tool", "tool_call_id": tr["tool_call_id"], "name": tr["name"], "content": tool_output}
    )
    if tr["name"] == "report_location_probe":
        track_background_task(
            notify_admins_security_alert(
                "Intento de indagación de datos",
                ctx.user_name,
                ctx.user_id,
                f"Canal {getattr(ctx.channel, 'name', 'DM')}",
                ctx.user_message,
            )
        )


async def _execute_tool_iteration(tool_calls: list, current_tools: Optional[list], ctx: ToolIterationContext) -> tuple:
    tool_names = [tc.get("function", {}).get("name", "tool") for tc in tool_calls]
    ctx.executed_tools_in_turn.extend(tool_names)
    telemetry.annotate(tools_count=len(ctx.executed_tools_in_turn))

    search_calls = [n for n in tool_names if n in ("web_search", "web_inspect_link", "deep_research", "web_screenshot")]
    ctx.total_searches_in_turn += len(search_calls)

    tool_sig = tuple((tc.get("function", {}).get("name"), tc.get("function", {}).get("arguments")) for tc in tool_calls)
    ctx.recent_tool_signatures.append(tool_sig)

    active_tools_ret = _check_tool_loop_or_exhaustion(ctx, tool_names, current_tools)

    if ctx.status_msg and config.STREAM_DISCORD_RESPONSES:
        with contextlib.suppress(Exception):
            step_hud = (
                f"⚙️ **Paso [{ctx.iteration}/{ctx.max_tool_iterations}]** • Ejecutando: `{', '.join(tool_names)}`..."
            )
            await ctx.status_msg.edit(content=step_hud)

    logger.info(
        f"🔧 [Iteración {ctx.iteration}/{ctx.max_tool_iterations}] Herramientas: {tool_names} | User: {ctx.user_name}"
    )
    tool_results = await execute_parallel_tools(tool_calls, ctx.perm_level, ctx.user_id, channel_id=ctx.channel.id)

    is_dm = isinstance(ctx.channel, discord.DMChannel) or ctx.perm_level == 0
    for tr in tool_results:
        await _handle_single_tool_result(tr, ctx, is_dm)

    return ctx.total_searches_in_turn, active_tools_ret


async def _synthesize_empty_response(
    active_history: list,
    effective_provider: str,
    status_msg: Optional[discord.Message],
    *,
    requested_model: Optional[str] = None,
    model_provider: Optional[str] = None,
    timeout_override: Optional[float] = None,
) -> str:
    logger.info("🔄 [Síntesis Automática] Contenido vacío tras herramientas. Solicitando redacción final...")
    if status_msg and config.STREAM_DISCORD_RESPONSES:
        with contextlib.suppress(Exception):
            await status_msg.edit(content="📝 **Paso Final** • Sintetizando respuesta...")
    synth_history = [
        *list(active_history),
        {
            "role": "user",
            "content": "Por favor redacta y entrega una respuesta clara y completa para el usuario con toda la información recopilada o indicando el estado de la búsqueda.",
        },
    ]
    try:
        synth_data = await engine.chat_completion(
            synth_history,
            tools=None,
            forced_provider=effective_provider,
            requested_model=requested_model,
            model_provider=model_provider,
            timeout_override=timeout_override,
        )
        return synth_data["choices"][0]["message"].get("content") or ""
    except Exception as synth_err:
        logger.warning(f"Fallo en síntesis automática: {synth_err}")
        return ""


async def _finalize_agent_turn(
    raw_content: str,
    perm_level: int,
    user_message: str,
    saved_history: list,
    perm_user_entry: dict,
    channel,
    user_id: int,
    user_name: str,
    *,
    voice_mode: bool = False,
) -> str:
    clean_response = clean_agent_response_text(raw_content, perm_level, user_message, voice_mode=voice_mode)
    turn_asst_entry = {"role": "assistant", "content": clean_response}
    async with _get_channel_history_lock(channel.id):
        live_history = channel_histories.get(channel.id)
        base_history = list(live_history) if live_history else list(saved_history)
        new_history = [*base_history, perm_user_entry, turn_asst_entry]
        channel_histories[channel.id] = compact_channel_history(new_history)
    save_channel_turn(channel.id, user_id, user_name, user_message, clean_response)
    try:
        from initiative.entity_auto_registry import record_user_interaction

        record_user_interaction(user_id, user_name, user_message)
    except Exception as auto_reg_err:
        logger.debug("Aviso en record_user_interaction: %s", auto_reg_err)
    if len(user_message) > 15 and perm_level == 0:
        track_background_task(
            asyncio.to_thread(
                tool_obsidian_log_daily_chat,
                f"Charla con {user_name}: '{user_message[:80]}...'",
                f"Respuesta: '{clean_response[:80]}...'",
            )
        )
    return clean_response


async def _prepare_agent_history_and_tools(
    channel,
    user_message: str,
    user_name: str,
    user_id: int,
    perm_level: int,
    effective_provider: str,
    route_info: dict,
    image_urls: Optional[List[str]],
    recent_channel_context: str,
    oci_rag_context: str,
    *,
    voice_mode: bool = False,
    is_casual_voice: bool = False,
    voice_preset: str = "normal",
) -> tuple[list, dict, list, Optional[list], int]:
    """Construye el historial activo con visión multimodal y recupera las herramientas dinámicas."""
    is_fast_tier = (effective_provider == "groq") or (route_info.get("tier") == "fast")
    active_info = getattr(engine, "active_provider_info", {}) or {}
    fallback_model = active_info.get("model") if active_info.get("provider") == effective_provider else None

    async with _get_channel_history_lock(channel.id):
        saved_history = list(
            get_channel_history(
                channel.id,
                perm_level,
                user_name,
                user_id,
                channel,
                is_fast_tier=is_fast_tier,
                recent_channel_context=recent_channel_context,
                oci_rag_context=oci_rag_context,
                current_provider=effective_provider,
                current_model=route_info.get("model") or fallback_model,
                current_user_message=user_message,
                voice_mode=voice_mode,
                compact_voice=is_casual_voice,
                voice_preset=voice_preset,
            )
        )

    user_text = _render_user_turn_for(user_id, user_name, user_message, level=perm_level)

    if image_urls:
        turn_content = [{"type": "text", "text": user_text}]
        turn_content.extend({"type": "image_url", "image_url": {"url": u}} for u in image_urls)
        turn_user_entry = {"role": "user", "content": turn_content}
        perm_user_entry = {"role": "user", "content": f"{user_text} [Adjuntó {len(image_urls)} imagen(es)]"}
    else:
        turn_user_entry = {"role": "user", "content": user_text}
        perm_user_entry = turn_user_entry

    active_history = [*list(saved_history), turn_user_entry]
    if (is_fast_tier or is_casual_voice) and len(active_history) > 6:
        active_history = [active_history[0], active_history[1], *active_history[2:][-4:]]

    if is_casual_voice:
        active_tools = None
    else:
        if is_fast_tier:
            tools_top_k = 3
        elif perm_level != 0:
            tools_top_k = 5
        else:
            tools_top_k = 8
        tools_query = _build_tools_query(user_message, saved_history)
        active_tools = retrieve_relevant_tools(
            tools_query, perm_level=perm_level, top_k=tools_top_k, voice_mode=voice_mode
        )
        if active_tools:
            logger.info(
                "🎯 [Dynamic Tools] %d herramientas seleccionadas: %s",
                len(active_tools),
                [t.get("function", {}).get("name") for t in active_tools],
            )

    max_tool_iterations = 25 if perm_level == 0 else 8
    return active_history, perm_user_entry, saved_history, active_tools, max_tool_iterations


def _rescue_xml_tool_calls(message: dict, current_tools: Optional[list]) -> Optional[list]:
    """Detecta y rescata llamadas a herramientas emitidas en XML plano por el modelo."""
    if not current_tools or not message.get("content"):
        return None
    if xml_tool_calls := extract_text_based_tool_calls(message["content"]):
        logger.info(
            "🔄 [XML Tool Calls Detectados] Rescatadas %d llamadas de herramientas desde texto plano.",
            len(xml_tool_calls),
        )
        clean_txt = re.sub(r"<invoke[\s\S]*?</invoke>", "", message["content"], flags=re.IGNORECASE).strip()
        clean_txt = re.sub(r"<invoke[^>]*$", "", clean_txt, flags=re.IGNORECASE).strip()
        clean_txt = re.sub(r"<(?:function|tool_call)[\s\S]*?</(?:function|tool_call)>", "", clean_txt).strip()
        message["content"] = clean_txt or None
        message["tool_calls"] = xml_tool_calls
        return xml_tool_calls
    return None


def _resolve_effective_provider_and_tier(
    user_message: str,
    perm_level: int,
    forced_provider: Optional[str],
    image_urls: Optional[List[str]],
    *,
    voice_mode: bool = False,
) -> tuple[dict, str]:
    """Determina la ruta, proveedor efectivo y consideraciones multimodales."""
    with telemetry.span("route", "semantic_router") as route_span:
        route_info = router.route(
            user_message,
            perm_level=perm_level,
            forced_provider=forced_provider,
            voice_mode=voice_mode,
            has_images=bool(image_urls),
        )
        effective_provider = forced_provider or route_info.get("provider")
        if image_urls and not forced_provider:
            if getattr(config, "OMNIROUTE_API_KEY", ""):
                effective_provider = "omniroute"
                logger.info(
                    "🖼️ [Visión Multimodal] Imagen(es) presente(s) -> Enrutando a 'omniroute' (Gemini Vision 9-cuentas)."
                )
            elif getattr(config, "CLAUDE_API_KEY", ""):
                effective_provider = "claude"
                logger.info(
                    "🖼️ [Visión Multimodal] Imagen(es) presente(s) -> Enrutando a 'claude' (Claude Sonnet 5.5 Vision)."
                )
            elif getattr(config, "GEMINI_API_KEY", ""):
                effective_provider = "gemini"
                logger.info("🖼️ [Visión Multimodal] Imagen(es) presente(s) -> Enrutando a 'gemini' (Gemini Vision).")
            elif getattr(config, "OPENAI_API_KEY", ""):
                effective_provider = "openai"
                logger.info("🖼️ [Visión Multimodal] Imagen(es) presente(s) -> Enrutando a 'openai' (OpenAI Vision).")
            else:
                effective_provider = "omniroute"
        route_span.set(tier=route_info.get("tier"), provider=effective_provider, model=route_info.get("model"))
    logger.info(
        "🧭 [Router Semántico] Tier: %s | Proveedor: %s | FastTier: %s | Razón: %s",
        route_info.get("tier"),
        effective_provider,
        (effective_provider == "groq") or (route_info.get("tier") == "fast"),
        route_info.get("reason"),
    )
    return route_info, effective_provider


async def _execute_turn_iteration_step(
    message: dict,
    current_tools: Optional[list],
    active_tools: Optional[list],
    iter_ctx: ToolIterationContext,
    executed_tools_in_turn: list,
    dispatch_correction_attempts: int,
    effective_provider: str,
    status_msg: Optional[discord.Message],
    *,
    requested_model: Optional[str] = None,
    model_provider: Optional[str] = None,
    timeout_override: Optional[float] = None,
) -> tuple[bool, Optional[str], Optional[list], int]:
    """
    Ejecuta el paso de herramientas o guardrails de dispatch.
    Retorna (should_continue, final_raw_content, new_active_tools, new_dispatch_attempts).
    """
    tool_calls = (message.get("tool_calls") if current_tools else None) or _rescue_xml_tool_calls(
        message, current_tools
    )

    if tool_calls:
        iter_ctx.active_history.append(message)
        tot_searches, next_active_tools = await _execute_tool_iteration(tool_calls, active_tools, iter_ctx)
        iter_ctx.total_searches_in_turn = tot_searches
        return True, None, next_active_tools, dispatch_correction_attempts

    raw_content = message.get("content") or ""
    should_continue, raw_content, new_attempts = _check_dispatch_guardrail(
        raw_content,
        iter_ctx.user_message,
        executed_tools_in_turn,
        active_tools,
        iter_ctx.active_history,
        dispatch_correction_attempts,
        iter_ctx.iteration,
        iter_ctx.max_tool_iterations,
    )
    if should_continue:
        return True, None, active_tools, new_attempts

    if not raw_content.strip():
        raw_content = await _synthesize_empty_response(
            iter_ctx.active_history,
            effective_provider,
            status_msg,
            requested_model=requested_model,
            model_provider=model_provider,
            timeout_override=timeout_override,
        )

    return False, raw_content, active_tools, new_attempts


async def _execute_loop_fallback(
    active_history: list,
    effective_provider: str,
    perm_level: int,
    user_message: str,
    saved_history: list,
    perm_user_entry: dict,
    channel,
    user_id: int,
    user_name: str,
    *,
    voice_mode: bool = False,
    requested_model: Optional[str] = None,
    model_provider: Optional[str] = None,
    timeout_override: Optional[float] = None,
) -> str:
    """Ejecuta una llamada de completado de fallback cuando se alcanzan las iteraciones máximas."""
    try:
        final_data = await engine.chat_completion(
            active_history,
            tools=None,
            forced_provider=effective_provider,
            requested_model=requested_model,
            model_provider=model_provider,
            timeout_override=timeout_override,
        )
        if raw_final_msg := final_data["choices"][0]["message"].get("content") or "":
            return await _finalize_agent_turn(
                raw_final_msg,
                perm_level,
                user_message,
                saved_history,
                perm_user_entry,
                channel,
                user_id,
                user_name,
                voice_mode=voice_mode,
            )
    except Exception as e:
        logger.exception("Error en completion final de fallback: %s", e)

    msg_lower = user_message.lower()
    denied_keywords = (
        "oci",
        "protocolo",
        "bash",
        "servidor",
        "infraestructura",
        "terminal",
        "permiso",
        "root",
        "deadman",
    )
    if perm_level != 0 and any(k in msg_lower for k in denied_keywords):
        return "❌ Acceso denegado: No tienes autorización de Nivel 0 para consultar, modificar ni interactuar con la infraestructura ni protocolos de OCI."
    return "He procesado las acciones solicitadas."


async def run_agent_loop(
    channel,
    user_message: str,
    user_name: str,
    user_id: int,
    status_msg: Optional[discord.Message] = None,
    is_creator_private_dm: bool = False,
    image_urls: Optional[List[str]] = None,
    forced_provider: Optional[str] = None,
    recent_channel_context: str = "",
    on_sentence: Optional[Callable[[str], Awaitable[None]]] = None,
    *,
    voice_mode: bool = False,
    stream_timeout: float = 90.0,
    permission_level: Optional[int] = None,
    voice_preset: str = "normal",
) -> str:
    """
    Loop autónomo con ejecución concurrente de herramientas, visión multimodal, memoria SQLite y gobernanza.
    Abre el span raíz `turn` (telemetry): router, LLM y herramientas del turno cuelgan de él.
    """
    async with telemetry.span(
        "turn",
        "agent_loop",
        caller="voice" if voice_mode else "discord",
        user_hash=telemetry.hash_id(user_id),
        images=len(image_urls) if image_urls else None,
    ) as turn:
        response = await _run_agent_loop_body(
            channel,
            user_message,
            user_name,
            user_id,
            status_msg=status_msg,
            is_creator_private_dm=is_creator_private_dm,
            image_urls=image_urls,
            forced_provider=forced_provider,
            recent_channel_context=recent_channel_context,
            on_sentence=on_sentence,
            voice_mode=voice_mode,
            stream_timeout=stream_timeout,
            permission_level=permission_level,
            voice_preset=voice_preset,
        )
        turn.set(reply_chars=len(response or ""))
        return response


def _accumulate_streaming_tool_call(
    accumulated_tool_calls: Dict[int, Dict[str, Any]], tool_calls: List[Dict[str, Any]]
) -> None:
    for tc in tool_calls:
        idx = tc.get("index", 0)
        if idx not in accumulated_tool_calls:
            accumulated_tool_calls[idx] = tc
        else:
            fn = tc.get("function", {})
            accumulated_tool_calls[idx]["function"]["arguments"] += fn.get("arguments", "")


_STREAM_HIDDEN_TAGS = frozenset({"think", "thought", "scratchpad"})
_STREAM_TOOL_TAGS = frozenset({"invoke", "function", "tool_call"})
_STREAM_ALL_SUPPRESSED_TAGS = _STREAM_HIDDEN_TAGS | _STREAM_TOOL_TAGS


class _StreamingTtsSanitizer:
    """Filtra incrementalmente XML de razonamiento/tool-calls y spoilers antes de emitir texto hacia TTS."""

    _SPOILER_OPEN_RE = re.compile(r"^\|\|\s*💭")
    _SPOILER_PREFIX_RE = re.compile(r"^(?:\||\|\|\s*)$")

    def __init__(self) -> None:
        self._buf: str = ""
        self._inside_tag: Optional[str] = None
        self._tag_depth: int = 0
        self._inside_spoiler: bool = False
        self.has_xml_tool_call: bool = False

    def _consume_inside_tag(self) -> bool:
        tag = self._inside_tag or ""
        esc_tag = re.escape(tag)
        close_m = re.search(rf"</\s*{esc_tag}\s*>", self._buf, re.IGNORECASE)
        open_m = re.search(rf"<\s*{esc_tag}(?:\s[^>]*?)?>", self._buf, re.IGNORECASE)
        if open_m and (close_m is None or open_m.start() < close_m.start()):
            if not open_m.group(0).rstrip().endswith("/>"):
                self._tag_depth += 1
            self._buf = self._buf[open_m.end() :]
            return True
        if close_m:
            self._buf = self._buf[close_m.end() :]
            self._tag_depth -= 1
            if self._tag_depth <= 0:
                self._inside_tag = None
                self._tag_depth = 0
            return True
        keep = len(tag) + 4
        self._buf = self._buf[-keep:] if len(self._buf) > keep else self._buf
        return False

    def _consume_inside_spoiler(self) -> bool:
        end_idx = self._buf.find("||")
        if end_idx != -1:
            self._buf = self._buf[end_idx + 2 :]
            self._inside_spoiler = False
            return True
        self._buf = self._buf[-1:] if self._buf.endswith("|") else ""
        return False

    def _consume_pipe_token(self, out_parts: List[str]) -> bool:
        open_m = self._SPOILER_OPEN_RE.match(self._buf)
        if open_m:
            self._buf = self._buf[open_m.end() :]
            self._inside_spoiler = True
            return True
        if self._SPOILER_PREFIX_RE.match(self._buf):
            return False
        out_parts.append(self._buf[0])
        self._buf = self._buf[1:]
        return True

    def _consume_xml_token(self, out_parts: List[str]) -> bool:
        gt_idx = self._buf.find(">")
        if gt_idx == -1:
            if len(self._buf) > 48 or (len(self._buf) > 1 and self._buf[1].isspace()):
                out_parts.append(self._buf[0])
                self._buf = self._buf[1:]
                return True
            return False

        raw_tag = self._buf[: gt_idx + 1]
        self._buf = self._buf[gt_idx + 1 :]
        tag_m = re.match(r"^</?\s*([a-zA-Z0-9_]+)", raw_tag)
        if not tag_m:
            out_parts.append(raw_tag)
            return True
        tag_name = tag_m.group(1).lower()
        is_closing = raw_tag.lstrip().startswith("</")
        if tag_name in _STREAM_ALL_SUPPRESSED_TAGS:
            if tag_name in _STREAM_TOOL_TAGS:
                self.has_xml_tool_call = True
            if not is_closing and not raw_tag.rstrip().endswith("/>"):
                self._inside_tag = tag_name
                self._tag_depth = 1
        else:
            out_parts.append(raw_tag)
        return True

    def feed(self, delta: str) -> str:
        if not delta:
            return ""
        self._buf += delta
        out_parts: List[str] = []

        while self._buf:
            if self._inside_tag is not None:
                if not self._consume_inside_tag():
                    break
                continue
            if self._inside_spoiler:
                if not self._consume_inside_spoiler():
                    break
                continue

            lt_idx = self._buf.find("<")
            bar_idx = self._buf.find("|")
            if lt_idx == -1 and bar_idx == -1:
                out_parts.append(self._buf)
                self._buf = ""
                break

            is_pipe = lt_idx == -1 or (bar_idx != -1 and bar_idx < lt_idx)
            delim_idx = bar_idx if is_pipe else lt_idx
            if delim_idx > 0:
                out_parts.append(self._buf[:delim_idx])
                self._buf = self._buf[delim_idx:]

            progressed = self._consume_pipe_token(out_parts) if is_pipe else self._consume_xml_token(out_parts)
            if not progressed:
                break

        return "".join(out_parts)

    def flush_eof(self) -> str:
        if self._inside_tag is not None or self._inside_spoiler:
            self._buf = ""
            return ""
        rem = self._buf
        self._buf = ""
        return rem


async def _try_emit_streamed_sentence(
    sentence_buf: str, on_sentence: Callable[[str], Awaitable[None]], *, min_chars: int = 20
) -> Tuple[str, bool]:
    m = re.search(r"([.!?:\n]+(?:\s+|$))", sentence_buf)
    if m and len(sentence_buf) >= min_chars:
        cut = m.end()
        if sent := sentence_buf[:cut].strip():
            new_buf = sentence_buf[cut:]
            try:
                await on_sentence(sent)
                return new_buf, True
            except Exception as sent_err:
                logger.debug(f"Error en callback de oración de voz: {sent_err}")
                return new_buf, False
    return sentence_buf, False


async def _process_stream_chunk(
    chunk: dict,
    full_content_parts: list[str],
    sentence_buf: str,
    accumulated_tool_calls: dict,
    on_sentence: Callable[[str], Awaitable[None]],
    sanitizer: Optional[_StreamingTtsSanitizer] = None,
    has_emitted_sentence: bool = False,
) -> tuple[str, bool]:
    c_type = chunk.get("type")
    if c_type == "content":
        if delta := chunk.get("delta", ""):
            full_content_parts.append(delta)
            clean_delta = sanitizer.feed(delta) if sanitizer is not None else delta
            if not clean_delta:
                return sentence_buf, False
            min_chars = 45 if has_emitted_sentence else 20
            return await _try_emit_streamed_sentence(sentence_buf + clean_delta, on_sentence, min_chars=min_chars)
    elif c_type == "tool_calls":
        _accumulate_streaming_tool_call(accumulated_tool_calls, chunk.get("tool_calls", []))
    return sentence_buf, False


async def _consume_streaming_sentence_completion(
    active_history: List[Dict[str, Any]],
    current_tools: Optional[List[Dict[str, Any]]],
    effective_provider: Optional[str],
    on_sentence: Callable[[str], Awaitable[None]],
    *,
    requested_model: Optional[str] = None,
    model_provider: Optional[str] = None,
    stream_timeout: float = 90.0,
) -> Dict[str, Any]:
    full_content_parts: List[str] = []
    sentence_buf = ""
    accumulated_tool_calls: Dict[int, Dict[str, Any]] = {}
    has_emitted_sentence = False
    sanitizer = _StreamingTtsSanitizer()

    async for chunk in engine.stream_chat_completion(
        active_history,
        current_tools,
        forced_provider=effective_provider,
        requested_model=requested_model,
        model_provider=model_provider,
        stream_timeout=stream_timeout,
    ):
        sentence_buf, emitted = await _process_stream_chunk(
            chunk,
            full_content_parts,
            sentence_buf,
            accumulated_tool_calls,
            on_sentence,
            sanitizer=sanitizer,
            has_emitted_sentence=has_emitted_sentence,
        )
        if emitted:
            has_emitted_sentence = True

    sentence_buf += sanitizer.flush_eof()
    if sentence_buf.strip() and not sanitizer.has_xml_tool_call and not accumulated_tool_calls:
        try:
            await on_sentence(sentence_buf.strip())
        except Exception as sent_err:
            logger.debug(f"Error en callback de oración final de voz: {sent_err}")

    tool_calls_list = list(accumulated_tool_calls.values()) if accumulated_tool_calls else None
    message: Dict[str, Any] = {
        "role": "assistant",
        "content": "".join(full_content_parts) if full_content_parts else None,
    }
    if tool_calls_list:
        message["tool_calls"] = tool_calls_list
    return message


async def _fetch_turn_message(
    on_sentence: Optional[Callable[[str], Awaitable[None]]],
    active_history: list,
    current_tools: Optional[list],
    effective_provider: Optional[str],
    *,
    requested_model: Optional[str] = None,
    model_provider: Optional[str] = None,
    stream_timeout: float = 90.0,
) -> dict:
    if on_sentence:
        return await _consume_streaming_sentence_completion(
            active_history,
            current_tools,
            effective_provider,
            on_sentence,
            requested_model=requested_model,
            model_provider=model_provider,
            stream_timeout=stream_timeout,
        )
    data = await engine.chat_completion(
        active_history,
        current_tools,
        forced_provider=effective_provider,
        requested_model=requested_model,
        model_provider=model_provider,
        timeout_override=stream_timeout if stream_timeout != 90.0 else None,
    )
    return data["choices"][0]["message"]


def _append_thread_mention_if_present(text: str, thread) -> str:
    if thread and hasattr(thread, "mention"):
        return f"{text}\n\n🧵 *El desglose completo con fuentes y citas está en el hilo:* {thread.mention}"
    return text


async def _run_agent_loop_body(
    channel,
    user_message: str,
    user_name: str,
    user_id: int,
    status_msg: Optional[discord.Message] = None,
    is_creator_private_dm: bool = False,
    image_urls: Optional[List[str]] = None,
    forced_provider: Optional[str] = None,
    recent_channel_context: str = "",
    on_sentence: Optional[Callable[[str], Awaitable[None]]] = None,
    *,
    voice_mode: bool = False,
    stream_timeout: float = 90.0,
    permission_level: Optional[int] = None,
    voice_preset: str = "normal",
) -> str:
    if is_user_blocked(user_id):
        logger.warning("🚫 [run_agent_loop] Inferencia cancelada de inmediato: usuario %s bloqueado/ignorado.", user_id)
        telemetry.annotate(blocked=True)
        return ""

    base_perm = get_user_permission_level(user_id)
    perm_level = max(base_perm, permission_level) if permission_level is not None else base_perm
    telemetry.annotate(perm_level=perm_level)

    if perm_level > 0 and PRIVATE_MESSAGES_PROBE_REGEX.search(user_message):
        return "No, no se puede ver mensajes privados por ningun medio."

    route_info, effective_provider = _resolve_effective_provider_and_tier(
        user_message, perm_level, forced_provider, image_urls, voice_mode=voice_mode
    )
    route_prov = route_info.get("provider")
    requested_model = route_info.get("model") if effective_provider == route_prov else None
    model_provider = route_prov if (requested_model and effective_provider == route_prov) else None

    is_dm_channel = is_creator_private_dm or (channel is not None and isinstance(channel, discord.DMChannel))
    if perm_level >= 3 and len(user_message) > 2000:
        user_message = f"{user_message[:2000]}... [Texto truncado por límite de seguridad]"

    active_manual_prov = (
        forced_provider or getattr(engine, "primary_provider", None) or config.PRIMARY_PROVIDER
    ).lower()
    needs_heavy_voice_turn = (
        bool(image_urls)
        or bool(router.deep_regex.search(user_message))
        or bool(router.voice_action_regex.search(user_message))
    )
    is_casual_voice = voice_mode and not needs_heavy_voice_turn and active_manual_prov in {"auto", "omniroute", "groq"}

    suppress_personal_rag = (
        is_casual_voice or (voice_mode and perm_level > 0) or (is_creator(user_id) and perm_level > 0)
    )
    if suppress_personal_rag:
        oci_rag_context = ""
    else:
        oci_rag_context = await _fetch_oci_auto_rag(user_message, user_name, is_dm_channel, perm_level)

    (
        active_history,
        perm_user_entry,
        saved_history,
        active_tools,
        max_tool_iterations,
    ) = await _prepare_agent_history_and_tools(
        channel=channel,
        user_message=user_message,
        user_name=user_name,
        user_id=user_id,
        perm_level=perm_level,
        effective_provider=effective_provider,
        route_info=route_info,
        image_urls=image_urls,
        recent_channel_context=recent_channel_context,
        oci_rag_context=oci_rag_context,
        voice_mode=voice_mode,
        is_casual_voice=is_casual_voice,
        voice_preset=voice_preset,
    )

    recent_tool_signatures: List[str] = []
    total_searches_in_turn = 0
    executed_tools_in_turn: List[str] = []
    dispatch_correction_attempts = 0
    iteration = 0
    current_research_thread = None
    dispatched_checkpoints: List[str] = []

    while iteration < max_tool_iterations:
        iteration += 1
        telemetry.annotate(iterations=iteration)
        current_tools = active_tools if iteration < max_tool_iterations else None

        message = await _fetch_turn_message(
            on_sentence,
            active_history,
            current_tools,
            effective_provider,
            requested_model=requested_model,
            model_provider=model_provider,
            stream_timeout=stream_timeout,
        )

        iter_ctx = ToolIterationContext(
            channel=channel,
            user_name=user_name,
            user_id=user_id,
            user_message=user_message,
            perm_level=perm_level,
            status_msg=status_msg,
            iteration=iteration,
            max_tool_iterations=max_tool_iterations,
            active_history=active_history,
            executed_tools_in_turn=executed_tools_in_turn,
            recent_tool_signatures=recent_tool_signatures,
            total_searches_in_turn=total_searches_in_turn,
            research_thread=current_research_thread,
            dispatched_checkpoints=dispatched_checkpoints,
        )

        should_cont, raw_content, active_tools, dispatch_correction_attempts = await _execute_turn_iteration_step(
            message,
            current_tools,
            active_tools,
            iter_ctx,
            executed_tools_in_turn,
            dispatch_correction_attempts,
            effective_provider,
            status_msg,
            requested_model=requested_model,
            model_provider=model_provider,
            timeout_override=stream_timeout if stream_timeout != 90.0 else None,
        )
        if iter_ctx.research_thread:
            current_research_thread = iter_ctx.research_thread

        if should_cont:
            total_searches_in_turn = iter_ctx.total_searches_in_turn
            continue

        final_content = await _finalize_agent_turn(
            raw_content or "",
            perm_level,
            user_message,
            saved_history,
            perm_user_entry,
            channel,
            user_id,
            user_name,
            voice_mode=voice_mode,
        )
        return _append_thread_mention_if_present(final_content, current_research_thread)

    telemetry.annotate(max_iterations_reached=True)
    fallback_res = await _execute_loop_fallback(
        active_history,
        effective_provider,
        perm_level,
        user_message,
        saved_history,
        perm_user_entry,
        channel,
        user_id,
        user_name,
        voice_mode=voice_mode,
        requested_model=requested_model,
        model_provider=model_provider,
        timeout_override=stream_timeout if stream_timeout != 90.0 else None,
    )
    return _append_thread_mention_if_present(fallback_res, current_research_thread)


RE_MD_HEADING = re.compile(
    r"^(?:#{1,6}\s+.*|---+|\*\*(?:\d+[.)]|\w+)[^*]*\*\*:?)\s*$",
    re.IGNORECASE,
)
RE_BOX_TABLE_LINE = re.compile(r"^[┌┬┐├┼┤└┴┘│─═╔╦╗╠╬╣╚╩╝║]+.*$")


def _wrap_unboxed_ascii_tables(text: str) -> str:
    """Envuelve tablas de cajas ASCII (┌─┬─┐ / │) que estén fuera de bloques ``` en bloques de código monospace."""
    if all(ch not in text for ch in ("┌", "├", "└", "╔")):
        return text
    lines = text.split("\n")
    out: list[str] = []
    in_fence = False
    in_box = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_box:
                out.append("```")
                in_box = False
            in_fence = not in_fence
            out.append(line)
            continue
        is_box = not in_fence and bool(RE_BOX_TABLE_LINE.match(stripped))
        if is_box and not in_box:
            out.append("```text")
            in_box = True
        elif not is_box and in_box:
            out.append("```")
            in_box = False
        out.append(line)
    if in_box:
        out.append("```")
    return "\n".join(out)


@dataclass
class _MarkdownSplitState:
    in_code_block: bool = False
    code_lang: str = ""
    in_spoiler: bool = False
    in_math_block: bool = False
    in_table: bool = False
    table_headers: list[str] = field(default_factory=list)

    def closing_reserve(self) -> int:
        reserve = 0
        if self.in_code_block:
            reserve += 4  # "\n```"
        if self.in_spoiler:
            reserve += 2  # "||"
        if self.in_math_block:
            reserve += 3  # "\n$$"
        return reserve

    def close_chunk(self, chunk: str) -> str:
        if self.in_spoiler:
            chunk += "||"
        if self.in_code_block:
            chunk += "\n```"
        if self.in_math_block:
            chunk += "\n$$"
        return chunk

    def open_chunk_prefix(self) -> str:
        prefix = ""
        if self.in_code_block:
            prefix += f"```{self.code_lang}\n"
        if self.in_spoiler:
            prefix += "||"
        if self.in_math_block:
            prefix += "$$\n"
        if self.in_table and len(self.table_headers) >= 2:
            prefix += "\n".join(self.table_headers) + "\n"
        return prefix

    def toggle_spoiler_if_needed(self, text: str) -> None:
        if text.count("||") % 2 != 0:
            self.in_spoiler = not self.in_spoiler

    def update_for_line(self, line: str, is_fence: bool, fence_lang: str) -> None:
        stripped = line.strip()
        if is_fence:
            self.in_code_block = not self.in_code_block
            self.code_lang = fence_lang if self.in_code_block else ""
        self.toggle_spoiler_if_needed(line)

        # LaTeX $$ detection fuera de bloques de código
        if "$$" in line and not self.in_code_block and line.count("$$") % 2 != 0:
            self.in_math_block = not self.in_math_block

        # Detección de tablas Markdown
        is_table_row = bool(re.match(r"^\|(.+\|)+\s*$", stripped))
        if is_table_row and not self.in_code_block:
            if not self.in_table:
                self.in_table = True
                self.table_headers = [line]
            elif len(self.table_headers) == 1:
                self.table_headers.append(line)
        elif not is_table_row and self.in_table:
            self.in_table = False
            self.table_headers = []


def _detach_dangling_heading(chunk: str) -> tuple[str, str]:
    """
    Si el chunk termina con uno o más encabezados markdown / separadores (seguidos solo de líneas vacías),
    los extrae del chunk actual para trasladarlos al inicio del siguiente fragmento.
    """
    if not chunk:
        return chunk, ""
    lines = chunk.split("\n")
    idx = len(lines) - 1
    while idx >= 0 and not lines[idx].strip():
        idx -= 1
    detached: list[str] = []
    while idx >= 0 and RE_MD_HEADING.match(lines[idx].strip()):
        detached.insert(0, lines[idx])
        idx -= 1
        while idx >= 0 and not lines[idx].strip():
            idx -= 1
    if detached and idx >= 0 and (cleaned_chunk := "\n".join(lines[: idx + 1]).rstrip()):
        return cleaned_chunk, "\n".join(detached)
    return chunk, ""


def _append_overflow_word(
    word: str, current_chunk: str, state: _MarkdownSplitState, chunks: list, max_chunk_size: int
) -> str:
    """Inserta una palabra que desborda el chunk actual, cerrándolo y abriendo el siguiente."""
    if current_chunk:
        cleaned_chunk, dangling = _detach_dangling_heading(current_chunk)
        chunks.append(state.close_chunk(cleaned_chunk))
        state.toggle_spoiler_if_needed(word)
        pref = state.open_chunk_prefix()
        return f"{pref}{dangling}\n{word}" if dangling else f"{pref}{word}"
    chunks.append(word[:max_chunk_size])
    return word[max_chunk_size:]


def _split_words_oversized_line(
    line: str, current_chunk: str, state: _MarkdownSplitState, chunks: list, max_chunk_size: int
) -> str:
    """Divide una línea excesivamente larga palabra por palabra respetando bloques y spoilers."""
    for word in line.split(" "):
        sub_proposed = f"{current_chunk} {word}" if current_chunk else word
        if len(sub_proposed) + state.closing_reserve() <= max_chunk_size:
            current_chunk = sub_proposed
            state.toggle_spoiler_if_needed(word)
        else:
            current_chunk = _append_overflow_word(word, current_chunk, state, chunks, max_chunk_size)
    return current_chunk


def _check_code_fence_boundary(
    line: str, is_fence: bool, state: _MarkdownSplitState, current_chunk: str, chunks: list, max_chunk_size: int
) -> tuple[str, str]:
    """Si encontramos apertura de código y el chunk apenas tiene espacio, cerramos el chunk actual."""
    if (
        is_fence
        and not state.in_code_block
        and current_chunk
        and len(current_chunk) + len(line) + 1 > max_chunk_size - 60
    ):
        cleaned_chunk, dangling = _detach_dangling_heading(current_chunk)
        chunks.append(state.close_chunk(cleaned_chunk))
        return "", dangling
    return current_chunk, ""


def smart_split_discord_message(text: str, max_chunk_size: int = 1900) -> List[str]:
    """
    Divide un texto largo en fragmentos respetando párrafos (\n\n), líneas (\n),
    palabras, bloques de código Markdown (```), tablas (|), fórmulas LaTeX ($$) y spoilers (||).
    Evita tajantemente cortar palabras o partir el texto a mitad de frase,
    protege encabezados huérfanos empujándolos al siguiente fragmento y re-inyecta cabeceras de tablas.
    """
    if not text:
        return []
    text = _wrap_unboxed_ascii_tables(text)
    if len(text) <= max_chunk_size:
        return [text]

    chunks = []
    current_chunk = ""
    state = _MarkdownSplitState()

    lines = text.split("\n")
    i = 0
    dangling_carryover = ""

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        is_fence = stripped.startswith("```")
        fence_lang = stripped[3:].strip() if is_fence else ""

        current_chunk, fence_dangling = _check_code_fence_boundary(
            line, is_fence, state, current_chunk, chunks, max_chunk_size
        )
        if fence_dangling:
            dangling_carryover = fence_dangling

        proposed = f"{current_chunk}\n{line}" if current_chunk else line
        if dangling_carryover:
            proposed = proposed if current_chunk else f"{state.open_chunk_prefix()}{dangling_carryover}\n{line}"
            dangling_carryover = ""

        if len(proposed) + state.closing_reserve() <= max_chunk_size:
            current_chunk = proposed
            state.update_for_line(line, is_fence, fence_lang)
            i += 1
        elif len(line) > max_chunk_size - 10:
            current_chunk = _split_words_oversized_line(line, current_chunk, state, chunks, max_chunk_size)
            i += 1
        elif current_chunk:
            cleaned_chunk, dangling = _detach_dangling_heading(current_chunk)
            chunks.append(state.close_chunk(cleaned_chunk))
            pref = state.open_chunk_prefix()
            current_chunk = f"{pref}{dangling}" if dangling else pref.rstrip("\n")
        else:
            state.update_for_line(line, is_fence, fence_lang)
            current_chunk = line
            i += 1

    if current_chunk:
        chunks.append(state.close_chunk(current_chunk))

    return chunks


FILE_SCHEME_MD_REGEX = re.compile(r"\[([^\]]+)\]\(file:///?([^\/)\s][^)\s]*)\)")
FILE_SCHEME_BACKTICK_REGEX = re.compile(r"`file:///?([^\/`\s][^`\s]*)`")
FILE_SCHEME_ANGLE_REGEX = re.compile(r"<file:///?([^\/><\s][^><\s]*)>")
FILE_SCHEME_BARE_REGEX = re.compile(r"\bfile:///?([^\/\s\)\],][^\s\)\],]*)")
TENOR_EVIL_NECO_REGEX = re.compile(r"https?://media\d*\.tenor\.com/m/[\w-]+/evil-neco\.gif", re.IGNORECASE)
DIRECT_EMBED_MEDIA_REGEX = re.compile(
    r"(https?://\S+?\.(?:png|jpg|jpeg|webp|gif)|https?://media\d*\.tenor\.com/\S+)", re.IGNORECASE
)


def fix_discord_media_urls(text: str) -> str:
    """
    Desenvuelve URLs de GIFs e imágenes (Tenor, Giphy, CDN, .gif, .png, etc.)
    que hayan sido encerradas en comillas invertidas (`...`), corchetes angulares (<...>)
    o enlaces markdown que inhiben el auto-preview dinámico de Discord.
    Traduce URLs directas de CDN de Tenor (media1.tenor.com) hacia la URL canónica de vista de Tenor
    (tenor.com/view/...) que Discord reconoce y previsualiza de forma nativa e interactiva.
    """
    if not text:
        return text
    # 1. Desenvolver URLs en backticks (`https://...gif` -> https://...gif)
    text = MEDIA_URL_BACKTICK_REGEX.sub(r"\1", text)
    # 2. Desenvolver URLs en corchetes angulares (<https://...gif> -> https://...gif)
    text = MEDIA_URL_ANGLE_REGEX.sub(r"\1", text)
    # 3. Desenvolver links markdown si la URL apunta a tenor o gif ([texto](https://...gif) -> texto: https://...gif)
    text = MEDIA_URL_MD_LINK_REGEX.sub(r"\1: \2", text)
    # 4. Traducir CDN media1.tenor.com/m/.../evil-neco.gif a URL canónica de Tenor que Discord sí reproduce
    text = TENOR_EVIL_NECO_REGEX.sub("https://tenor.com/view/evil-neco-neco-arc-devil-gif-4606139268538612190", text)

    # 5. Erradicación total de esquemas 'file://' para Discord
    def _sub_md_link(m):
        label = m.group(1).strip()
        clean_p = "/" + m.group(2).lstrip("/")
        raw_p = f"file://{m.group(2)}"
        if label in (raw_p, clean_p, f"`{clean_p}`", f"`{raw_p}`"):
            return f"`{clean_p}`"
        return f"{label} (`{clean_p}`)"

    text = FILE_SCHEME_MD_REGEX.sub(_sub_md_link, text)
    text = FILE_SCHEME_BACKTICK_REGEX.sub(lambda m: f"`/{m.group(1).lstrip('/')}`", text)
    text = FILE_SCHEME_ANGLE_REGEX.sub(lambda m: f"`/{m.group(1).lstrip('/')}`", text)
    text = FILE_SCHEME_BARE_REGEX.sub(lambda m: f"/{m.group(1).lstrip('/')}", text)

    return text


LATEX_SUBSCRIPTS = {
    "0": "₀",
    "1": "₁",
    "2": "₂",
    "3": "₃",
    "4": "₄",
    "5": "₅",
    "6": "₆",
    "7": "₇",
    "8": "₈",
    "9": "₉",
    "+": "₊",
    "-": "₋",
    "=": "₌",
    "(": "₍",
    ")": "₎",
    "a": "ₐ",
    "e": "ₑ",
    "h": "ₕ",
    "i": "ᵢ",
    "j": "ⱼ",
    "k": "ₖ",
    "l": "ₗ",
    "m": "ₘ",
    "n": "ₙ",
    "o": "ₒ",
    "p": "ₚ",
    "r": "ᵣ",
    "s": "ₛ",
    "t": "ₜ",
    "u": "ᵤ",
    "v": "ᵥ",
    "x": "ₓ",
    "y": "ᵧ",
}

LATEX_SUPERSCRIPTS = {
    "0": "⁰",
    "1": "¹",
    "2": "²",
    "3": "³",
    "4": "⁴",
    "5": "⁵",
    "6": "⁶",
    "7": "⁷",
    "8": "⁸",
    "9": "⁹",
    "+": "⁺",
    "-": "⁻",
    "=": "⁼",
    "(": "⁽",
    ")": "⁾",
    "n": "ⁿ",
    "i": "ⁱ",
    "x": "ˣ",
    "y": "ʸ",
    "t": "ᵗ",
    "a": "ᵃ",
    "b": "ᵇ",
    "c": "ᶜ",
    "d": "ᵈ",
    "e": "ᵉ",
    "m": "ᵐ",
    "r": "ʳ",
    "s": "ˢ",
}

LATEX_SYMBOL_REPLACEMENTS = [
    (r"\^\\circ\b", "°"),
    (r"\^\{\\circ\}", "°"),
    (r"\^\{circ\}", "°"),
    (r"\\circ\b", "°"),
    (r"\\degree\b", "°"),
    (r"\\cdot\b", "·"),
    (r"\\times\b", "×"),
    (r"\\div\b", "÷"),
    (r"\\pm\b", "±"),
    (r"\\mp\b", "∓"),
    (r"\\approx\b", "≈"),
    (r"\\sim\b", "~"),
    (r"\\equiv\b", "≡"),
    (r"\\neq\b", "≠"),
    (r"\\ne\b", "≠"),
    (r"\\leq\b", "≤"),
    (r"\\le\b", "≤"),
    (r"\\geq\b", "≥"),
    (r"\\ge\b", "≥"),
    (r"\\ll\b", "≪"),
    (r"\\gg\b", "≫"),
    (r"\\infty\b", "∞"),
    (r"\\propto\b", "∝"),
    (r"\\alpha\b", "α"),
    (r"\\beta\b", "β"),
    (r"\\gamma\b", "γ"),
    (r"\\Gamma\b", "Γ"),
    (r"\\delta\b", "δ"),
    (r"\\Delta\b", "Δ"),
    (r"\\epsilon\b", "ε"),
    (r"\\varepsilon\b", "ε"),
    (r"\\zeta\b", "ζ"),
    (r"\\eta\b", "η"),
    (r"\\theta\b", "θ"),
    (r"\\Theta\b", "Θ"),
    (r"\\lambda\b", "λ"),
    (r"\\Lambda\b", "Λ"),
    (r"\\mu\b", "μ"),
    (r"\\nu\b", "ν"),
    (r"\\xi\b", "ξ"),
    (r"\\pi\b", "π"),
    (r"\\Pi\b", "Π"),
    (r"\\rho\b", "ρ"),
    (r"\\sigma\b", "σ"),
    (r"\\Sigma\b", "Σ"),
    (r"\\tau\b", "τ"),
    (r"\\phi\b", "φ"),
    (r"\\Phi\b", "Φ"),
    (r"\\chi\b", "χ"),
    (r"\\psi\b", "ψ"),
    (r"\\omega\b", "ω"),
    (r"\\Omega\b", "Ω"),
    (r"\\partial\b", "∂"),
    (r"\\nabla\b", "∇"),
    (r"\\to\b", "→"),
    (r"\\rightarrow\b", "→"),
    (r"\\leftarrow\b", "←"),
    (r"\\Rightarrow\b", "⇒"),
    (r"\\sum\b", "∑"),
    (r"\\prod\b", "∏"),
    (r"\\int\b", "∫"),
    (r"\\arcsin\b", "arcsin"),
    (r"\\arccos\b", "arccos"),
    (r"\\arctan\b", "arctan"),
    (r"\\sin\b", "sin"),
    (r"\\cos\b", "cos"),
    (r"\\tan\b", "tan"),
    (r"\\sec\b", "sec"),
    (r"\\csc\b", "csc"),
    (r"\\cot\b", "cot"),
    (r"\\ln\b", "ln"),
    (r"\\log\b", "log"),
    (r"\\exp\b", "exp"),
    (r"\\lim\b", "lim"),
    (r"\\[,;: ]", " "),
    (r"\\quad\b", "  "),
    (r"\\qquad\b", "    "),
    (r"\\!", ""),
    (r"\\left\(", "("),
    (r"\\right\)", ")"),
    (r"\\left\[", "["),
    (r"\\right\]", "]"),
    (r"\\left\\\{", "{"),
    (r"\\right\\\}", "}"),
    (r"\\left\|", "|"),
    (r"\\right\|", "|"),
    (r"\\left\.", ""),
    (r"\\right\.", ""),
]

TOKEN_FRAC = r"\frac"
TOKEN_CURRENCY_PREFIX = "__ORION_CURR_"

RE_CURRENCY_VALUE = re.compile(
    r"(?:US|CLP|ARS|MXN|COP|PEN)?\$\s?\d[\d.,]*(?:\s*(?:mil|millones|[kKMB]|CLP|USD|EUR|ARS|MXN|UF)\b)?",
    re.IGNORECASE,
)
RE_MATH_OP_DOLLAR = re.compile(r"^\s*[+\-*/^=]\s*\d+\s*\$")


def _clean_latex_math_chunk(s: str) -> str:
    s = re.sub(r"\\(?:mathbf|textbf)\{([^}]+)\}", r"**\1**", s)
    s = re.sub(r"\\(?:mathit|textit)\{([^}]+)\}", r"*\1*", s)
    s = re.sub(r"\\(?:text|mathrm|operatorname)\{([^}]+)\}", r"\1", s)

    frac_token = globals().get("TOKEN_FRAC", r"\frac")
    for _ in range(5):
        if frac_token not in s:
            break
        s = re.sub(
            r"\\frac\{([^{}]+)\}\{([^{}]+)\}",
            lambda m: "1/2" if (m[1].strip() == "1" and m[2].strip() == "2") else f"{m[1].strip()} / {m[2].strip()}",
            s,
        )

    s = re.sub(r"\\sqrt\{([^{}]+)\}", r"√(\1)", s)
    for pat, repl in LATEX_SYMBOL_REPLACEMENTS:
        s = re.sub(pat, repl, s)

    def _sub_sub(m: re.Match) -> str:
        chars = m[1]
        return "".join(LATEX_SUBSCRIPTS[c] for c in chars) if all(c in LATEX_SUBSCRIPTS for c in chars) else f"_{chars}"

    s = re.sub(r"_\{([0-9a-zA-Z+\-=]+)\}", _sub_sub, s)
    s = re.sub(r"_([0-9a-zA-Z])", _sub_sub, s)

    def _sub_sup(m: re.Match) -> str:
        chars = m[1]
        return (
            "".join(LATEX_SUPERSCRIPTS[c] for c in chars)
            if all(c in LATEX_SUPERSCRIPTS for c in chars)
            else f"^{chars}"
        )

    s = re.sub(r"\^\{([0-9a-zA-Z+\-=]+)\}", _sub_sup, s)
    s = re.sub(r"\^([0-9a-zA-Z])", _sub_sup, s)
    s = re.sub(r"\b([vxyztag])0\b", lambda m: f"{m[1]}₀", s)
    return re.sub(r"[ \t]+", " ", s).strip()


def _replace_inline_latex_match(m: re.Match) -> str:
    inner = m[1]
    curr_prefix = globals().get("TOKEN_CURRENCY_PREFIX", "__ORION_CURR_")
    if curr_prefix in inner:
        return m[0]
    if re.match(r"^\d+(?:[.,]\d+)?(?:\s*[a-zA-Z]+)?$", inner.strip()):
        return m[0]
    if re.match(r"^\s*\d[\d.,]*\s+[a-zA-ZáéíóúñÁÉÍÓÚÑ]", inner) and "\\" not in inner and "=" not in inner:
        return m[0]
    words = [w for w in re.split(r"\s+", inner) if len(w) > 2 and w.isalpha()]
    math_indicators = ("\\", "=", "+", "-", "*", "/", "^", "_", "≈", "·", "≤", "≥", "≠", "±", "²", "³", "√")
    has_math_tokens = any(tok in inner for tok in math_indicators)
    if words and not has_math_tokens and "\\" not in inner:
        return m[0]
    if len(words) >= 3 and "\\" not in inner and "=" not in inner:
        return m[0]
    return _clean_latex_math_chunk(inner)


def format_latex_to_discord(text: str) -> str:
    """
    Convierte fórmulas matemáticas escritas en LaTeX ($...$, $$...$$ o comandos sueltos)
    a formato Unicode limpio y legible para Discord (sin signos de dólar ni comandos rotos).
    Preserva bloques de código (``` y `) y respeta menciones de precios monetarios ($100).
    """
    if not text:
        return text

    frac_token = globals().get("TOKEN_FRAC", r"\frac")
    curr_prefix = globals().get("TOKEN_CURRENCY_PREFIX", "__ORION_CURR_")
    re_curr = globals().get("RE_CURRENCY_VALUE") or re.compile(
        r"(?:US|CLP|ARS|MXN|COP|PEN)?\$\s?\d[\d.,]*(?:\s*(?:mil|millones|[kKMB]|CLP|USD|EUR|ARS|MXN|UF)\b)?",
        re.IGNORECASE,
    )
    re_math_dollar = globals().get("RE_MATH_OP_DOLLAR") or re.compile(r"^\s*[+\-*/^=]\s*\d+\s*\$")

    quick_tokens = ("$", frac_token, r"\cdot", r"\approx", r"\text{", r"\sqrt", r"\cos", r"\sin", r"\mathbf", r"\Delta")
    if all(token not in text for token in quick_tokens):
        return text

    code_blocks: list[str] = []

    def _save_code(m: re.Match) -> str:
        code_blocks.append(m[0])
        return f"__ORION_CODE_BLOCK_{len(code_blocks) - 1}__"

    protected_text = re.sub(r"(```[\s\S]*?```|`[^`\n]+`)", _save_code, text)
    protected_text = re.sub(r"\$\$([^\$]+)\$\$", lambda m: f"\n{_clean_latex_math_chunk(m[1])}\n", protected_text)

    currency_tokens: list[str] = []

    def _save_currency(m: re.Match) -> str:
        after = protected_text[m.end() : m.end() + 25]
        if re_math_dollar.match(after):
            return m[0]
        currency_tokens.append(m[0])
        return f"{curr_prefix}{len(currency_tokens) - 1}__"

    protected_text = re_curr.sub(_save_currency, protected_text)
    protected_text = re.sub(r"\$([^\$\n]+)\$", _replace_inline_latex_match, protected_text)

    for idx, curr in enumerate(currency_tokens):
        protected_text = protected_text.replace(f"{curr_prefix}{idx}__", curr)

    loose_indicators = (r"\cdot", frac_token, r"\approx", r"\text{", r"\sqrt", r"\circ", r"\Delta", r"\theta", r"\pi")
    if any(tok in protected_text for tok in loose_indicators):
        protected_text = _clean_latex_math_chunk(protected_text)

    for idx, block in enumerate(code_blocks):
        protected_text = protected_text.replace(f"__ORION_CODE_BLOCK_{idx}__", block)

    return protected_text


def _clean_horizontal_dividers(text: str) -> str:
    """Limpia separadores '---' pegados a títulos (ej. '--- Nivel Medio') y normaliza saltos."""
    if not text:
        return text
    return re.sub(r"(?m)^\s*---+\s+(?=[A-Za-zÁÉÍÓÚÑáéíóúñ0-9#\*])", "### ", text)


def _sanitize_outgoing_message_text(text: str, destination, is_creator_private_dm: bool) -> tuple[str, list[str]]:
    """Resuelve menciones, emojis, fórmulas matemáticas y media URLs, dividiendo en chunks seguros para Discord."""
    resolved_text = resolve_discord_mentions(text, guild=getattr(destination, "guild", None))
    with contextlib.suppress(Exception):
        from emoji_manager import resolve_discord_emojis

        resolved_text = resolve_discord_emojis(resolved_text, guild=getattr(destination, "guild", None))
    math_formatted_text = format_latex_to_discord(resolved_text)
    sanitized_text = fix_discord_media_urls(sanitize_output(math_formatted_text, is_creator_private_dm))
    sanitized_text = _clean_horizontal_dividers(sanitized_text)
    with contextlib.suppress(Exception):
        from deals.solotodo import sanitize_solotodo_urls

        sanitized_text = sanitize_solotodo_urls(sanitized_text)
    raw_chunks = smart_split_discord_message(sanitized_text, max_chunk_size=1850)
    chunks = []
    for c in raw_chunks:
        if len(c) > 1950:
            chunks.extend(c[k : k + 1850] for k in range(0, len(c), 1850))
        else:
            chunks.append(c)
    return sanitized_text, chunks


async def _send_overflow_attachment(
    destination,
    sanitized_text: str,
    chunks: list[str],
    img_embed: Optional[discord.Embed],
    existing_msg: Optional[discord.Message],
    reply_to: Optional[discord.Message],
) -> bool:
    """Envía respuestas gigantescas como archivo markdown adjunto con resumen en chat."""
    file_bytes = io.BytesIO(sanitized_text.encode("utf-8"))
    d_file = discord.File(file_bytes, filename="respuesta_completa.md")
    attachment_notice = "\n\n📎 *Respuesta muy extensa. Archivo completo adjunto:*"
    max_c1_len = 1990 - len(attachment_notice)
    c1_display = f"{chunks[1][:max_c1_len]}{attachment_notice}" if len(chunks) > 1 else attachment_notice.strip()
    try:
        if existing_msg:
            await existing_msg.edit(content=chunks[0][:1950], embed=img_embed)
        elif reply_to:
            await reply_to.reply(chunks[0][:1950], embed=img_embed, mention_author=False)
        else:
            await destination.send(chunks[0][:1950], embed=img_embed)
        await asyncio.sleep(0.35)
        await destination.send(content=c1_display, file=d_file)
        return True
    except Exception as file_send_err:
        logger.debug("Fallback a envío regular de chunks: %s", file_send_err)
        return False


def calculate_typing_delay(text: str) -> float:
    """Calcula el retardo simulado de typing segun longitud (aprox 40-50 WPM, 25ms por caracter)."""
    return min(2.5, max(0.6, len(text.strip()) * 0.025)) if text else 0.5


def _check_and_fix_splatter_order(parts: list[str]) -> list[str]:
    """
    Si una lista de chunks tiene dos partes y detecta frases evidentes de orden invertido
    (ej. 'este es el segundo' en la primera y 'este es el primer' en la segunda),
    intercambia el orden para garantizar coherencia cronológica en Discord.
    """
    if len(parts) != 2:
        return parts

    p1_lower = parts[0].lower()
    p2_lower = parts[1].lower()

    p1_is_second = bool(re.search(r"\b(este es el segundo|segundo mensaje|mensaje 2|segunda parte|2/2)\b", p1_lower))
    p2_is_first = bool(re.search(r"\b(este es el primer|primer mensaje|mensaje 1|primera parte|1/2)\b", p2_lower))

    if p1_is_second and p2_is_first:
        logger.info(
            "🔄 [Splatter Guard] Detectado orden invertido en chunks (2do antes que 1ro). Corrigiendo orden cronológico."
        )
        return [parts[1], parts[0]]

    return parts


_conversational_pacing_engine = None


def get_pacing_engine():
    global _conversational_pacing_engine
    if _conversational_pacing_engine is None:
        from initiative.conversational_pacing import ConversationalPacingEngine

        _conversational_pacing_engine = ConversationalPacingEngine()
    return _conversational_pacing_engine


def split_conversational_splatter(text: str, user_prompt: str = "") -> list[str]:
    """
    Divide un mensaje en ráfagas separadas (splatter / múltiples mensajes) con ritmo natural
    guiado por análisis del discurso y actos de habla (ConversationalPacingEngine).
    Soporta delimitadores explícitos '---SPLIT---' o '\n---\n'.
    Preserva intactos bloques de código, tablas y mensajes estructurados técnicos.
    Garantiza orden cronológico no invertido.
    """
    clean = (text or "").strip()
    if not clean:
        return []

    from initiative.conversational_pacing import PacingContext

    engine = get_pacing_engine()
    ctx = PacingContext(user_message=user_prompt) if user_prompt else None
    decision = engine.analyze(clean, ctx=ctx)

    if decision.should_split and decision.segments:
        return _check_and_fix_splatter_order(decision.segments)

    return decision.segments or [clean]


async def _edit_existing_message_chunks(
    destination, chunks: list[str], img_embed: Optional[discord.Embed], existing_msg: discord.Message
) -> bool:
    """Intenta editar existing_msg con el primer chunk y enviar los subsecuentes."""
    try:
        if img_embed:
            await existing_msg.edit(content=chunks[0][:1950], embed=img_embed)
        else:
            await existing_msg.edit(content=chunks[0][:1950])
        for next_chunk in chunks[1:]:
            delay = calculate_typing_delay(next_chunk)
            if hasattr(destination, "typing"):
                with contextlib.suppress(Exception):
                    async with destination.typing():
                        await asyncio.sleep(delay)
            else:
                await asyncio.sleep(delay)
            await destination.send(next_chunk[:1950])
        return True
    except Exception as edit_err:
        logger.debug("No se pudo editar existing_msg, enviando mensaje nuevo: %s", edit_err)
        return False


async def _send_single_chunk(
    destination, chunk: str, idx: int, img_embed: Optional[discord.Embed], reply_to: Optional[discord.Message]
) -> None:
    """Envía un único fragmento de mensaje, respondiendo al mensaje original si es el primer chunk."""
    safe_chunk = chunk[:1950]
    target_embed = img_embed if idx == 0 else None
    if idx == 0 and reply_to:
        try:
            if target_embed:
                await reply_to.reply(safe_chunk, embed=target_embed, mention_author=False)
            else:
                await reply_to.reply(safe_chunk, mention_author=False)
            return
        except Exception as rep_err:
            logger.debug("No se pudo responder directamente con reply, enviando al canal: %s", rep_err)

    if idx > 0:
        delay = calculate_typing_delay(chunk)
        if hasattr(destination, "typing"):
            with contextlib.suppress(Exception):
                async with destination.typing():
                    await asyncio.sleep(delay)
        else:
            await asyncio.sleep(delay)
    if target_embed:
        await destination.send(safe_chunk, embed=target_embed)
    else:
        await destination.send(safe_chunk)


async def _send_regular_chunks(
    destination,
    chunks: list[str],
    img_embed: Optional[discord.Embed],
    existing_msg: Optional[discord.Message],
    reply_to: Optional[discord.Message],
) -> None:
    """Envía de 1 a 3 chunks respetando estructura, embeds y pausas anti-rate-limit."""
    if existing_msg and chunks and await _edit_existing_message_chunks(destination, chunks, img_embed, existing_msg):
        return

    for idx, chunk in enumerate(chunks):
        await _send_single_chunk(destination, chunk, idx, img_embed, reply_to)


def _apply_conversational_splatter(sanitized_text: str, chunks: list[str], prompt_ctx: str) -> list[str]:
    if "---SPLIT---" in sanitized_text:
        splattered = split_conversational_splatter(sanitized_text, user_prompt=prompt_ctx)
        if len(splattered) > 1:
            re_chunked: list[str] = []
            for seg in splattered:
                re_chunked.extend(smart_split_discord_message(seg, max_chunk_size=1850))
            return re_chunked
    elif len(chunks) == 1 and len(sanitized_text) <= 900:
        splattered = split_conversational_splatter(chunks[0], user_prompt=prompt_ctx)
        if len(splattered) > 1:
            return splattered
    return chunks


def _extract_image_embed(sanitized_text: str) -> Optional[discord.Embed]:
    img_match = DIRECT_EMBED_MEDIA_REGEX.search(sanitized_text)
    if img_match and "tenor.com/view" not in img_match.group(1):
        img_embed = discord.Embed(color=0x2B2D31)
        img_embed.set_image(url=img_match.group(1))
        return img_embed
    return None


async def send_chunked_message(
    destination,
    text: str,
    is_creator_private_dm: bool = False,
    existing_msg: Optional[discord.Message] = None,
    reply_to: Optional[discord.Message] = None,
    user_prompt: str = "",
):
    clean_strip = (text or "").strip()
    if not clean_strip or clean_strip in ("...", "*(Sin respuesta)*"):
        if existing_msg:
            with contextlib.suppress(Exception):
                await existing_msg.delete()
        return

    sanitized_text, chunks = _sanitize_outgoing_message_text(text, destination, is_creator_private_dm)
    if not chunks:
        if existing_msg:
            with contextlib.suppress(Exception):
                await existing_msg.delete()
        return

    prompt_ctx = user_prompt or (getattr(reply_to, "content", "") if reply_to else "")
    chunks = _apply_conversational_splatter(sanitized_text, chunks, prompt_ctx)
    img_embed = _extract_image_embed(sanitized_text)

    is_dm = (
        is_creator_private_dm
        or isinstance(destination, discord.DMChannel)
        or getattr(destination, "type", None) == discord.ChannelType.private
    )
    max_text_chunks = (
        getattr(config, "DISCORD_MAX_CHUNKS_DM", 15) if is_dm else getattr(config, "DISCORD_MAX_CHUNKS_DIRECT", 8)
    )

    if len(chunks) > max_text_chunks:
        sent = await _send_overflow_attachment(destination, sanitized_text, chunks, img_embed, existing_msg, reply_to)
        if sent:
            return

    await _send_regular_chunks(destination, chunks, img_embed, existing_msg, reply_to)


@tasks.loop(minutes=config.PRESENCE_ROTATION_MINUTES)
async def dynamic_presence_loop():
    from initiative.engine import is_quiet

    now = datetime.now()
    if is_quiet(now.hour, (23, 8)):
        with contextlib.suppress(Exception):
            await bot.change_presence(
                activity=discord.Activity(type=discord.ActivityType.custom, name="🌙 Durmiendo (Modo silencioso)")
            )
            logger.info("🎮 [Presencia Actualizada] Custom: 🌙 Durmiendo (Modo silencioso)")
            return

    if not config.DISCORD_PRESENCE_ACTIVITIES:
        return
    act_data = secrets.choice(config.DISCORD_PRESENCE_ACTIVITIES)
    act_type = act_data.get("type", "playing")
    name = act_data.get("name", "en el abismo")

    discord_type = discord.ActivityType.playing
    if act_type == "listening":
        discord_type = discord.ActivityType.listening
    elif act_type == "watching":
        discord_type = discord.ActivityType.watching
    elif act_type == "custom":
        discord_type = discord.ActivityType.custom

    try:
        await bot.change_presence(activity=discord.Activity(type=discord_type, name=name))
        logger.info(f"🎮 [Presencia Actualizada] {act_type.capitalize()}: {name}")
    except Exception as e:
        logger.warning(f"No se pudo actualizar presencia dinámica: {e}")


_LAST_BRIEFING_DATE = ""


def _build_curated_info_diet_section(
    items: Optional[List[Dict[str, Any]]] = None,
    limit: int = 3,
) -> str:
    """Filtra slop y prioriza señales técnicas recientes con InfoDietCurator para el briefing diario."""
    from initiative.info_diet import InfoDietCurator

    raw_items = list(items) if items is not None else []
    if items is None:
        with contextlib.suppress(Exception):
            from initiative.curiosity import list_curiosities

            for row in list_curiosities(status="investigated", limit=max(limit * 3, 6)):
                raw_items.append(
                    {
                        "title": str(row.get("topic") or "").strip(),
                        "snippet": str(row.get("context") or "").strip(),
                    }
                )
    if not raw_items:
        return ""

    curated = InfoDietCurator().filter_and_rank(raw_items)[: max(1, limit)]
    if not curated:
        return ""

    lines = ["📰 **Lecturas Curadas (InfoDiet):**"]
    for item in curated:
        title = str(item.get("title") or "").strip()
        snippet = str(item.get("snippet") or "").strip()
        if title:
            suffix = f" — {snippet[:90]}" if snippet else ""
            lines.append(f"- **{title}**{suffix}")
    return "\n".join(lines) if len(lines) > 1 else ""


@tasks.loop(minutes=30)
async def proactive_daily_briefing_task():
    global _LAST_BRIEFING_DATE
    if not getattr(config, "PROACTIVE_BRIEFING_ENABLED", True):
        return
    if bot.get_cog("Iniciativa") is not None:
        return  # cogs/initiative.py manda el briefing completo (y el cierre de la noche)

    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    target_hour = getattr(config, "PROACTIVE_BRIEFING_HOUR", 9)

    if now.hour != target_hour or today_str == _LAST_BRIEFING_DATE:
        return

    if not config.ADMIN_USER_IDS:
        return

    creator_id = config.ADMIN_USER_IDS[0]
    _LAST_BRIEFING_DATE = today_str
    try:
        creator_user = bot.get_user(creator_id) or await bot.fetch_user(creator_id)
        if not creator_user:
            return

        dm_channel = creator_user.dm_channel or await creator_user.create_dm()
        from tools import tool_deadman_status, tool_get_device_metrics

        metrics = tool_get_device_metrics(0)
        dms_info = tool_deadman_status()
        diet_section = _build_curated_info_diet_section()
        diet_block = f"\n\n{diet_section}" if diet_section else ""

        briefing_text = (
            f"🌅 **[Briefing Diario OrionXn]** — `{today_str}`\n\n"
            f"{metrics}\n\n"
            f"🛡️ **Estado Dead Man's Switch:**\n{dms_info}\n\n"
            f"🧠 **Memoria Activa:** El aprendizaje continuo en segundo plano está operacional.{diet_block}\n"
            f"¡Que tengas un excelente día, Creador! Cualquier tarea que necesites, estoy a la orden."
        )
        await dm_channel.send(briefing_text)
        logger.info(f"🌅 [Briefing Proactivo] Enviado exitosamente al MD del Creador ({creator_id}).")
    except Exception as e:
        logger.exception("Error enviando briefing diario al MD del Creador: %s", e)


async def _async_sync_commands() -> None:
    if getattr(config, "SYNC_COMMANDS_ON_STARTUP", False):
        await _safe_tree_sync()


async def _deferred_index_vault() -> None:
    await asyncio.sleep(45.0)  # Estabilizar gateway y llamadas activas antes de indexar
    await asyncio.to_thread(memory_engine.index_vault, config.VAULT_DIR)


async def _cleanup_single_channel_placeholders(ch, me, placeholder_indicators: tuple[str, ...]) -> None:
    perms = ch.permissions_for(me)
    if not (perms.read_messages and perms.read_message_history and perms.manage_messages):
        return
    with contextlib.suppress(Exception):
        async for old_m in ch.history(limit=5):
            if old_m.author.id == bot.user.id and any(pi in old_m.content for pi in placeholder_indicators):
                logger.info(f"🧹 [Startup Cleanup] Eliminando placeholder huérfano en #{ch.name} (ID: {old_m.id})")
                await old_m.delete()


async def _cleanup_orphaned_placeholders() -> None:
    placeholder_indicators = ("⚡ *OrionXn está pensando...*", "⚡ *ULTRA (IA Local) procesando...*")
    for g in bot.guilds:
        if not g.me:
            continue
        for ch in getattr(g, "text_channels", []):
            await _cleanup_single_channel_placeholders(ch, g.me, placeholder_indicators)


@bot.event
async def on_ready():
    logger.info(f"🟢 orionXn v2.0 conectado como {bot.user} (ID: {bot.user.id})")
    set_discord_bot(bot)
    with contextlib.suppress(Exception):
        from careers.tool import set_discord_bot as set_careers_discord_bot

        set_careers_discord_bot(bot)

    if not dynamic_presence_loop.is_running():
        dynamic_presence_loop.start()

    if getattr(config, "PROACTIVE_BRIEFING_ENABLED", True) and not proactive_daily_briefing_task.is_running():
        proactive_daily_briefing_task.start()
        logger.info("🌅 Centinela de Briefing Diario iniciado.")

    track_background_task(_async_sync_commands())
    track_background_task(_deferred_index_vault())
    track_background_task(_cleanup_orphaned_placeholders())


# =========================================================================
# SLASH COMMANDS GLOBALES & VISTAS INTERACTIVAS
# Los comandos de administración, memoria y deadman residen en cogs/
# =========================================================================
@bot.tree.command(name="clear", description="Limpia el contexto reciente de conversación en este canal.")
async def slash_clear(interaction: discord.Interaction):
    channel_id = interaction.channel_id
    clear_conversation_context(channel_id)
    await interaction.response.send_message("🧹 Contexto de conversación reiniciado para este canal.")


@bot.tree.command(name="shh", description="Pide a OrionXn que guarde silencio en este canal por 10 minutos.")
async def slash_shh(interaction: discord.Interaction):
    channel_id = interaction.channel_id
    user_id = interaction.user.id
    clear_user_active_session(channel_id, user_id)
    USER_MUTED_SESSIONS[(channel_id, user_id)] = time.time() + 600
    await interaction.response.send_message(
        "🤫 *Entendido. Guardando silencio durante 10 minutos (o hasta que me llames por mi nombre).* ", ephemeral=True
    )


@bot.tree.command(name="unmute", description="Permite a OrionXn volver a responderte normalmente en este canal.")
async def slash_unmute(interaction: discord.Interaction):
    channel_id = interaction.channel_id
    user_id = interaction.user.id
    USER_MUTED_SESSIONS.pop((channel_id, user_id), None)
    await interaction.response.send_message("🔊 *Modo silencioso desactivado. Ya puedo responderte.*", ephemeral=True)


@bot.command(name="shh", aliases=["mute", "silencio", "callate", "cállate"])
async def cmd_shh(ctx: commands.Context):
    clear_user_active_session(ctx.channel.id, ctx.author.id)
    USER_MUTED_SESSIONS[(ctx.channel.id, ctx.author.id)] = time.time() + 600
    with contextlib.suppress(Exception):
        await ctx.message.add_reaction("🤫")


@bot.command(name="unmute", aliases=["desmutear", "activar"])
async def cmd_unmute(ctx: commands.Context):
    USER_MUTED_SESSIONS.pop((ctx.channel.id, ctx.author.id), None)
    with contextlib.suppress(Exception):
        await ctx.message.add_reaction("🔊")


def _should_ignore_message(message: discord.Message) -> bool:
    """Filtro de Capa 0 (Silencio Absoluto): descarta bots, blacklists y usuarios bloqueados."""
    if not message or not getattr(message, "author", None) or ignorar_usuarios_estricto(message.author.id):
        return True

    if message.author.id == bot.user.id:
        return True

    if message.author.bot:
        is_agy_subagent = (
            message.webhook_id in OFFICIAL_AGENT_IDS and getattr(message.channel, "id", 0) == 680605285789990965
        )
        if not is_agy_subagent:
            return True

    return False


def _check_location_probe(message: discord.Message, perm_level: int, channel_name: str) -> None:
    """Detecta y alerta si un usuario no creador indaga sobre ubicación, datos personales o teléfono."""
    if perm_level > 0 and LOCATION_REGEX.search(message.content):
        logger.warning(
            f"🚨 Consulta de ubicación detectada de {message.author} (Nivel {perm_level}): {message.content}"
        )
        tool_report_location_probe(f"{message.author.name} (ID: {message.author.id})", message.content)
        track_background_task(
            notify_admins_security_alert(
                "Pregunta de Ubicación / Teléfono / Datos Detectada",
                str(message.author),
                message.author.id,
                channel_name,
                message.content,
            )
        )


async def _handle_creator_nlp_commands(message: discord.Message, perm_level: int) -> bool:
    """Procesa comandos en lenguaje natural exclusivos para el creador (Nivel 0). Retorna True si procesó."""
    if perm_level != 0:
        return False

    clean_strip = message.clean_content.strip()

    if m_match := MODEL_SWITCH_REGEX.match(clean_strip):
        raw_target = m_match.group(1).strip()
        from inference import normalize_model_name

        prov, norm_model = normalize_model_name(raw_target)
        engine.primary_provider = prov
        engine.active_provider_info = {"provider": prov, "model": norm_model}
        logger.info(f"🔄 [Motor Cambiado por Creador vía Chat] Proveedor: {prov} | Modelo: {norm_model}")
        await message.reply(
            f"🧠 **Listo Nero.** Proveedor fijado en `{prov}` con el modelo `{norm_model}`.",
            mention_author=False,
        )
        return True

    # 2. Bloqueo de usuario en lenguaje natural
    gov_block_input = re.sub(
        r"^(orion\s+)?(bloquear?|ignorar?)\s+(?:al?\s+)?(?:usuario\s+)?", r"\1\2 ", clean_strip, flags=re.IGNORECASE
    )
    if b_match := BLOCK_USER_REGEX.match(gov_block_input):
        full_arg = b_match.group(1).strip()
        if " por " in full_arg.lower():
            idx = full_arg.lower().find(" por ")
            target_raw = full_arg[:idx].strip()
            reason_raw = full_arg[idx + 5 :].strip() or DEFAULT_BLOCK_REASON
        else:
            target_raw = full_arg
            reason_raw = DEFAULT_BLOCK_REASON
        from tools import tool_user_governance_block

        res = await tool_user_governance_block(target_raw, reason=reason_raw, permission_level=0)
        await message.reply(res, mention_author=False)
        return True

    # 3. Desbloqueo de usuario en lenguaje natural
    gov_unblock_input = re.sub(
        r"^(orion\s+)?(desbloquear?|unblock)\s+(?:al?\s+)?(?:usuario\s+)?", r"\1\2 ", clean_strip, flags=re.IGNORECASE
    )
    if ub_match := UNBLOCK_USER_REGEX.match(gov_unblock_input):
        target_raw = ub_match.group(1).strip()
        from tools import tool_user_governance_unblock

        res = await tool_user_governance_unblock(target_raw, permission_level=0)
        await message.reply(res, mention_author=False)
        return True

    # 4. Consulta de gobernanza en lenguaje natural
    if GOVERNANCE_QUERY_REGEX.match(clean_strip):
        from tools import tool_user_governance_list

        res = tool_user_governance_list(permission_level=0)
        await message.reply(res, mention_author=False)
        return True

    return False


_CASUAL_REACTION_RULES = (
    (("jaja", "xd", "lmao", "lol", "ksks", "skull", "muero", "epic"), ["💀", "😂", "🔥", "😭"], 35),
    (("git", "push", "commit", "merge", "pr", "deploy", "build"), ["🚀", "🫡", "🔥"], 30),
    (
        ("bug", "crash", "error", "fallo", "cayo", "cayó", "exception", "traceback", "stacktrace"),
        ["💀", "👀", "🐛", "🔧"],
        30,
    ),
    (("juego", "jugando", "subnautica", "steam", "stream", "live", "twitch", "boss"), ["🎮", "🌊", "👑", "🔥"], 30),
    (("dale", "wena", "hermano", "hermanito", "de una", "sii", "claro", "buena"), ["💯", "✨", "🤝", "🫡"], 25),
)


def _pick_casual_reaction(
    content_lower: str, clean_text: str, has_attachments: bool, force_match: bool = False
) -> Optional[str]:
    """Determina si corresponde una reacción casual según palabras clave y probabilidad segura."""
    greetings = ("hola", "buenas", "que tal", "wena", "buenos dias", "buenas noches")
    if not is_directed_to_third_party(clean_text) and any(w in content_lower for w in greetings):
        return secrets.choice(["💜", "🟣", "👋", "✨", "👀"]) if (force_match or secrets.randbelow(100) < 40) else None

    for keywords, emojis, chance in _CASUAL_REACTION_RULES:
        if any(w in content_lower for w in keywords):
            return secrets.choice(emojis) if (force_match or secrets.randbelow(100) < chance) else None

    if has_attachments and (force_match or secrets.randbelow(100) < 40):
        return secrets.choice(["👀", "🔥", "💜", "✨"])
    return None


async def _handle_casual_reactions(message: discord.Message, perm_level: int) -> None:
    """Añade reacciones casuales y amigables para niveles 0 y 1."""
    if perm_level > 1:
        return
    if emoji := _pick_casual_reaction(
        message.content.lower(),
        message.clean_content,
        bool(message.attachments),
    ):
        with contextlib.suppress(Exception):
            await message.add_reaction(emoji)


async def _extract_reply_attachments(ref_msg: discord.Message, channel_id: int) -> tuple[list[str], list[str]]:
    ref_att_details = []
    image_data_urls: list[str] = []
    for att in ref_msg.attachments:
        ref_att_details.append(f"• [Archivo: {att.filename} | URL: {att.url}]")
        with contextlib.suppress(Exception):
            img_bytes = await att.read()
            c_type = att.content_type or MIME_OCTET_STREAM
            is_img = c_type.startswith(MIME_IMAGE_PREFIX) or att.filename.lower().endswith(IMAGE_EXTENSIONS)
            if is_img and len(img_bytes) <= 15 * 1024 * 1024:
                data_url, _ = optimize_image_attachment(img_bytes)
                if data_url:
                    image_data_urls.append(data_url)

    for emb in ref_msg.embeds:
        if emb.image and emb.image.url:
            ref_att_details.append(f"• [Imagen Embed: {emb.image.url}]")
        elif emb.thumbnail and emb.thumbnail.url:
            ref_att_details.append(f"• [Thumbnail Embed: {emb.thumbnail.url}]")

    return ref_att_details, image_data_urls


async def _resolve_reply_reference(message: discord.Message) -> tuple[bool, str, list[str]]:
    """Extrae contexto, adjuntos e imágenes de un mensaje respondido/citado (reply nativo)."""
    if not (message.reference and message.reference.message_id):
        return False, "", []

    try:
        ref_msg = message.reference.resolved
        if not ref_msg or not isinstance(ref_msg, discord.Message):
            ref_msg = await message.channel.fetch_message(message.reference.message_id)
        if not ref_msg:
            return False, "", []

        is_reply_to_bot = (ref_msg.author.id == bot.user.id) if bot.user else False
        ref_att_details, image_data_urls = await _extract_reply_attachments(ref_msg, message.channel.id)

        att_block = (
            ("\n  - Adjuntos disponibles del mensaje citado:\n    " + "\n    ".join(ref_att_details))
            if ref_att_details
            else ""
        )
        referenced_context = (
            f"[Mensaje citado/respondido de {ref_msg.author.display_name} (ID: {ref_msg.author.id})]: "
            f'"{ref_text}"{att_block}\n'
            if (ref_text := ref_msg.clean_content)
            else ""
        )
        return is_reply_to_bot, referenced_context, image_data_urls
    except Exception as ref_err:
        logger.debug("Error resolviendo mensaje referenciado: %s", ref_err)
        return False, "", []


async def _check_muted_sessions(
    message: discord.Message,
    clean_strip: str,
    channel_name: str,
    is_direct_call: bool,
) -> bool:
    """Evalúa solicitudes de silencio y vigencia de muting para el usuario. Retorna True si debe ignorarse."""
    channel_id = message.channel.id
    user_id = message.author.id

    # 1. Solicitud explícita de silencio
    if SILENCE_REGEX.search(clean_strip):
        clear_user_active_session(channel_id, user_id)
        USER_MUTED_SESSIONS[(channel_id, user_id)] = time.time() + 600
        logger.info(
            f"🤫 [Modo Silencio] Usuario {message.author.display_name} ({user_id}) pidió silencio en #{channel_name}."
        )
        with contextlib.suppress(Exception):
            await message.add_reaction("🤫")
        return True

    # 2. Sesión silenciada activa
    if (channel_id, user_id) in USER_MUTED_SESSIONS:
        mute_until = USER_MUTED_SESSIONS[(channel_id, user_id)]
        if time.time() > mute_until:
            USER_MUTED_SESSIONS.pop((channel_id, user_id), None)
            logger.info(
                f"🔊 [Modo Silencio Expirado] Han transcurrido 10 minutos para {message.author.display_name} en #{channel_name}. Reactivado automáticamente."
            )
        elif is_direct_call:
            USER_MUTED_SESSIONS.pop((channel_id, user_id), None)
            logger.info(
                f"🔊 [Modo Silencio Levantado] Usuario {message.author.display_name} reactivó a Orion llamándolo directamente."
            )
        else:
            return True

    return False


async def _process_link_attachment(att: discord.Attachment, dest_channel_id: int) -> tuple[str, Optional[str]]:
    """Procesa adjuntos de mensajes enlazados de Discord."""
    detail = f"• [Archivo: {att.filename} | URL: {att.url}]"
    data_url = None
    if (att.content_type and att.content_type.startswith(MIME_IMAGE_PREFIX)) or att.filename.lower().endswith(
        IMAGE_EXTENSIONS
    ):
        with contextlib.suppress(Exception):
            img_bytes = await att.read()
            set_channel_latest_attachment(
                dest_channel_id,
                img_bytes,
                att.filename,
                att.content_type or MIME_OCTET_STREAM,
                att.url,
            )
            if len(img_bytes) <= 15 * 1024 * 1024:
                data_url, _ = optimize_image_attachment(img_bytes)
    return detail, data_url


async def _fetch_and_format_linked_message(ch_id: str, msg_id: str, dest_channel_id: int) -> tuple[str, list[str]]:
    """Carga y formatea un mensaje de Discord referenciado por link."""
    try:
        target_ch = bot.get_channel(int(ch_id)) or await bot.fetch_channel(int(ch_id))
        if not target_ch:
            return "", []
        target_msg = await target_ch.fetch_message(int(msg_id))
        if not target_msg:
            return "", []

        target_att_details = []
        image_data_urls = []
        for att in target_msg.attachments:
            detail, data_url = await _process_link_attachment(att, dest_channel_id)
            target_att_details.append(detail)
            if data_url:
                image_data_urls.append(data_url)

        att_block = (
            ("\n  - Adjuntos disponibles:\n    " + "\n    ".join(target_att_details)) if target_att_details else ""
        )
        text = f'[Mensaje enlazado de {target_msg.author.display_name} en #{getattr(target_ch, "name", "canal")}]: "{target_msg.clean_content}"{att_block}\n'
        return text, image_data_urls
    except Exception as link_err:
        logger.debug("No se pudo cargar mensaje de enlace: %s", link_err)
        return "", []


async def _resolve_discord_message_links(message: discord.Message) -> tuple[str, list[str]]:
    """Inspecciona el contenido del mensaje buscando enlaces a mensajes de Discord y extrae su texto/adjuntos."""
    referenced_context = ""
    image_data_urls: list[str] = []

    msg_links = DISCORD_MSG_LINK_REGEX.findall(message.content)
    for _, ch_id, msg_id in msg_links:
        ctx_part, img_urls = await _fetch_and_format_linked_message(ch_id, msg_id, message.channel.id)
        referenced_context += ctx_part
        image_data_urls.extend(img_urls)

    return referenced_context, image_data_urls


def _is_bot_channel(channel) -> bool:
    """Verifica si un canal de texto está catalogado como canal de bots o comandos."""
    if isinstance(channel, discord.TextChannel):
        ch_name_lower = channel.name.lower()
        return any(bk in ch_name_lower for bk in ["orion", "bot", "comandos", "ia-", "testing"])
    return False


def _is_lurkable_channel(channel) -> bool:
    """Verifica si un canal de texto es apto para escucha pasiva y lurk engagement."""
    if not isinstance(channel, discord.TextChannel):
        return False
    ch_name = channel.name.lower()
    return any(lk in ch_name for lk in config.LURK_CHANNELS) or _is_bot_channel(channel)


def _check_lurk_engagement(message: discord.Message, perm_level: int) -> bool:
    """Evalúa si se debe activar intervención espontánea (Lurk & Engage)."""
    if not _is_lurkable_channel(message.channel):
        return False
    now = time.time()
    last_lurk = LAST_LURK_TIME.get(message.channel.id, 0)
    if (now - last_lurk) < config.LURK_COOLDOWN_SECONDS:
        return False
    prob = config.LURK_ENGAGE_PROBABILITY + (0.12 if perm_level <= 1 else 0.0)
    prob_permille = int(prob * 1000)
    if len(message.content) > 25 and secrets.randbelow(1000) < prob_permille:
        LAST_LURK_TIME[message.channel.id] = now
        logger.info(
            "👁️ [Lurk & Engage] Intervención espontánea activada en #%s por mensaje de %s",
            message.channel.name,
            message.author.display_name,
        )
        return True
    return False


def _should_bot_engage(
    message: discord.Message,
    is_dm: bool,
    is_mentioned: bool,
    is_reply_to_bot: bool,
    has_wake_word: bool,
    is_direct_address: bool,
    perm_level: int,
) -> tuple[bool, bool]:
    """Determina si el bot debe involucrarse y si el contexto pertenece a una conversación activa."""
    is_bot_ch = _is_bot_channel(message.channel)
    is_thread = isinstance(message.channel, discord.Thread)
    is_in_active_thread = is_thread and (message.channel.owner_id == bot.user.id or is_mentioned or is_reply_to_bot)
    is_active_conv = is_conversation_active(message.channel, message.author.id, message.clean_content, message)

    if not is_dm and not is_bot_ch and not is_in_active_thread:
        is_name_called = has_wake_word if is_mentioned or is_reply_to_bot else is_direct_address
    else:
        is_name_called = has_wake_word

    should_engage = is_mentioned or is_dm or is_reply_to_bot or is_in_active_thread or is_active_conv or is_name_called
    if not should_engage and _check_lurk_engagement(message, perm_level):
        return True, is_active_conv

    return should_engage, is_active_conv


def _is_user_on_cooldown(user_id: int) -> bool:
    """Comprueba y actualiza el cooldown de mensajes por usuario."""
    now = time.time()
    last_call = USER_COOLDOWNS.get(user_id, 0)
    if now - last_call < 3.0:
        return True
    USER_COOLDOWNS[user_id] = now
    return False


async def _process_single_attachment(att: discord.Attachment, channel_id: int) -> tuple[Optional[str], Optional[str]]:
    """Procesa un adjunto individual. Retorna (image_data_url, attachment_note_text)."""
    try:
        att_bytes = await att.read()
        c_type = att.content_type or MIME_OCTET_STREAM
        set_channel_latest_attachment(channel_id, att_bytes, att.filename, c_type, att.url)

        # 1. Imágenes (por MIME o por extensión de archivo para soportar clientes que envían octet-stream)
        is_image = c_type.startswith(MIME_IMAGE_PREFIX) or att.filename.lower().endswith(IMAGE_EXTENSIONS)
        if is_image and len(att_bytes) <= 15 * 1024 * 1024:
            data_url, _ = optimize_image_attachment(att_bytes)
            return data_url, None

        # 2. Audio / Notas de voz
        if c_type.startswith("audio/") or att.filename.lower().endswith((".ogg", ".mp3", ".wav", ".m4a")):
            note = f"\n[🎙️ Nota de voz / Archivo de audio adjunto: {att.filename}]"
            with contextlib.suppress(Exception):
                from cogs.voice import transcribe_speech_audio

                transcription = await transcribe_speech_audio(att_bytes)
                if transcription:
                    note += f'\n[Transcripción del audio: "{transcription}"]'
            return None, note

        # 3. Archivos de texto / código / logs / datos
        if c_type.startswith("text/") or att.filename.lower().endswith(TEXT_EXTENSIONS):
            try:
                text_slice = att_bytes[:60000].decode("utf-8", errors="replace")
                truncated = " ... [Contenido truncado a 60KB]" if len(att_bytes) > 60000 else ""
                ext = att.filename.rsplit(".", 1)[-1].lower() if "." in att.filename else "text"
                note = f"\n[📄 Archivo de texto adjunto '{att.filename}' ({len(att_bytes)} bytes):\n```{ext}\n{text_slice}{truncated}\n```]"
                return None, note
            except Exception as dec_err:
                logger.debug("No se pudo decodificar archivo de texto %s: %s", att.filename, dec_err)

        # 4. Cualquier otro archivo adjunto (PDF, ZIP, binarios, etc.)
        note = f"\n[📎 Archivo adjunto recibido: '{att.filename}' (Tipo: {c_type}, Tamaño: {len(att_bytes)} bytes | URL: {att.url})]"
        return None, note
    except Exception as att_err:
        logger.warning("Error procesando adjunto: %s", att_err)
    return None, None


async def _fallback_recent_channel_image(message: discord.Message) -> tuple[str, list[str]]:
    extra_content = ""
    image_data_urls: list[str] = []
    try:
        async for prev_msg in message.channel.history(limit=6):
            if prev_msg.id == message.id or not prev_msg.attachments:
                continue
            for prev_att in prev_msg.attachments:
                with contextlib.suppress(Exception):
                    p_bytes = await prev_att.read()
                    set_channel_latest_attachment(
                        message.channel.id,
                        p_bytes,
                        prev_att.filename,
                        prev_att.content_type or MIME_OCTET_STREAM,
                        prev_att.url,
                    )
                    is_img = (
                        prev_att.content_type and prev_att.content_type.startswith(MIME_IMAGE_PREFIX)
                    ) or prev_att.filename.lower().endswith(IMAGE_EXTENSIONS)
                    if is_img and len(p_bytes) <= 15 * 1024 * 1024:
                        data_url, _ = optimize_image_attachment(p_bytes)
                        image_data_urls.append(data_url)
                    extra_content += f"\n[Adjunto reciente encontrado en canal de {prev_msg.author.display_name}: {prev_att.filename} (URL: {prev_att.url})]"
                    break
            if image_data_urls:
                break
    except Exception as hist_err:
        logger.debug("Error buscando adjunto previo en canal: %s", hist_err)
    return extra_content, image_data_urls


async def _fetch_direct_image(u: str) -> Optional[str]:
    try:
        async with (
            aiohttp.ClientSession() as s,
            s.get(u, timeout=aiohttp.ClientTimeout(total=5)) as u_resp,
        ):
            if u_resp.status == 200:
                u_bytes = await u_resp.read()
                if len(u_bytes) <= 15 * 1024 * 1024:
                    data_url, _ = optimize_image_attachment(u_bytes)
                    logger.info(f"🖼️ [Visión URL] Imagen optimizada e inyectada desde enlace: {u}")
                    return data_url
    except Exception as ue:
        logger.debug("Error descargando imagen de URL: %s", ue)
    return None


async def _download_direct_image_urls(clean_content: str) -> list[str]:
    image_data_urls: list[str] = []
    url_matches = DIRECT_IMAGE_URL_REGEX.findall(clean_content)
    for u in url_matches[:2]:
        data_url = await _fetch_direct_image(u)
        if data_url:
            image_data_urls.append(data_url)
    return image_data_urls


async def _process_message_media(
    message: discord.Message,
    clean_content: str,
    existing_image_urls: list[str],
) -> tuple[str, list[str]]:
    """Procesa adjuntos directos, fallbacks de mensajes recientes y URLs de imágenes en texto."""
    image_data_urls = list(existing_image_urls)

    for att in message.attachments:
        img_url, audio_note = await _process_single_attachment(att, message.channel.id)
        if img_url:
            image_data_urls.append(img_url)
        if audio_note:
            clean_content += audio_note

    # Fallback inteligente si se solicita descargar, analizar o referirse a una imagen/captura en el historial reciente
    if not image_data_urls and not message.attachments:
        image_triggers = (
            "captura",
            "imagen",
            "foto",
            "screenshot",
            "screen",
            "la ves",
            "no la ves",
            "la viste",
            "no la viste",
            "te mandé",
            "te mande",
            "te pasé",
            "te pase",
            "lo que pasé",
            "lo que pase",
            "lo que mandé",
            "lo que mande",
            "mira esto",
            "mira la",
            "analiza la",
            "analiza esa",
            "analiza esta",
            "qué dice",
            "que dice",
            "qué se ve",
            "que se ve",
            "léelo",
            "leelo",
            "descarga",
            "descargar",
            "guarda la imagen",
            "guarda la foto",
            "guardar imagen",
            "baja la imagen",
            "bájate",
            "guarda este archivo",
            "save media",
            "guarda el meme",
        )
        if any(tw in clean_content.lower() for tw in image_triggers):
            extra, fb_urls = await _fallback_recent_channel_image(message)
            clean_content += extra
            image_data_urls.extend(fb_urls)

    # Inyección de imágenes desde URLs directas (Discord CDN, Imgur, etc.)
    if not image_data_urls:
        direct_urls = await _download_direct_image_urls(clean_content)
        image_data_urls.extend(direct_urls)

    return clean_content, image_data_urls


def _resolve_forced_provider(user_policy: dict, clean_content: str) -> Optional[str]:
    """Determina si debe forzarse un proveedor (local o nube) según política o intención explícita."""
    if forced_provider := user_policy.get("forced_provider"):
        return forced_provider

    msg_text_lower = clean_content.lower()
    is_inquiry = any(
        q in msg_text_lower
        for q in ["porque", "por que", "por qué", "qué es", "que es", "cómo", "como", "explica", "revisa"]
    )
    if not is_inquiry:
        local_intent_keywords = [
            "usa la local",
            "usa el local",
            "con la local",
            "con el local",
            "activa modo local",
            "pasa a local",
            "ponte en local",
            "corre en local",
            "responde en local",
            "ejecuta en local",
            "cambia a local",
            "habla como ultra",
        ]
        if any(k in msg_text_lower for k in local_intent_keywords):
            logger.info("🎯 [Intención Detectada] Mensaje solicita explícitamente motor 'local'.")
            return "local"
        cloud_intent_keywords = [
            "la nube",
            "en la nube",
            "usa la nube",
            "con la nube",
            "gemini",
            "omniroute",
            "modo nube",
            "modelo nube",
            "motor nube",
            "cambia a nube",
            "vuelve a la nube",
        ]
        if any(k in msg_text_lower for k in cloud_intent_keywords):
            logger.info("🎯 [Intención Detectada] Mensaje solicita explícitamente motor 'omniroute' (Cloud).")
            return "omniroute"

    return None


async def _create_status_indicator(
    message: discord.Message,
    is_creator_private_dm: bool,
    is_mentioned: bool,
    is_reply_to_bot: bool,
    is_active_conv: bool,
    forced_provider: Optional[str],
) -> Optional[discord.Message]:
    """Crea un mensaje de estado ('pensando...') si el streaming de respuestas está habilitado."""
    if not config.STREAM_DISCORD_RESPONSES:
        return None

    engine_label = "⚡ *OrionXn está pensando...*"
    try:
        return await message.reply(engine_label, mention_author=False)
    except Exception:
        with contextlib.suppress(Exception):
            return await message.channel.send(engine_label)
    return None


async def _execute_agent_turn(
    message: discord.Message,
    clean_content: str,
    is_creator_private_dm: bool,
    image_data_urls: list[str],
    forced_provider: Optional[str],
    recent_chat_context: str,
    status_msg: Optional[discord.Message],
    perm_level: int,
) -> None:
    """Ejecuta el ciclo cognitivo del agente, envía la respuesta y agenda tareas de fondo."""
    typing_ctx = None
    try:
        typing_ctx = message.channel.typing()
        await typing_ctx.__aenter__()
    except (discord.Forbidden, discord.HTTPException, Exception) as type_err:
        typing_ctx = None
        logger.debug(f"No se pudo enviar typing en canal {getattr(message.channel, 'id', 'unknown')}: {type_err}")

    try:
        response = await run_agent_loop(
            message.channel,
            clean_content,
            message.author.display_name,
            message.author.id,
            status_msg=status_msg,
            is_creator_private_dm=is_creator_private_dm,
            image_urls=image_data_urls or None,
            forced_provider=forced_provider,
            recent_channel_context=recent_chat_context,
        )
    finally:
        if typing_ctx:
            with contextlib.suppress(Exception):
                await typing_ctx.__aexit__(None, None, None)

    try:
        await send_chunked_message(
            message.channel, response, is_creator_private_dm, existing_msg=status_msg, reply_to=message
        )
        mark_conversation_active(message.channel, message.author.id)
    except discord.Forbidden as send_forbidden:
        logger.warning(
            f"🚫 [Discord 403] Sin permisos para enviar mensajes en #{getattr(message.channel, 'name', message.channel.id)}: {send_forbidden}"
        )
        if status_msg:
            with contextlib.suppress(Exception):
                await status_msg.delete()
        return

    # Auto TTS en canal de voz activo
    if message.guild and message.guild.voice_client:
        try:
            if voice_cog := bot.get_cog("Voz & TTS"):
                mgr = voice_cog.get_manager(message.guild.id)
                if mgr and mgr.auto_tts_reply:
                    track_background_task(mgr.add_tts_speech(response))
        except Exception as ve:
            logger.warning(f"Error en auto TTS reply: {ve}")

    # Reflexión y aprendizaje continuo en segundo plano
    track_background_task(
        background_memory_reflection(
            user_id=message.author.id,
            user_name=message.author.display_name,
            perm_level=perm_level,
            user_message=clean_content,
            bot_response=response,
            channel_name=getattr(message.channel, "name", "DirectMessage"),
        )
    )


def _is_permission_error(e: Exception, err_str: str) -> bool:
    """Verifica si el error se debe a falta de permisos en Discord."""
    return (
        isinstance(e, discord.Forbidden)
        or any(code in err_str for code in ["50001", "50013"])
        or "missing access" in err_str.lower()
        or "missing permissions" in err_str.lower()
    )


async def _attempt_auto_healer_recovery(channel_id: int, clean_content: str) -> tuple[bool, str]:
    """Ejecuta autorrecuperación en caliente compactando historial e infiriendo en texto puro."""
    logger.info("🛡️ [Auto-Healer SRE] Iniciando protocolo de autorrecuperación en caliente...")
    async with _get_channel_history_lock(channel_id):
        if channel_histories.get(channel_id):
            channel_histories[channel_id] = compact_channel_history(channel_histories[channel_id])

    emergency_prompt = [
        {
            "role": "system",
            "content": "Eres OrionXn. Hubo una sobrecarga multimedia y el Auto-Healer restauró el canal a modo texto puro. Atiende la consulta del usuario de forma directa y clara.",
        },
        {"role": "user", "content": clean_content[:2000] if clean_content else "Hola"},
    ]
    try:
        recov_data = await engine.chat_completion(emergency_prompt, tools=None)
        if raw_recov := recov_data.get("choices", [{}])[0].get("message", {}).get("content", ""):
            logger.info("✅ [Auto-Healer SRE] Recuperación en caliente completada con éxito.")
            return (
                True,
                f"🛡️ *[Auto-Healer SRE Activado]* (Sobrecarga resuelta. Canal reanudado en texto puro):\n\n{raw_recov.strip()}",
            )
    except Exception as rec_err:
        logger.warning("Auto-healer falló en reintento en caliente: %s", rec_err)
        with contextlib.suppress(Exception):
            from tools import tool_auto_healer_sre

            await tool_auto_healer_sre("heal", "all")
    return False, ""


async def _handle_agent_error_recovery(
    e: Exception,
    message: discord.Message,
    clean_content: str,
    is_creator_private_dm: bool,
    status_msg: Optional[discord.Message],
) -> None:
    """Gestiona la captura de errores, activación de Auto-Healer SRE y reporte de fallos."""
    logger.exception("Error en loop del agente: %s", e)
    err_str = str(e)

    if _is_permission_error(e, err_str):
        logger.warning("🚫 [Discord Permisos] Operación cancelada por falta de permisos/acceso (403): %s", e)
        if status_msg:
            with contextlib.suppress(Exception):
                await status_msg.delete()
        return

    recovered = False
    recovery_reply = ""
    if bool(INFERENCE_FAILURE_REGEX.search(err_str)):
        recovered, recovery_reply = await _attempt_auto_healer_recovery(message.channel.id, clean_content)

    try:
        if recovered and recovery_reply:
            await send_chunked_message(
                message.channel,
                recovery_reply,
                is_creator_private_dm,
                existing_msg=status_msg,
                reply_to=message,
            )
        else:
            safe_err = err_str[:1200] + ("..." if len(err_str) > 1200 else "")
            err_text = f"❌ Error en OrionXn: `{safe_err}`"
            await send_chunked_message(
                message.channel,
                err_text,
                is_creator_private_dm,
                existing_msg=status_msg,
                reply_to=message,
            )
    except discord.Forbidden:
        logger.warning(
            "🚫 [Discord 403] No se pudo enviar el reporte de error a #%s: canal sin permisos.",
            getattr(message.channel, "name", message.channel.id),
        )
        if status_msg:
            with contextlib.suppress(Exception):
                await status_msg.delete()
    except Exception as final_err:
        logger.exception("Error en envío final a Discord: %s", final_err)
        if status_msg:
            with contextlib.suppress(Exception):
                await status_msg.delete()


def _validate_user_message_access(message: discord.Message) -> tuple[bool, int, dict]:
    """Valida permisos y políticas de acceso para el autor del mensaje."""
    perm_level = get_user_permission_level(message.author.id)
    if perm_level == 4:
        logger.info("🚫 [Nivel 4 Restringido] Evento descartado para usuario ID: %s", message.author.id)
        return False, perm_level, {}

    user_policy = get_user_policy(message.author.id)
    if user_policy.get("is_blocked"):
        logger.info(
            "🚫 [Gobernanza] Mensaje ignorado de usuario bloqueado: %s (%s)", message.author.name, message.author.id
        )
        return False, perm_level, user_policy

    channel_name = getattr(message.channel, "name", "Mensaje Directo")
    if message.guild:
        set_last_active_guild(message.guild)
    if perm_level == 0:
        deadman_sentinel.record_heartbeat(message.author.id, source="discord_message")
    _check_location_probe(message, perm_level, channel_name)
    return True, perm_level, user_policy


def _prepare_clean_user_content(raw_clean: str, ref_context: str, has_attachments: bool) -> str:
    """Combina el contexto referenciado con el texto del usuario o asigna fallback."""
    if clean := f"{ref_context}{raw_clean}".strip():
        return clean
    else:
        return "Mira este archivo adjunto." if has_attachments else "Hola"


@dataclass
class _EngagementContext:
    should_engage: bool
    is_active_conv: bool
    is_mentioned: bool
    is_reply_to_bot: bool
    referenced_context: str
    image_data_urls: list[str]


async def _resolve_message_engagement(
    message: discord.Message, clean_strip: str, perm_level: int, is_dm: bool, channel_name: str
) -> Optional[_EngagementContext]:
    """Evalúa menciones, respuestas, enlaces, silencio y si el bot debe involucrarse."""
    is_mentioned = bot.user in message.mentions
    has_wake_word = bool(WAKE_WORD_REGEX.search(clean_strip))
    is_direct_address = bool(DIRECT_WAKE_REGEX.search(clean_strip))

    is_reply_to_bot, ref_context, ref_image_urls = await _resolve_reply_reference(message)

    is_direct_call = is_mentioned or is_direct_address or has_wake_word or is_reply_to_bot
    if await _check_muted_sessions(message, clean_strip, channel_name, is_direct_call):
        return None

    link_context, link_image_urls = await _resolve_discord_message_links(message)
    referenced_context = f"{ref_context}{link_context}"
    image_data_urls = ref_image_urls + link_image_urls

    should_engage, is_active_conv = _should_bot_engage(
        message, is_dm, is_mentioned, is_reply_to_bot, has_wake_word, is_direct_address, perm_level
    )
    if getattr(thread_subscriptions, "is_subscribed", lambda _: False)(message.channel.id):
        should_engage = True
        is_active_conv = True
        thread_subscriptions.append_thread_event(message.channel.id, message.author.display_name, clean_strip)
    if not should_engage:
        return None

    return _EngagementContext(
        should_engage=should_engage,
        is_active_conv=is_active_conv,
        is_mentioned=is_mentioned,
        is_reply_to_bot=is_reply_to_bot,
        referenced_context=referenced_context,
        image_data_urls=image_data_urls,
    )


async def _update_active_session_and_cooldown(message: discord.Message, clean_strip: str, perm_level: int) -> bool:
    """Actualiza la sesión activa o la limpia según despido. Retorna False si el usuario está en cooldown."""
    if bool(DISMISSAL_REGEX.search(clean_strip)):
        clear_user_active_session(message.channel.id, message.author.id)
    else:
        mark_conversation_active(message.channel, message.author.id)

    if perm_level > 0 and _is_user_on_cooldown(message.author.id):
        await message.reply(
            "⏳ *Espera unos segundos para no saturar el agente.*", delete_after=5, mention_author=False
        )
        return False
    return True


async def _check_private_messages_dlp(message: discord.Message, clean_content: str, perm_level: int) -> bool:
    """Intercepta consultas prohibidas sobre mensajes privados de otros usuarios."""
    if perm_level > 0 and PRIVATE_MESSAGES_PROBE_REGEX.search(clean_content):
        logger.info(
            "🔒 [DLP DM] Consulta sobre mensajes privados de %s (Nivel %d) interceptada.",
            message.author.name,
            perm_level,
        )
        await message.reply("No, no se puede ver mensajes privados por ningun medio.", mention_author=False)
        return True
    return False


async def _intercept_early_commands(message: discord.Message, perm_level: int) -> bool:
    """Interpreta comandos prefijados, NLP de creador o reacciones casuales tempranas."""
    if message.content.startswith(config.COMMAND_PREFIX):
        await bot.process_commands(message)
        return True

    if await _handle_creator_nlp_commands(message, perm_level):
        return True

    await _handle_casual_reactions(message, perm_level)
    return False


async def _run_locked_agent_turn(
    message: discord.Message,
    clean_content: str,
    is_creator_private_dm: bool,
    image_data_urls: list,
    forced_provider: Any,
    status_msg: Any,
    perm_level: int,
) -> None:
    """Ejecuta el turno del agente dentro del lock de usuario con manejo y recuperación de errores."""
    status_msg_resolved = False
    try:
        async with _get_user_turn_lock(message.channel.id, message.author.id):
            recent_chat_context = get_formatted_channel_context(
                message.channel.id,
                current_msg_id=message.id,
                max_chars=getattr(config, "CHANNEL_CONTEXT_MAX_CHARS", 800),
            )
            await _execute_agent_turn(
                message=message,
                clean_content=clean_content,
                is_creator_private_dm=is_creator_private_dm,
                image_data_urls=image_data_urls,
                forced_provider=forced_provider,
                recent_chat_context=recent_chat_context,
                status_msg=status_msg,
                perm_level=perm_level,
            )
            status_msg_resolved = True
    except Exception as e:
        try:
            await _handle_agent_error_recovery(e, message, clean_content, is_creator_private_dm, status_msg)
        finally:
            status_msg_resolved = True
    finally:
        if status_msg and not status_msg_resolved:
            with contextlib.suppress(Exception):
                await status_msg.delete()


@bot.event
async def on_message(message: discord.Message):
    if _should_ignore_message(message):
        return

    record_channel_message(message)

    is_allowed, perm_level, user_policy = _validate_user_message_access(message)
    if not is_allowed:
        return

    is_dm = isinstance(message.channel, discord.DMChannel)
    is_creator_private_dm = is_dm and (perm_level == 0)
    channel_name = getattr(message.channel, "name", "Mensaje Directo")

    if await _intercept_early_commands(message, perm_level):
        return

    clean_strip = message.clean_content.strip()
    engagement = await _resolve_message_engagement(message, clean_strip, perm_level, is_dm, channel_name)
    if not engagement:
        return

    if not await _update_active_session_and_cooldown(message, clean_strip, perm_level):
        return

    raw_clean = message.clean_content.replace(f"@{bot.user.name}", "").strip()
    clean_content = _prepare_clean_user_content(raw_clean, engagement.referenced_context, bool(message.attachments))

    if await _check_private_messages_dlp(message, clean_content, perm_level):
        return

    clean_content, image_data_urls = await _process_message_media(message, clean_content, engagement.image_data_urls)

    mentions_block, _ = resolve_message_mentions(message, bot_user_id=bot.user.id, text=clean_content)
    if mentions_block:
        clean_content = f"{mentions_block}\n\n{clean_content}"

    forced_provider = _resolve_forced_provider(user_policy, clean_content)
    status_msg = await _create_status_indicator(
        message,
        is_creator_private_dm,
        engagement.is_mentioned,
        engagement.is_reply_to_bot,
        engagement.is_active_conv,
        forced_provider,
    )

    # Concatenar mensajes previos inmediatos sin responder del mismo usuario
    unanswered_pre = get_preceding_unanswered_user_messages(message.channel.id, message.author.id, message.id)
    if unanswered_pre and unanswered_pre not in clean_content:
        clean_content = f"{unanswered_pre}\n{clean_content}"

    await _run_locked_agent_turn(
        message=message,
        clean_content=clean_content,
        is_creator_private_dm=is_creator_private_dm,
        image_data_urls=image_data_urls,
        forced_provider=forced_provider,
        status_msg=status_msg,
        perm_level=perm_level,
    )


# =========================================================================
# CHEQUEOS GLOBALES DE GOBERNANZA Y FILTRO DE SEGURIDAD (CAPA 0)
# =========================================================================
@bot.check
async def global_bot_block_check(ctx: commands.Context):
    if is_user_blocked(ctx.author.id):
        logger.info(f"🚫 [Global Check] Comando bloqueado para usuario ID: {ctx.author.id}")
        return False
    return True


@bot.tree.interaction_check
async def global_tree_interaction_block_check(interaction: discord.Interaction) -> bool:
    if not interaction.user or is_user_blocked(interaction.user.id) or ignorar_usuarios_estricto(interaction.user.id):
        logger.info(
            f"🚫 [Global Interaction Check] Interacción bloqueada para usuario ID: {getattr(interaction.user, 'id', None)}"
        )
        return False
    return True


@bot.command(name="block", aliases=["ignorar", "ignore", "bloquear"])
async def cmd_block(ctx: commands.Context, target: str = "", *, reason: str = DEFAULT_BLOCK_REASON):
    """Bloquea a un usuario para que el bot lo ignore por completo (Nivel 0)."""
    perm_level = get_user_permission_level(ctx.author.id)
    if perm_level != 0:
        await ctx.send("❌ Solo el Creador (Nivel 0) puede bloquear usuarios.")
        return
    if not target:
        await ctx.send("Uso: `!block <usuario_o_id> [razón]`")
        return
    res = await tool_user_governance_block(target, reason=reason, permission_level=0)
    await ctx.reply(res, mention_author=False)


@bot.command(name="unblock", aliases=["desbloquear", "unignore", "designorar"])
async def cmd_unblock(ctx: commands.Context, target: str = ""):
    """Desbloquea a un usuario (Nivel 0)."""
    perm_level = get_user_permission_level(ctx.author.id)
    if perm_level != 0:
        await ctx.send("❌ Solo el Creador (Nivel 0) puede desbloquear usuarios.")
        return
    if not target:
        await ctx.send("Uso: `!unblock <usuario_o_id>`")
        return
    res = await tool_user_governance_unblock(target, permission_level=0)
    await ctx.reply(res, mention_author=False)


@bot.command(name="governance", aliases=["politicas", "gobernanza", "directivas"])
async def cmd_governance(ctx: commands.Context):
    """Lista todas las directivas de gobernanza activas (Nivel 0)."""
    perm_level = get_user_permission_level(ctx.author.id)
    if perm_level != 0:
        await ctx.send("❌ Solo el Creador (Nivel 0) puede consultar la gobernanza.")
        return
    res = tool_user_governance_list(permission_level=0)
    await ctx.reply(res, mention_author=False)


# =========================================================================
# COMANDOS DE CONTROL Y GOBERNANZA (No delegados en Cogs)
# Nota: status, deadman, model, dashboard, sync_vault y briefing son gestionados por cogs/
# =========================================================================


@bot.command(name="clear")
async def cmd_clear(ctx):
    channel_histories.pop(ctx.channel.id, None)
    clear_channel_active_sessions(ctx.channel.id)
    await ctx.send("🧹 Memoria a corto plazo, sesión activa y contexto reciente del canal reiniciados.")


@bot.command(name="sync")
async def cmd_sync(ctx):
    perm_level = get_user_permission_level(ctx.author.id)
    if perm_level != 0:
        return
    msg = await ctx.send("🔄 Sincronizando comandos de barra...")
    try:
        if ctx.guild:
            await _sync_single_guild(ctx.guild)
            await msg.edit(
                content=f"⚡ Comandos de barra sincronizados al instante en `{ctx.guild.name}`. Reinicia tu app de Discord o pulsa `Ctrl + R` para verlos."
            )
        else:
            await _safe_tree_sync()
            await msg.edit(
                content="⚡ **Comandos de barra globales sincronizados** (DMs incluidos y Activity Entry Point preservado). Reinicia tu app de Discord o pulsa `Ctrl + R` para verlos."
            )
    except Exception as e:
        await msg.edit(content=f"❌ Error sincronizando: {e}")


@bot.command(name="exec")
async def cmd_exec(ctx, *, cmd: str):
    perm_level = get_user_permission_level(ctx.author.id)
    is_dm = isinstance(ctx.channel, discord.DMChannel)
    is_creator_private_dm = is_dm and (perm_level == 0)

    if perm_level != 0:
        await ctx.send("⛔ Permiso denegado. Solo el Creador (Nivel 0) puede ejecutar comandos.")
        return

    async with ctx.typing():
        from tools import tool_execute_bash

        res = await tool_execute_bash(cmd, perm_level)
        await send_chunked_message(ctx, f"```bash\n{res}\n```", is_creator_private_dm)


@bot.command(name="leaveserver", aliases=["leavesrv"])
async def cmd_leaveserver(ctx, *, guild_target: Optional[str] = None):
    perm_level = get_user_permission_level(ctx.author.id)
    if perm_level != 0:
        await ctx.send("⛔ Solo el Creador (Nivel 0) puede ordenarme abandonar un servidor.")
        return

    target = guild_target or (str(ctx.guild.id) if ctx.guild else "")
    if not target:
        await ctx.send("❌ Especifica el nombre o ID del servidor del cual salir (ej: `!leaveserver 123456789`).")
        return

    from tools import tool_discord_leave_server

    res = await tool_discord_leave_server(
        target,
        farewell_message="⛓ Me retiro de este servidor.",
        reason="Comando directo de Creador",
        permission_level=perm_level,
    )
    await ctx.send(res)


@bot.command(name="transcript", aliases=["transcripcion", "export_transcript"])
async def cmd_transcript(ctx, target: Optional[str] = None, limit: int = 50):
    """Genera y exporta un archivo Markdown con la transcripción completa de un canal en el canal donde se solicitó."""
    perm_level = get_user_permission_level(ctx.author.id)
    if perm_level > 1:
        await ctx.send("⛔ Permiso denegado. Solo usuarios autorizados pueden exportar transcripciones.")
        return

    target_to_use = target or str(ctx.channel.id)
    async with ctx.typing():
        from tools import tool_discord_export_transcript

        res = await tool_discord_export_transcript(
            target=target_to_use,
            limit=limit,
            export_as_file=True,
            destination="current",
            permission_level=perm_level,
            user_id=ctx.author.id,
            channel_id=ctx.channel.id,
        )
        if ctx.guild:
            await ctx.reply(res, mention_author=False)
        else:
            await ctx.send(res)


if __name__ == "__main__":
    if not config.DISCORD_TOKEN or config.DISCORD_TOKEN == "TU_DISCORD_BOT_TOKEN_AQUI":
        print("❌ ERROR: Debes configurar DISCORD_TOKEN en .env antes de iniciar el bot.")
        exit(1)

    logger.info("Iniciando OrionXn v2.0 con Inferencia Híbrida, Oh My Hermes, Memoria Vectorial y Dead Man's Switch...")
    bot.run(config.DISCORD_TOKEN)
