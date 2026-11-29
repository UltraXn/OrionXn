import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, List, Optional

import aiohttp

logger = logging.getLogger("orionXn.twitch.irc")

TWITCH_WS_URL = "wss://irc-ws.chat.twitch.tv:443"


@dataclass
class TwitchIRCMessage:
    raw: str
    command: str
    params: List[str]
    prefix: str = ""
    user: str = ""
    channel: str = ""
    text: str = ""
    tags: Dict[str, str] = field(default_factory=dict)

    def is_mention(self, target: str) -> bool:
        """Determina si el mensaje contiene una mención directa o alusión al objetivo."""
        t_clean = target.lower().lstrip("@")
        msg_clean = self.text.lower()
        return f"@{t_clean}" in msg_clean or t_clean in msg_clean


def parse_irc_message(raw_line: str) -> Optional[TwitchIRCMessage]:
    """Parsea una línea de texto del protocolo IRC de Twitch."""
    line = raw_line.strip()
    if not line:
        return None

    raw = line
    tags: Dict[str, str] = {}
    prefix = ""

    # 1. Parsear tags de IRC (@badge-info=...;...)
    if line.startswith("@"):
        parts = line.split(" ", 1)
        tag_str = parts[0][1:]
        line = parts[1] if len(parts) > 1 else ""
        for item in tag_str.split(";"):
            if "=" in item:
                k, v = item.split("=", 1)
                tags[k] = v

    # 2. Parsear prefijo (:usuario!usuario@usuario.tmi.twitch.tv)
    if line.startswith(":"):
        parts = line.split(" ", 1)
        prefix = parts[0][1:]
        line = parts[1] if len(parts) > 1 else ""

    # 3. Separar trailing content (:texto final)
    trailing = ""
    if " :" in line:
        line, trailing = line.split(" :", 1)
    elif line.startswith(":"):
        trailing = line[1:]
        line = ""

    tokens = [t for t in line.split(" ") if t]
    if not tokens and not trailing:
        return None

    command = tokens[0] if tokens else ""
    params = tokens[1:] if len(tokens) > 1 else []
    if trailing:
        params.append(trailing)

    user = ""
    if prefix:
        user = prefix.split("!", 1)[0]
    elif tags.get("display-name"):
        user = tags["display-name"].lower()

    channel = ""
    text = ""
    if command == "PRIVMSG":
        channel = params[0] if params else ""
        text = params[1] if len(params) > 1 else trailing
    elif trailing:
        text = trailing

    return TwitchIRCMessage(
        raw=raw,
        command=command,
        params=params,
        prefix=prefix,
        user=user,
        channel=channel,
        text=text,
        tags=tags,
    )


class TwitchIRCClient:
    """
    Cliente WebSocket IRC para interactuar con Twitch Chat.
    Soporta reconexión automática, heartbeat PING/PONG y rate-limiting de salida.
    """

    def __init__(
        self,
        auth_manager,
        bot_username: str,
        channel: str,
        on_message_callback: Optional[Callable[[TwitchIRCMessage], Awaitable[None]]] = None,
    ):
        self.auth_manager = auth_manager
        self.bot_username = bot_username.lower().lstrip("@")
        self.channel = f"#{channel.lower().lstrip('#')}"
        self.on_message_callback = on_message_callback
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._session: Optional[aiohttp.ClientSession] = None
        self._running = False
        self._send_lock = asyncio.Lock()
        self._last_send_time = 0.0
        self._rate_limit_interval = 1.5  # Mínimo 1.5s entre mensajes salientes

    async def _process_raw_line(self, ws: aiohttp.ClientWebSocketResponse, raw: str) -> None:
        """Procesa una línea entrante de IRC y responde a PINGs o despacha callbacks."""
        line = raw.strip()
        if not line:
            return

        if line.startswith("PING"):
            pong_arg = line.split(" ", 1)[1] if " " in line else ":tmi.twitch.tv"
            await ws.send_str(f"PONG {pong_arg}\r\n")
            logger.debug("🏓 [Twitch IRC] PING respondido con PONG.")
            return

        msg = parse_irc_message(line)
        if not msg:
            return

        if msg.command == "PRIVMSG" and self.on_message_callback:
            try:
                await self.on_message_callback(msg)
            except Exception as e:
                logger.error(f"Error en on_message_callback de Twitch: {e}", exc_info=True)

    async def send_message(self, text: str) -> None:
        """Envía un mensaje de chat respetando el rate-limit de Twitch."""
        if not text or not self._ws:
            return
        if getattr(self._ws, "closed", False) is True:
            return

        clean_text = text.replace("\r", " ").replace("\n", " ").strip()
        if not clean_text:
            return

        # Twitch corta mensajes a 500 caracteres
        if len(clean_text) > 480:
            clean_text = clean_text[:477] + "..."

        async with self._send_lock:
            elapsed = time.time() - self._last_send_time
            if elapsed < self._rate_limit_interval:
                await asyncio.sleep(self._rate_limit_interval - elapsed)

            payload = f"PRIVMSG {self.channel} :{clean_text}\r\n"
            await self._ws.send_str(payload)
            self._last_send_time = time.time()
            logger.info(f"💬 [Twitch IRC Out] ({self.channel}): {clean_text}")

    async def start(self) -> None:
        """Inicia el bucle de conexión y escucha WebSocket de Twitch IRC."""
        self._running = True
        backoff = 2.0

        while self._running:
            try:
                token = await self.auth_manager.get_valid_token()
                logger.info(f"🔌 [Twitch IRC] Conectando a {TWITCH_WS_URL}...")

                timeout = aiohttp.ClientTimeout(total=None, sock_connect=10.0, sock_read=90.0)
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    self._session = session
                    async with session.ws_connect(TWITCH_WS_URL) as ws:
                        self._ws = ws
                        backoff = 2.0  # Reset backoff tras conexión exitosa

                        # Handshake IRC
                        await ws.send_str("CAP REQ :twitch.tv/tags twitch.tv/commands\r\n")
                        await ws.send_str(f"PASS oauth:{token}\r\n")
                        await ws.send_str(f"NICK {self.bot_username}\r\n")
                        await ws.send_str(f"JOIN {self.channel}\r\n")

                        logger.info(
                            f"✅ [Twitch IRC] Conectado exitosamente al canal {self.channel} como {self.bot_username}."
                        )

                        async for ws_msg in ws:
                            if not self._running:
                                break
                            if ws_msg.type == aiohttp.WSMsgType.TEXT:
                                for line in ws_msg.data.splitlines():
                                    await self._process_raw_line(ws, line)
                            elif ws_msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                                logger.warning(f"⚠️ [Twitch IRC] WebSocket cerrado: {ws_msg}")
                                break
            except asyncio.CancelledError:
                logger.info("🛑 [Twitch IRC] Tarea de WebSocket cancelada.")
                break
            except Exception as e:
                logger.warning(f"⚠️ [Twitch IRC] Error de conexión: {e}. Reintentando en {backoff:.1f}s...")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 1.5, 60.0)

    async def stop(self) -> None:
        """Detiene limpiamente el cliente de IRC."""
        self._running = False
        if self._ws and not self._ws.closed:
            await self._ws.close()
        if self._session and not self._session.closed:
            await self._session.close()
        logger.info("🛑 [Twitch IRC] Cliente desconectado.")
