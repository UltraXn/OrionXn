import logging
import os
import time
from typing import Optional

import aiohttp

logger = logging.getLogger("orionXn.twitch.auth")

TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"


class TwitchAuthManager:
    """
    Gestor de autenticación OAuth para Twitch.
    Garantiza tokens válidos 24/7 mediante renovación automática con refresh_token.
    """

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        initial_access_token: Optional[str] = None,
        expires_in: int = 0,
    ):
        self.client_id = client_id.strip() if client_id else ""
        self.client_secret = client_secret.strip() if client_secret else ""
        self.refresh_token = refresh_token.strip() if refresh_token else ""
        self.access_token = initial_access_token
        self._expires_at = time.time() + expires_in if expires_in > 0 else 0

    @classmethod
    def from_env(cls) -> "TwitchAuthManager":
        """Instancia el gestor leyendo credenciales desde las variables de entorno."""
        client_id = os.getenv("TWITCH_CLIENT_ID", "")
        client_secret = os.getenv("TWITCH_CLIENT_SECRET", "")
        refresh_token = os.getenv("TWITCH_REFRESH_TOKEN", "")
        access_token = os.getenv("TWITCH_ACCESS_TOKEN", None)
        return cls(
            client_id=client_id,
            client_secret=client_secret,
            refresh_token=refresh_token,
            initial_access_token=access_token,
            expires_in=3600 if access_token else 0,
        )

    def is_token_valid(self) -> bool:
        """Verifica si el token en memoria existe y tiene más de 3 minutos de validez."""
        if not self.access_token:
            return False
        # Margen de seguridad de 180 segundos antes de la expiración real
        return time.time() < (self._expires_at - 180)

    async def get_valid_token(self) -> str:
        """Retorna un access_token garantizado. Si expiró, lo renueva automáticamente."""
        if not self.is_token_valid():
            await self.refresh_access_token()
        return str(self.access_token)

    async def refresh_access_token(self) -> str:
        """Renueva el access token llamando al endpoint OAuth de Twitch."""
        if not self.client_id or not self.client_secret or not self.refresh_token:
            raise ValueError("Credenciales de Twitch incompletas (requiere client_id, client_secret y refresh_token).")

        payload = {
            "grant_type": "refresh_token",
            "refresh_token": self.refresh_token,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
        }

        logger.info("🔄 [Twitch Auth] Renovando access_token con Twitch OAuth...")
        timeout = aiohttp.ClientTimeout(total=15.0)

        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.post(TWITCH_TOKEN_URL, data=payload) as resp,
        ):
            if resp.status != 200:
                text = await resp.text()
                logger.error(f"❌ [Twitch Auth] Falló renovación de token HTTP {resp.status}: {text}")
                raise RuntimeError(f"Error renovando token de Twitch (HTTP {resp.status}): {text}")

            data = await resp.json()
            self.access_token = data.get("access_token")
            new_refresh = data.get("refresh_token")
            if new_refresh:
                self.refresh_token = new_refresh

            expires_in = int(data.get("expires_in", 3600))
            self._expires_at = time.time() + expires_in

            logger.info(
                f"✅ [Twitch Auth] Token renovado exitosamente. Válido por {expires_in}s (~{expires_in // 3600}h)."
            )
            return str(self.access_token)
