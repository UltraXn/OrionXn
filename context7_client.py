"""
context7_client.py — Cliente Nativo de Context7 para OrionXn
============================================================
Conexión directa de alta fidelidad con la API oficial de Context7 (Upstash).
Permite a Orion resolver IDs de librerías canónicas y consultar documentación oficial
y snippets de código actualizados en tiempo real para evitar alucinaciones de dependencias
(e.g., framer-motion vs motion/react, Next.js 15 app router, Tailwind v4, etc.).
"""

import asyncio
import json
import logging
import os
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

try:
    import aiohttp
except ImportError:
    aiohttp = None

try:
    import config
except ImportError:
    config = None

logger = logging.getLogger("orionXn.context7")

CONTEXT7_DEFAULT_API_BASE = "https://context7.com/api"
CONTEXT7_SERVER_VERSION = "4.1.0"


class Context7Client:
    """
    Cliente asíncrono y síncrono para interactuar con Context7.
    Cuenta con caché en memoria para minimizar latencia y consumo de cuota.
    """

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        self.api_key = api_key or os.environ.get("CONTEXT7_API_KEY") or getattr(config, "CONTEXT7_API_KEY", "")
        self.base_url = (base_url or os.environ.get("CONTEXT7_API_URL") or CONTEXT7_DEFAULT_API_BASE).rstrip("/")
        self._session: Optional[Any] = None
        self._cache_resolve: Dict[str, Dict[str, Any]] = {}
        self._cache_docs: Dict[str, str] = {}

    def _get_headers(self) -> Dict[str, str]:
        headers = {
            "X-Context7-Source": "mcp-server",
            "X-Context7-Server-Version": CONTEXT7_SERVER_VERSION,
            "User-Agent": "OrionXn/1.0",
            "Accept": "application/json, text/plain, */*",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def _get_session(self):
        if aiohttp and (self._session is None or self._session.closed):
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20), headers=self._get_headers())
        return self._session

    async def resolve_library_id(self, library_name: str, query: str = "") -> Optional[Dict[str, Any]]:
        """
        Resuelve un nombre de paquete (e.g. 'motion', 'next', 'zustand') a un ID de Context7.
        Retorna el diccionario con la información canónica de la librería o None.
        """
        cache_key = f"{library_name.lower()}::{query.lower()}"
        if cache_key in self._cache_resolve:
            return self._cache_resolve[cache_key]

        params = {"libraryName": library_name, "query": query or f"API and usage of {library_name}"}
        url = f"{self.base_url}/v2/libs/search?{urllib.parse.urlencode(params)}"

        # 1. Intentar con aiohttp si está disponible
        if aiohttp:
            try:
                session = await self._get_session()
                async with session.get(url) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        results = data.get("results", [])
                        if results:
                            best = results[0]
                            self._cache_resolve[cache_key] = best
                            return best
                    else:
                        logger.warning(f"⚠️ [Context7] Search HTTP {resp.status} para '{library_name}'")
            except Exception as e:
                logger.debug(f"Context7 async search error: {e}")

        # 2. Fallback síncrono en hilo o con urllib
        try:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, self._resolve_sync, library_name, query, cache_key)
        except Exception as e:
            logger.debug(f"Context7 executor search error: {e}")
            return None

    def _resolve_sync(self, library_name: str, query: str, cache_key: str) -> Optional[Dict[str, Any]]:
        params = {"libraryName": library_name, "query": query or f"API and usage of {library_name}"}
        url = f"{self.base_url}/v2/libs/search?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers=self._get_headers())
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    results = data.get("results", [])
                    if results:
                        best = results[0]
                        self._cache_resolve[cache_key] = best
                        return best
        except Exception as e:
            logger.debug(f"Context7 sync search error: {e}")
        return None

    async def query_library_docs(self, library_id: str, query: str) -> str:
        """
        Consulta documentación canónica y fragmentos de código para un library_id específico.
        """
        cache_key = f"{library_id}::{query.lower()}"
        if cache_key in self._cache_docs:
            return self._cache_docs[cache_key]

        params = {"libraryId": library_id, "query": query}
        url = f"{self.base_url}/v2/context?{urllib.parse.urlencode(params)}"

        if aiohttp:
            try:
                session = await self._get_session()
                async with session.get(url) as resp:
                    if resp.status == 200:
                        text = await resp.text()
                        if text:
                            self._cache_docs[cache_key] = text
                            return text
                    else:
                        logger.warning(f"⚠️ [Context7] Context HTTP {resp.status} para '{library_id}'")
            except Exception as e:
                logger.debug(f"Context7 async context error: {e}")

        try:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, self._query_sync, library_id, query, cache_key)
        except Exception as e:
            logger.debug(f"Context7 executor context error: {e}")
            return f"❌ Error consultando Context7 para '{library_id}': {e}"

    def _query_sync(self, library_id: str, query: str, cache_key: str) -> str:
        params = {"libraryId": library_id, "query": query}
        url = f"{self.base_url}/v2/context?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers=self._get_headers())
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                if resp.status == 200:
                    text = resp.read().decode("utf-8")
                    if text:
                        self._cache_docs[cache_key] = text
                        return text
        except Exception as e:
            logger.debug(f"Context7 sync query error: {e}")
            return f"❌ Error consultando Context7 sync: {e}"
        return f"⚠️ No se encontró documentación para '{library_id}' con la consulta '{query}'."

    async def get_library_documentation(self, library_name: str, query: str) -> str:
        """
        Flujo de 2 pasos todo-en-uno:
        1. Resuelve el library_id para library_name.
        2. Consulta la documentación relevante para query.
        """
        lib_info = await self.resolve_library_id(library_name, query)
        if not lib_info:
            return f"⚠️ No se encontró ninguna librería en Context7 coincidente con '{library_name}'."

        lib_id = lib_info.get("id")
        title = lib_info.get("title", library_name)
        if not lib_id:
            return f"⚠️ La librería '{library_name}' no tiene un ID válido en Context7."

        docs = await self.query_library_docs(lib_id, query)
        header = f"📚 **Context7 Docs Oficiales: {title} (`{lib_id}`)**\n"
        if lib_info.get("description"):
            header += f"> *{lib_info['description']}*\n\n"
        return header + docs

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()


# Instancia global única para el runtime de Orion
context7 = Context7Client()
