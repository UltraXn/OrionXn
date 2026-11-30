import asyncio
import logging
import os
import time
from typing import Any, Dict, List, Optional

import aiohttp

from orion_tools.http_pool import get_shared_http_session

try:
    from config import OCI_RAG_API_KEY, OCI_RAG_BASE_URL, OCI_RAG_TIMEOUT
except ImportError:
    OCI_RAG_BASE_URL = os.getenv("OCI_RAG_BASE_URL", "http://127.0.0.1:8000")
    OCI_RAG_TIMEOUT = 3.0
    OCI_RAG_API_KEY = ""

logger = logging.getLogger("OCI_RAG_Client")
_CIRCUIT_OPEN_SECONDS = 60.0
_TIMEOUT_TRIP_THRESHOLD = 2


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
        self._open_until: float = 0.0
        self._consecutive_timeouts: int = 0

    def _get_headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["X-RAG-API-Key"] = self.api_key
        return headers

    def _is_circuit_open(self) -> bool:
        return time.monotonic() < self._open_until

    def _open_circuit(self, reason: str) -> None:
        self._open_until = time.monotonic() + _CIRCUIT_OPEN_SECONDS
        logger.warning(f"Circuit breaker OCI RAG abierto {int(_CIRCUIT_OPEN_SECONDS)}s ({reason})")

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        payload: Optional[Dict[str, Any]] = None,
        timeout_override: Optional[float] = None,
    ) -> tuple[Optional[int], Any, str]:
        if self._is_circuit_open():
            return None, None, ""
        url = f"{self.base_url}{path}"
        req_timeout = self.timeout if timeout_override is None else aiohttp.ClientTimeout(total=timeout_override)
        try:
            session = await get_shared_http_session()
            req_fn = {"GET": session.get, "POST": session.post, "DELETE": session.delete}[method]
            req_kwargs: Dict[str, Any] = {"headers": self._get_headers(), "timeout": req_timeout}
            if payload is not None:
                req_kwargs["json"] = payload
            async with req_fn(url, **req_kwargs) as resp:
                if resp.status == 200:
                    self._consecutive_timeouts = 0
                    self._open_until = 0.0
                    return 200, await resp.json(), ""
                err_text = await resp.text()
                if resp.status in (401, 403):
                    self._open_circuit(f"HTTP {resp.status}")
                return resp.status, None, err_text
        except asyncio.TimeoutError:
            self._consecutive_timeouts += 1
            if self._consecutive_timeouts >= _TIMEOUT_TRIP_THRESHOLD:
                self._open_circuit(f"{self._consecutive_timeouts} timeouts consecutivos")
            logger.debug(f"Timeout hacia {url} ({req_timeout.total}s)")
        except Exception as e:
            logger.debug(f"Excepción HTTP hacia {url}: {e}")
        return None, None, ""

    async def health_check(self) -> bool:
        """Verifica si el servicio RAG en OCI está activo y respondiendo."""
        status, data, _ = await self._request_json("GET", "/api/health")
        return status == 200 and isinstance(data, dict) and data.get("status") == "ok"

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
        payload = {
            "user_message": user_message,
            "username": username,
            "limit": limit,
        }
        status, data, err_text = await self._request_json("POST", "/api/memory/search", payload=payload)
        if status == 200:
            return _parse_search_response_data(data, limit)
        if status is not None:
            logger.warning(f"Error {status} buscando memoria en OCI: {err_text}")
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
        payload = {
            "username": username,
            "user_message": user_message,
            "assistant_response": assistant_response,
        }
        status, _, err_text = await self._request_json("POST", "/api/memory/add", payload=payload, timeout_override=8.0)
        if status == 200:
            logger.info(f"💾 Memoria guardada en OCI para [{username}]")
            return True
        if status is not None:
            logger.warning(f"Error {status} al guardar memoria en OCI: {err_text}")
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
        payload = {
            "title": title,
            "content": content,
            "category": category,
        }
        status, _, err_text = await self._request_json(
            "POST", "/api/lore/ingest", payload=payload, timeout_override=10.0
        )
        if status == 200:
            logger.info(f"📚 Lore ingestado en OCI: [{title}] (Categoría: {category})")
            return True
        if status is not None:
            logger.warning(f"Error {status} al ingestar lore en OCI: {err_text}")
        return False

    async def delete_user_memories(self, username: str) -> bool:
        """
        Elimina todas las memorias asociadas a un usuario en OCI.

        Args:
            username: Nombre de usuario con namespace (ej: 'discord:hermes').
        """
        status, _, err_text = await self._request_json("DELETE", f"/api/memory/user/{username}", timeout_override=8.0)
        if status == 200:
            logger.info(f"🗑️ Memorias eliminadas en OCI para [{username}]")
            return True
        if status is not None:
            logger.warning(f"Error {status} al eliminar memorias en OCI: {err_text}")
        return False


# Instancia singleton global
oci_rag_client = OCIRagClient()
