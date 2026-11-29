"""
emoji_manager.py — Sistema Centralizado de Gestión, Parseo y Renderizado de Emojis para OrionXn
===============================================================================================
Diseñado y optimizado para OrionXn (AGY-IDE / Backend).
Proporciona:
  1. Resolución inteligente de emojis para reacciones (Unicode, shortcodes multilingües, custom emojis por nombre/ID/tag).
  2. Parseo y renderizado de :nombre: a tags nativos (<:nombre:id> / <a:nombre:id>) en texto de respuestas.
  3. Cacheo dinámico de emojis por servidor (guild.emojis) con invalidación periódica.
  4. Sanitización de emojis y tags para síntesis de voz (EdgeTTS).
  5. Chunking y división segura de mensajes UTF-8 para prevenir partición de caracteres multibyte o ZWJ.
"""

import logging
import re
import time
from typing import Any, Dict, List, Optional, Union

import discord

logger = logging.getLogger("orionXn.emoji_manager")

# =========================================================================
# DICCIONARIO COMPLETO DE SHORTCODES Y ALIASES (ESPAÑOL / INGLÉS -> UNICODE)
# =========================================================================
UNICODE_EMOJI_MAP: Dict[str, str] = {
    # Emociones y Caras
    "skull": "💀",
    "calavera": "💀",
    "muerto": "💀",
    "joy": "😂",
    "risa": "😂",
    "llanto_risa": "😂",
    "llorando_risa": "😂",
    "rofl": "🤣",
    "carcajada": "🤣",
    "suelo_risa": "🤣",
    "sob": "😭",
    "llanto": "😭",
    "llorar": "😭",
    "sad": "😭",
    "triste": "😭",
    "smile": "😄",
    "sonrisa": "😄",
    "feliz": "😄",
    "grin": "😁",
    "sonrisota": "😁",
    "sweat_smile": "😅",
    "sudor": "😅",
    "nervioso": "😅",
    "laughing": "😆",
    "jaja": "😆",
    "wink": "😉",
    "guino": "😉",
    "guiño": "😉",
    "blush": "😊",
    "sonrojo": "😊",
    "innocent": "😇",
    "angel": "😇",
    "ángel": "😇",
    "yum": "😋",
    "rico": "😋",
    "delicioso": "😋",
    "sunglasses": "😎",
    "gafas": "😎",
    "cool": "😎",
    "lentes": "😎",
    "heart_eyes": "😍",
    "enamorado": "😍",
    "ojos_corazon": "😍",
    "kissing_heart": "😘",
    "beso": "😘",
    "thinking": "🤔",
    "pensando": "🤔",
    "duda": "🤔",
    "neutral_face": "😐",
    "neutral": "😐",
    "serio": "😐",
    "expressionless": "😑",
    "sinexpresion": "😑",
    "smirk": "😏",
    "picaro": "😏",
    "pícaro": "😏",
    "unamused": "😒",
    "disgusto": "😒",
    "rolling_eyes": "🙄",
    "ojos_arriba": "🙄",
    "grimacing": "😬",
    "mueca": "😬",
    "relieved": "😌",
    "alivio": "😌",
    "pensive": "😔",
    "pensativo": "😔",
    "sleepy": "😪",
    "sueño": "😪",
    "sleeping": "😴",
    "durmiendo": "😴",
    "dormido": "😴",
    "mask": "😷",
    "mascarilla": "😷",
    "nerd": "🤓",
    "noob": "🤓",
    "geek": "🤓",
    "dizzy_face": "😵",
    "mareado": "😵",
    "exploding_head": "🤯",
    "mente_explotada": "🤯",
    "mindblown": "🤯",
    "boom_head": "🤯",
    "partying_face": "🥳",
    "fiesta_cara": "🥳",
    "cumpleanos": "🥳",
    "pleading_face": "🥺",
    "porfa": "🥺",
    "ojitos": "🥺",
    "salute": "🫡",
    "saludo_militar": "🫡",
    "respeto": "🫡",
    "melting_face": "🫠",
    "derritiendose": "🫠",
    "shush": "🤫",
    "shushing_face": "🤫",
    "silencio": "🤫",
    "callado": "🤫",
    "clown": "🤡",
    "payaso": "🤡",
    "ghost": "👻",
    "fantasma": "👻",
    "alien": "👽",
    "extraterrestre": "👽",
    "robot": "🤖",
    "bot": "🤖",
    "poop": "💩",
    "caca": "💩",
    "mierda": "💩",
    # Gestos y Manos
    "thumbsup": "👍",
    "+1": "👍",
    "like": "👍",
    "pulgar_arriba": "👍",
    "bueno": "👍",
    "aprobado": "👍",
    "thumbsdown": "👎",
    "-1": "👎",
    "dislike": "👎",
    "pulgar_abajo": "👎",
    "malo": "👎",
    "clap": "👏",
    "aplauso": "👏",
    "aplausos": "👏",
    "pray": "🙏",
    "rezar": "🙏",
    "oracion": "🙏",
    "gracias": "🙏",
    "amen": "🙏",
    "plegaria": "🙏",
    "wave": "👋",
    "saludo": "👋",
    "hola": "👋",
    "chao": "👋",
    "adios": "👋",
    "raised_hands": "🙌",
    "manos_arriba": "🙌",
    "alabanza": "🙌",
    "muscle": "💪",
    "fuerza": "💪",
    "brazo": "💪",
    "point_up": "☝️",
    "arriba": "☝️",
    "point_down": "👇",
    "abajo": "👇",
    "point_left": "👈",
    "izquierda": "👈",
    "point_right": "👉",
    "derecha": "👉",
    "eyes": "👀",
    "ojos": "👀",
    "mirando": "👀",
    "ojo": "👀",
    "eye": "👁️",
    "brain": "🧠",
    "cerebro": "🧠",
    "mente": "🧠",
    "punch": "👊",
    "punetazo": "👊",
    "puño": "👊",
    "fist": "✊",
    "v": "✌️",
    "paz": "✌️",
    "victoria": "✌️",
    "handshake": "🤝",
    "trato": "🤝",
    "apreton": "🤝",
    # Corazones y Sentimientos
    "heart": "❤️",
    "red_heart": "❤️",
    "corazon": "❤️",
    "corazon_rojo": "❤️",
    "amor": "❤️",
    "purple_heart": "💜",
    "corazon_morado": "💜",
    "orion_heart": "💜",
    "black_heart": "🖤",
    "corazon_negro": "🖤",
    "white_heart": "🤍",
    "corazon_blanco": "🤍",
    "blue_heart": "💙",
    "corazon_azul": "💙",
    "green_heart": "💚",
    "corazon_verde": "💚",
    "yellow_heart": "💛",
    "corazon_amarillo": "💛",
    "broken_heart": "💔",
    "corazon_roto": "💔",
    "sparkling_heart": "💖",
    "corazon_brillante": "💖",
    "fire": "🔥",
    "fuego": "🔥",
    "lit": "🔥",
    "candela": "🔥",
    "llamas": "🔥",
    "star": "⭐",
    "estrella": "⭐",
    "star2": "🌟",
    "estrella_brillante": "🌟",
    "sparkles": "✨",
    "brillos": "✨",
    "destellos": "✨",
    "magia": "✨",
    "boom": "💥",
    "explosion": "💥",
    "colision": "💥",
    "100": "💯",
    "cien": "💯",
    "perfecto": "💯",
    "anger": "💢",
    "enojo": "💢",
    "sweat_drops": "💦",
    "gotas": "💦",
    "dash": "💨",
    "humo": "💨",
    "rapido": "💨",
    "hole": "🕳️",
    "agujero": "🕳️",
    # Símbolos, Estados y Verificaciones
    "white_check_mark": "✅",
    "check": "✅",
    "visto": "✅",
    "listo": "✅",
    "correcto": "✅",
    "ok": "✅",
    "heavy_check_mark": "✔️",
    "x": "❌",
    "cross": "❌",
    "cruz": "❌",
    "error": "❌",
    "mal": "❌",
    "cancelado": "❌",
    "warning": "⚠️",
    "alerta": "⚠️",
    "aviso": "⚠️",
    "peligro": "⚠️",
    "no_entry": "⛔",
    "prohibido": "⛔",
    "octagonal_sign": "🛑",
    "stop": "🛑",
    "alto": "🛑",
    "question": "❓",
    "pregunta": "❓",
    "duda_signo": "❓",
    "exclamation": "❗",
    "exclamacion": "❗",
    "atencion": "❗",
    "grey_question": "❔",
    "grey_exclamation": "❕",
    "zzz": "💤",
    "durmiendo_simbolo": "💤",
    "speech_balloon": "💬",
    "mensaje": "💬",
    "chat": "💬",
    "thought_balloon": "💭",
    "pensamiento": "💭",
    # Objetos, Herramientas y Miscelánea
    "rocket": "🚀",
    "cohete": "🚀",
    "despegue": "🚀",
    "tada": "🎉",
    "fiesta": "🎉",
    "celebracion": "🎉",
    "confetti_ball": "🎊",
    "confeti": "🎊",
    "crystal_ball": "🔮",
    "bola_cristal": "🔮",
    "futuro": "🔮",
    "satellite": "🛰️",
    "satelite": "🛰️",
    "orbita": "🛰️",
    "tv": "📺",
    "television": "📺",
    "tele": "📺",
    "camera": "📷",
    "camara": "📷",
    "foto": "📷",
    "microphone": "🎤",
    "microfono": "🎤",
    "micro": "🎤",
    "headphones": "🎧",
    "auriculares": "🎧",
    "cascos": "🎧",
    "musical_note": "🎵",
    "nota_musical": "🎵",
    "notes": "🎶",
    "musica": "🎶",
    "bell": "🔔",
    "campana": "🔔",
    "notificacion": "🔔",
    "link": "🔗",
    "enlace": "🔗",
    "lock": "🔒",
    "candado": "🔒",
    "cerrado": "🔒",
    "unlock": "🔓",
    "abierto": "🔓",
    "key": "🔑",
    "llave": "🔑",
    "hammer": "🔨",
    "martillo": "🔨",
    "gear": "⚙️",
    "engranaje": "⚙️",
    "ajustes": "⚙️",
    "config": "⚙️",
    "shield": "🛡️",
    "escudo": "🛡️",
    "defensa": "🛡️",
    "gem": "💎",
    "diamante": "💎",
    "moneybag": "💰",
    "dinero": "💰",
    "bolsa_dinero": "💰",
    "gift": "🎁",
    "regalo": "🎁",
    "trophy": "🏆",
    "trofeo": "🏆",
    "ganador": "🏆",
    "crown": "👑",
    "corona": "👑",
    "rey": "👑",
    "zap": "⚡",
    "rayo": "⚡",
    "energia": "⚡",
    "rainbow": "🌈",
    "arcoiris": "🌈",
    "coffee": "☕",
    "cafe": "☕",
    "tea": "🍵",
    "te": "🍵",
    "beer": "🍺",
    "cerveza": "🍺",
    "pizza": "🍕",
    "popcorn": "🍿",
    "palomitas": "🍿",
    "trash": "🗑️",
    "basura": "🗑️",
    "papelera": "🗑️",
    "memo": "📝",
    "nota": "📝",
    "lapiz": "📝",
    "pin": "📌",
    "fijar": "📌",
}

