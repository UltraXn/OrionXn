"""
orion_tools/http_pool.py — Pool compartido de conexiones HTTP asíncronas (aiohttp).
Evita recrear handshakes TCP/TLS en cada llamada de herramientas o inferencia,
adaptándose automáticamente si cambia el event loop (ej. en suites de pytest).
"""

from __future__ import annotations

import asyncio
from typing import Optional
import aiohttp

_SHARED_SESSION: Optional[aiohttp.ClientSession] = None
_SHARED_LOOP: Optional[asyncio.AbstractEventLoop] = None


async def get_shared_http_session() -> aiohttp.ClientSession:
    """Retorna una sesión aiohttp persistente vinculada al event loop activo."""
    global _SHARED_SESSION, _SHARED_LOOP
    loop = asyncio.get_running_loop()
    if _SHARED_SESSION is None or _SHARED_SESSION.closed or _SHARED_LOOP is not loop:
        connector = aiohttp.TCPConnector(limit=64, ttl_dns_cache=300, keepalive_timeout=60.0)
        _SHARED_SESSION = aiohttp.ClientSession(connector=connector)
        _SHARED_LOOP = loop
    return _SHARED_SESSION


async def close_shared_http_session() -> None:
    """Cierra limpiamente el pool HTTP compartido al apagar el agente."""
    global _SHARED_SESSION, _SHARED_LOOP
    if _SHARED_SESSION is not None and not _SHARED_SESSION.closed:
        await _SHARED_SESSION.close()
    _SHARED_SESSION = None
    _SHARED_LOOP = None
