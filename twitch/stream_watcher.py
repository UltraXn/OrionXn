import logging
from dataclasses import dataclass
from typing import Optional

import aiohttp

logger = logging.getLogger("orionXn.twitch.watcher")

HELIX_BASE_URL = "https://api.twitch.tv/helix"


@dataclass
class StreamStatus:
    is_live: bool
    channel_login: str
    user_id: str
    title: str = ""
    game_name: str = ""
    viewer_count: int = 0
    started_at: str = ""


class TwitchStreamWatcher:
    """
    Monitor de estado en vivo para canales de Twitch vía Helix API.
    Detecta transiciones LIVE / OFFLINE y extrae metadatos (juego, título, viewers).
    """

    def __init__(
        self,
        auth_manager,
        channel_login: str,
        user_id: Optional[str] = None,
    ):
        self.auth_manager = auth_manager
        self.channel_login = channel_login.lower().lstrip("#")
        self.user_id = user_id
        self.last_status: Optional[StreamStatus] = None

    async def get_user_id(self) -> str:
        """Obtiene y almacena en caché el Twitch user_id del canal consultado."""
        if self.user_id:
            return self.user_id

        token = await self.auth_manager.get_valid_token()
        headers = {
            "Client-ID": self.auth_manager.client_id,
            "Authorization": f"Bearer {token}",
        }

        url = f"{HELIX_BASE_URL}/users?login={self.channel_login}"
        timeout = aiohttp.ClientTimeout(total=10.0)

        async with aiohttp.ClientSession(timeout=timeout) as session, session.get(url, headers=headers) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise RuntimeError(f"Error consultando usuario en Twitch Helix (HTTP {resp.status}): {text}")

            data = await resp.json()
            items = data.get("data", [])
            if not items:
                raise ValueError(f"Canal de Twitch no encontrado: '{self.channel_login}'")

            self.user_id = str(items[0]["id"])
            logger.info(f"🎯 [Twitch Watcher] Canal '{self.channel_login}' mapeado a user_id: {self.user_id}")
            return self.user_id

    async def check_stream_status(self) -> StreamStatus:
        """Consulta si el canal está transmitiendo en vivo actualmente."""
        uid = await self.get_user_id()
        token = await self.auth_manager.get_valid_token()

        headers = {
            "Client-ID": self.auth_manager.client_id,
            "Authorization": f"Bearer {token}",
        }

        url = f"{HELIX_BASE_URL}/streams?user_id={uid}"
        timeout = aiohttp.ClientTimeout(total=10.0)

        async with aiohttp.ClientSession(timeout=timeout) as session, session.get(url, headers=headers) as resp:
            if resp.status != 200:
                text = await resp.text()
                logger.warning(f"⚠️ [Twitch Watcher] Error en streams API (HTTP {resp.status}): {text}")
                # En caso de error de red puntual, conservar estado previo o reportar offline seguro
                return self.last_status or StreamStatus(is_live=False, channel_login=self.channel_login, user_id=uid)

            data = await resp.json()
            items = data.get("data", [])

            if not items:
                status = StreamStatus(
                    is_live=False,
                    channel_login=self.channel_login,
                    user_id=uid,
                )
            else:
                item = items[0]
                status = StreamStatus(
                    is_live=True,
                    channel_login=self.channel_login,
                    user_id=uid,
                    title=item.get("title", ""),
                    game_name=item.get("game_name", ""),
                    viewer_count=int(item.get("viewer_count", 0)),
                    started_at=item.get("started_at", ""),
                )

            self.last_status = status
            return status