# Regex para detección de custom emojis en formatos Discord
DISCORD_CUSTOM_EMOJI_REGEX = re.compile(r"<(a?):([a-zA-Z0-9_]{2,32}):(\d{15,22})>")
RAW_CUSTOM_EMOJI_REGEX = re.compile(r"^(a?):?([a-zA-Z0-9_]{2,32}):(\d{15,22})$")
SHORTCODE_REGEX = re.compile(r":([a-zA-Z0-9_\-+]{2,32}):")


class EmojiManager:
    """
    Gestor dinámico de emojis para el bot OrionXn.
    Mantiene caché por servidor (guild) y optimiza el parseo y renderizado.
    """

    def __init__(self, bot: Optional[discord.Client] = None):
        self.bot = bot
        self._guild_cache: Dict[int, Dict[str, Any]] = {}
        self._cache_ttl = 180.0  # 3 minutos de TTL
        self._last_active_guild: Optional[discord.Guild] = None

    def set_bot(self, bot: discord.Client) -> None:
        self.bot = bot
        self.invalidate_all()

    def set_last_active_guild(self, guild: Optional[discord.Guild]) -> None:
        if guild:
            self._last_active_guild = guild

    def invalidate_all(self) -> None:
        self._guild_cache.clear()

    def invalidate_guild(self, guild_id: int) -> None:
        self._guild_cache.pop(guild_id, None)

    def _get_or_build_guild_cache(self, guild: discord.Guild) -> Dict[str, Any]:
        now = time.time()
        cached = self._guild_cache.get(guild.id)
        if cached and (now - cached.get("cached_at", 0)) < self._cache_ttl:
            return cached

        by_name: Dict[str, discord.Emoji] = {}
        by_id: Dict[int, discord.Emoji] = {}
        emoji_list: List[Dict[str, Any]] = []

        try:
            for em in guild.emojis:
                # Emojis gestionados por integración externa (Twitch sub emotes) no pueden ser renderizados
                # por bots en mensajes de Discord sin suscripción activa, degradándose a texto crudo.
                if getattr(em, "managed", False):
                    continue
                if not getattr(em, "available", True):
                    continue

                by_name[em.name.lower()] = em
                by_id[em.id] = em
                emoji_list.append(
                    {
                        "id": em.id,
                        "name": em.name,
                        "animated": em.animated,
                        "tag": f"<a:{em.name}:{em.id}>" if em.animated else f"<:{em.name}:{em.id}>",
                        "url": str(em.url) if hasattr(em, "url") else f"https://cdn.discordapp.com/emojis/{em.id}.png",
                    }
                )
        except Exception as e:
            logger.debug(f"Error extrayendo emojis de guild {guild.id}: {e}")

        cached_data = {
            "cached_at": now,
            "by_name": by_name,
            "by_id": by_id,
            "emojis": emoji_list,
            "guild_id": guild.id,
            "guild_name": guild.name,
        }
        self._guild_cache[guild.id] = cached_data
        return cached_data

    def find_custom_emoji(
        self, identifier: Union[str, int], guild: Optional[discord.Guild] = None
    ) -> Optional[discord.Emoji]:
        """
        Busca un emoji personalizado de Discord por ID o nombre.
        Primero intenta en el guild proporcionado, luego en _last_active_guild,
        y finalmente en todos los guilds donde el bot esté presente.
        """
        # 1. Si es numérico (ID)
        if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
            em_id = int(identifier)
            if self.bot:
                em = self.bot.get_emoji(em_id)
                if em:
                    return em
            if guild:
                cache = self._get_or_build_guild_cache(guild)
                if em_id in cache["by_id"]:
                    return cache["by_id"][em_id]

        # 2. Búsqueda por nombre
        clean_name = str(identifier).strip(": ").lower()

        # Generar nombres candidatos alternativos (des-alias para Twitch subs integration)
        candidate_names = [clean_name]
        if clean_name.startswith("killup1"):
            candidate_names.append("killu" + clean_name[7:])
            candidate_names.append(clean_name[7:])
        elif clean_name.startswith("ultrax"):
            candidate_names.append("ultra" + clean_name[6:])
            candidate_names.append(clean_name[6:])

        # A. En el guild objetivo
        target_guilds: List[discord.Guild] = []
        if guild:
            target_guilds.append(guild)
        if self._last_active_guild and self._last_active_guild not in target_guilds:
            target_guilds.append(self._last_active_guild)

        for cand in candidate_names:
            for g in target_guilds:
                cache = self._get_or_build_guild_cache(g)
                if cand in cache["by_name"]:
                    return cache["by_name"][cand]

            # B. En todos los guilds del bot
            if self.bot and hasattr(self.bot, "guilds"):
                for g in self.bot.guilds:
                    if g in target_guilds:
                        continue
                    cache = self._get_or_build_guild_cache(g)
                    if cand in cache["by_name"]:
                        return cache["by_name"][cand]

        return None

    def resolve_emoji_for_reaction(
        self, emoji_input: Any, guild: Optional[discord.Guild] = None
    ) -> Union[discord.Emoji, discord.PartialEmoji, str]:
        """
        Resuelve cualquier entrada de emoji a un objeto compatible con target_msg.add_reaction():
          - Objeto discord.Emoji (custom del bot/servidor)
          - Objeto discord.PartialEmoji (custom externo o especificado por ID)
          - Cadena Unicode pura (e.g. '💀', '🔥', '👍')
        """
        if isinstance(emoji_input, discord.Emoji | discord.PartialEmoji):
            return emoji_input

        if not emoji_input:
            return "👍"

        raw_str = str(emoji_input).strip()

        # 1. Formato Discord Custom completo: <:nombre:id> o <a:nombre:id>
        match_custom = DISCORD_CUSTOM_EMOJI_REGEX.match(raw_str)
        if match_custom:
            is_anim = match_custom.group(1) == "a"
            name = match_custom.group(2)
            em_id = int(match_custom.group(3))
            found_em = self.find_custom_emoji(em_id, guild)
            if found_em:
                return found_em
            return discord.PartialEmoji(name=name, id=em_id, animated=is_anim)

        # 2. Formato raw name:id o a:name:id
        match_raw = RAW_CUSTOM_EMOJI_REGEX.match(raw_str)
        if match_raw:
            is_anim = match_raw.group(1) == "a"
            name = match_raw.group(2)
            em_id = int(match_raw.group(3))
            found_em = self.find_custom_emoji(em_id, guild)
            if found_em:
                return found_em
            return discord.PartialEmoji(name=name, id=em_id, animated=is_anim)

        # 3. ID numérico directo (17-20 dígitos)
        if raw_str.isdigit() and len(raw_str) >= 15:
            em_id = int(raw_str)
            found_em = self.find_custom_emoji(em_id, guild)
            if found_em:
                return found_em
            return discord.PartialEmoji(name="emoji", id=em_id, animated=False)

        # 4. Normalizar nombre (quitar dos puntos iniciales/finales)
        normalized_name = raw_str.lower().strip()
        if normalized_name.startswith(":") and normalized_name.endswith(":") and len(normalized_name) > 2:
            normalized_name = normalized_name[1:-1]

        # 5. Búsqueda en custom emojis de servidores
        custom_match = self.find_custom_emoji(normalized_name, guild)
        if custom_match:
            return custom_match

        # 6. Búsqueda en mapa de shortcodes Unicode y aliases
        if normalized_name in UNICODE_EMOJI_MAP:
            return UNICODE_EMOJI_MAP[normalized_name]

        # 7. Si ya es un carácter Unicode directo
        if not raw_str.isascii() or any(ord(c) > 127 for c in raw_str):
            return raw_str

        # 8. Fallback a Unicode estándar si coincide parcialmente
        for key, val in UNICODE_EMOJI_MAP.items():
            if normalized_name in key or key in normalized_name:
                return val

        # 9. Retorno seguro final
        return raw_str

    def resolve_discord_emojis_in_text(self, text: str, guild: Optional[discord.Guild] = None) -> str:
        """
        Analiza el texto de respuesta del bot y convierte cualquier shortcode :nombre_custom:
        en el tag nativo de Discord (<:nombre:id> o <a:nombre:id>) de los emojis personalizados
        disponibles en el servidor o servidores del bot.
        """
        if not text or ":" not in text:
            return text

        protected_regions: List[str] = []

        def _stash(match):
            token = f"__ORION_EMOJI_PROTECTED_{len(protected_regions)}__"
            protected_regions.append(match.group(0))
            return token

        # Proteger bloques de código ```
        stashed_text = re.sub(r"```[\s\S]*?```", _stash, text)
        # Proteger código en línea `
        stashed_text = re.sub(r"`[^`\n]+`", _stash, stashed_text)
        # Proteger URLs
        stashed_text = re.sub(r"https?://\S+", _stash, stashed_text)
        # Proteger emojis ya formateados de Discord
        stashed_text = DISCORD_CUSTOM_EMOJI_REGEX.sub(_stash, stashed_text)
        # Proteger menciones de Discord
        stashed_text = re.sub(r"<[@#][!&]?\d+>", _stash, stashed_text)

        # Reemplazo de :nombre: por tag de emoji custom
        def _replace_shortcode(match):
            short_name = match.group(1).lower()
            custom_em = self.find_custom_emoji(short_name, guild)
            if custom_em:
                prefix = "a" if custom_em.animated else ""
                return f"<{prefix}:{custom_em.name}:{custom_em.id}>"
            return match.group(0)

        processed_text = SHORTCODE_REGEX.sub(_replace_shortcode, stashed_text)

        # Restaurar regiones protegidas
        for i, original in enumerate(protected_regions):
            processed_text = processed_text.replace(f"__ORION_EMOJI_PROTECTED_{i}__", original)

        return processed_text

    def get_server_emojis_summary(
        self,
        guild: Optional[discord.Guild] = None,
        max_emojis_per_guild: int = 25,
        max_total_emojis: int = 60,
    ) -> str:
        """
        Genera una lista resumida y compacta de los custom emojis disponibles en los servidores del bot
        (priorizando el servidor actual, el Santuario de Nero y La Pecera de Killu) para inyectar en el contexto de la IA.
        """
        target_guilds: List[discord.Guild] = []
        if guild:
            target_guilds.append(guild)
        if self._last_active_guild and self._last_active_guild not in target_guilds:
            target_guilds.append(self._last_active_guild)

        if self.bot and hasattr(self.bot, "guilds"):
            for g in self.bot.guilds:
                if g not in target_guilds:
                    target_guilds.append(g)

        if not target_guilds:
            return ""

        guild_blocks: List[str] = []
        total_collected = 0

        for g in target_guilds:
            if total_collected >= max_total_emojis:
                break
            cache = self._get_or_build_guild_cache(g)
            emojis = cache.get("emojis", [])
            if not emojis:
                continue

            available_slots = min(max_emojis_per_guild, max_total_emojis - total_collected)
            selected = emojis[:available_slots]
            formatted = [f":{e['name']}:" for e in selected]
            total_collected += len(selected)

            g_name = getattr(g, "name", "Servidor")
            guild_blocks.append(f"• {g_name}: {', '.join(formatted)}")

        if not guild_blocks:
            return ""

        summary_text = "\n".join(guild_blocks)
        return (
            f"[😀 EMOTES PERSONALIZADOS DISPONIBLES EN TUS SERVIDORES (Escríbelos como :nombre: para usarlos)]:\n"
            f"{summary_text}\n"
            f"(DIRECTIVA DE EMOTES: Tienes acceso a los emotes de tus servidores principales. Úsalos de forma natural y cómplice escribiendo :nombre: en tus mensajes cotidianos)."
        )

    def list_guild_emojis_formatted(self, guild_or_target: Optional[Union[discord.Guild, str]] = None) -> str:
        """
        Genera un reporte detallado en Markdown de los emojis disponibles
        para la herramienta discord_list_emojis.
        """
        target_guild: Optional[discord.Guild] = None

        if isinstance(guild_or_target, discord.Guild):
            target_guild = guild_or_target
        elif isinstance(guild_or_target, str) and guild_or_target.strip():
            clean = guild_or_target.strip().lower()
            if self.bot:
                if clean.isdigit():
                    target_guild = self.bot.get_guild(int(clean))
                if not target_guild:
                    for g in self.bot.guilds:
                        if clean in g.name.lower() or str(g.id) == clean:
                            target_guild = g
                            break

        if not target_guild:
            target_guild = self._last_active_guild or (self.bot.guilds[0] if self.bot and self.bot.guilds else None)

        if not target_guild:
            return "❌ No se encontró ningún servidor activo para listar emojis."

        cache = self._get_or_build_guild_cache(target_guild)
        emojis = cache.get("emojis", [])

        if not emojis:
            return f"ℹ️ El servidor **{target_guild.name}** (`{target_guild.id}`) no tiene emojis personalizados registrados."

        static_emojis = [e for e in emojis if not e.get("animated")]
        anim_emojis = [e for e in emojis if e.get("animated")]

        lines = [
            f"### 😀 Emojis Personalizados de **{target_guild.name}** (`{target_guild.id}`)",
            f"Total: **{len(emojis)}** (Estáticos: {len(static_emojis)} | Animados: {len(anim_emojis)})\n",
        ]

        if static_emojis:
            lines.append("**Estáticos:**")
            sample_static = [f"{e['tag']} `:{e['name']}:`" for e in static_emojis[:25]]
            lines.append(" • " + "  ".join(sample_static))
            if len(static_emojis) > 25:
                lines.append(f"*(y {len(static_emojis) - 25} estáticos adicionales)*")

        if anim_emojis:
            lines.append("\n**Animados:**")
            sample_anim = [f"{e['tag']} `:{e['name']}:`" for e in anim_emojis[:25]]
            lines.append(" • " + "  ".join(sample_anim))
            if len(anim_emojis) > 25:
                lines.append(f"*(y {len(anim_emojis) - 25} animados adicionales)*")

        lines.append(
            "\n💡 *Consejo:* Para usar un emote en tus mensajes, escribe `:<nombre>:` o usa `discord_add_reaction` con el nombre del emote."
        )
        return "\n".join(lines)


