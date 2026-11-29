import asyncio
import logging
from typing import Any, Dict, List, Optional

import aiohttp

try:
    from config import OCI_RAG_API_KEY, OCI_RAG_BASE_URL, OCI_RAG_TIMEOUT
except ImportError:
    OCI_RAG_BASE_URL = os.getenv("OCI_RAG_BASE_URL", "http://127.0.0.1:8000")
    OCI_RAG_TIMEOUT = 3.0
    OCI_RAG_API_KEY = ""

logger = logging.getLogger("OCI_RAG_Client")


def _normalize_memory_entries(items: List[Any], source_tag: str) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict):
            item["_source"] = source_tag
            normalized.append(item)
        elif isinstance(item, str):
            normalized.append({"content": item, "_source": source_tag})
    return normalized


def _parse_search_response_data(data: Any, limit: int) -> List[Dict[str, Any]]:
    if isinstance(data, list):
        return data[:limit]
    if not isinstance(data, dict):
        return []

    results: List[Dict[str, Any]] = []
    results.extend(_normalize_memory_entries(data.get("user_memories", []), "user_memory"))
    results.extend(_normalize_memory_entries(data.get("global_memories", []), "global_memory"))
    results.extend(_normalize_memory_entries(data.get("lore", []), "lore"))

    if not results and isinstance(data.get("results"), list):
        results = data["results"]
    return results[:limit]


class OCIRagClient:
    """Cliente asíncrono para interactuar con el microservicio RAG en OCI (FastAPI/ChromaDB/Embeddings)."""

    def __init__(
        self,
        base_url: str = OCI_RAG_BASE_URL,
        api_key: str = OCI_RAG_API_KEY,
        timeout: float = OCI_RAG_TIMEOUT,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = aiohttp.ClientTimeout(total=timeout)

    def _get_headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["X-RAG-API-Key"] = self.api_key
        return headers

    async def health_check(self) -> bool:
        """Verifica si el servicio RAG en OCI está activo y respondiendo."""
        url = f"{self.base_url}/api/health"
        try:
            async with (
                aiohttp.ClientSession(timeout=self.timeout) as session,
                session.get(url, headers=self._get_headers()) as resp,
            ):
                if resp.status == 200:
                    data = await resp.json()
                    return data.get("status") == "ok"
        except Exception as e:
            logger.debug(f"Health check falló hacia {url}: {e}")
        return False

    async def search_memory(
        self,
        user_message: str,
        username: Optional[str] = None,
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        """
        Busca memorias o contexto semántico relevante en OCI.

        Args:
            user_message: Consulta o mensaje para buscar.
            username: Nombre de usuario con namespace (ej: 'discord:hermes').
            limit: Número máximo de resultados.
        """
        url = f"{self.base_url}/api/memory/search"
        payload = {
            "user_message": user_message,
            "username": username,
            "limit": limit,
        }
        try:
            async with (
                aiohttp.ClientSession(timeout=self.timeout) as session,
                session.post(url, json=payload, headers=self._get_headers()) as resp,
            ):
                if resp.status == 200:
                    data = await resp.json()
                    return _parse_search_response_data(data, limit)
                logger.warning(f"Error {resp.status} buscando memoria en OCI: {await resp.text()}")
        except asyncio.TimeoutError:
            logger.debug(f"Timeout buscando memoria en OCI ({self.timeout.total}s)")
        except Exception as e:
            logger.warning(f"Excepción buscando memoria en OCI: {e}")
        return []

    async def add_memory(
        self,
        username: str,
        user_message: str,
        assistant_response: str,
    ) -> bool:
        """
        Guarda un turno de interacción o hecho relevante en la memoria persistente de OCI.

        Args:
            username: Nombre de usuario con namespace (ej: 'discord:hermes').
            user_message: Entrada o hecho aportado por el usuario.
            assistant_response: Respuesta o síntesis del asistente.
        """
        url = f"{self.base_url}/api/memory/add"
        payload = {
            "username": username,
            "user_message": user_message,
            "assistant_response": assistant_response,
        }
        add_timeout = aiohttp.ClientTimeout(total=8.0)
        try:
            async with (
                aiohttp.ClientSession(timeout=add_timeout) as session,
                session.post(url, json=payload, headers=self._get_headers()) as resp,
            ):
                if resp.status == 200:
                    logger.info(f"💾 Memoria guardada en OCI para [{username}]")
                    return True
                logger.warning(f"Error {resp.status} al guardar memoria en OCI: {await resp.text()}")
        except Exception as e:
            logger.warning(f"Excepción guardando memoria en OCI: {e}")
        return False

    async def ingest_lore(
        self,
        title: str,
        content: str,
        category: str = "lore",
    ) -> bool:
        """
        Ingesta documentación, reglas globales o lore en la base de conocimiento de OCI.

        Args:
            title: Título del documento o nota.
            content: Contenido textual completo a indexar.
            category: Categoría ('lore', 'infraestructura', 'proyectos', etc.).
        """
        url = f"{self.base_url}/api/lore/ingest"
        payload = {
            "title": title,
            "content": content,
            "category": category,
        }
        ingest_timeout = aiohttp.ClientTimeout(total=10.0)
        try:
            async with (
                aiohttp.ClientSession(timeout=ingest_timeout) as session,
                session.post(url, json=payload, headers=self._get_headers()) as resp,
            ):
                if resp.status == 200:
                    logger.info(f"📚 Lore ingestado en OCI: [{title}] (Categoría: {category})")
                    return True
                logger.warning(f"Error {resp.status} al ingestar lore en OCI: {await resp.text()}")
        except Exception as e:
            logger.warning(f"Excepción ingestando lore en OCI: {e}")
        return False

    async def delete_user_memories(self, username: str) -> bool:
        """
        Elimina todas las memorias asociadas a un usuario en OCI.

        Args:
            username: Nombre de usuario con namespace (ej: 'discord:hermes').
        """
        url = f"{self.base_url}/api/memory/user/{username}"
        del_timeout = aiohttp.ClientTimeout(total=8.0)
        try:
            async with (
                aiohttp.ClientSession(timeout=del_timeout) as session,
                session.delete(url, headers=self._get_headers()) as resp,
            ):
                if resp.status == 200:
                    logger.info(f"🗑️ Memorias eliminadas en OCI para [{username}]")
                    return True
                logger.warning(f"Error {resp.status} al eliminar memorias en OCI: {await resp.text()}")
        except Exception as e:
            logger.warning(f"Excepción eliminando memorias en OCI: {e}")
        return False


# Instancia singleton global
oci_rag_client = OCIRagClient()