# =========================================================================
# FUNCIONES AUXILIARES GLOBALES (INTEGRACIÓN TRANSPARENTE)
# =========================================================================
_GLOBAL_EMOJI_MANAGER = EmojiManager()


def setup_emoji_manager(bot: discord.Client) -> EmojiManager:
    _GLOBAL_EMOJI_MANAGER.set_bot(bot)
    return _GLOBAL_EMOJI_MANAGER


def resolve_emoji(
    emoji_input: Any, guild: Optional[discord.Guild] = None
) -> Union[discord.Emoji, discord.PartialEmoji, str]:
    return _GLOBAL_EMOJI_MANAGER.resolve_emoji_for_reaction(emoji_input, guild)


def resolve_discord_emojis(text: str, guild: Optional[discord.Guild] = None) -> str:
    return _GLOBAL_EMOJI_MANAGER.resolve_discord_emojis_in_text(text, guild)


def get_guild_emojis_summary(
    guild: Optional[discord.Guild] = None,
    max_emojis_per_guild: int = 25,
    max_total_emojis: int = 60,
) -> str:
    return _GLOBAL_EMOJI_MANAGER.get_server_emojis_summary(guild, max_emojis_per_guild, max_total_emojis)


def clean_emojis_for_tts(text: str) -> str:
    """
    Elimina tags de custom emojis de Discord (<:name:id> / <a:name:id>)
    y shortcodes para que los sintetizadores de voz (EdgeTTS)
    no lean sintaxis cruda ni distorsionen la pronunciación.
    """
    if not text:
        return ""
    cleaned = DISCORD_CUSTOM_EMOJI_REGEX.sub("", text)
    cleaned = re.sub(r"<[@#][!&]?\d+>", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned
