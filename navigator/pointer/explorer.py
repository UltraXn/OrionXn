"""
Sirius Pointer — Auto-Discovery & Source Explorer.
Identifica y genera destinos de búsqueda cuando no se provee una URL fija.
Consulta motores de búsqueda abiertos y aprovecha el catálogo de 900+ proveedores.
"""

import json
import logging
import os
import re
import urllib.parse
from typing import Any, Dict, List

import aiohttp
from bs4 import BeautifulSoup

from navigator.pointer.intent import PointerQuery

logger = logging.getLogger("orionXn.sirius.pointer.explorer")

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(os.path.dirname(CURRENT_DIR))
PROVIDERS_FILE = os.path.join(PROJECT_ROOT, "master_providers_directory.json")


class SourceExplorer:
    """Descubre fuentes relevantes de forma autónoma a partir de la intención del usuario."""

    def __init__(self):
        self.known_providers = self._load_known_providers()

    def _load_known_providers(self) -> List[Dict[str, Any]]:
        if os.path.exists(PROVIDERS_FILE):
            try:
                with open(PROVIDERS_FILE, encoding="utf-8") as f:
                    data = json.load(f)
                    return data.get("providers", [])
            except Exception as e:
                logger.warning(f"No se pudo cargar {PROVIDERS_FILE}: {e}")
        return []

    async def discover(self, query: PointerQuery, max_urls: int = 5) -> List[str]:
        """Descubre las mejores URLs objetivo para la orden."""
        targets: List[str] = list(query.target_urls)

        # Si ya hay URLs suficientes provistas por el usuario, retornarlas
        if len(targets) >= max_urls:
            return targets[:max_urls]

        # 1. Si el modo es infraestructura, inyectar proveedores conocidos relevantes
        if query.mode == "infrastructure":
            search_terms = query.target_subject.lower().split()
            matched_providers = []
            for p in self.known_providers[:100]:  # Top 100 con más servidores
                p_name = p.get("name", "").lower()
                p_slug = p.get("slug", "").lower()
                if any(term in p_name or term in p_slug for term in search_terms if len(term) > 3):
                    matched_providers.append(p.get("url"))
            targets.extend([u for u in matched_providers if u])

        # 2. Descubrimiento orgánico vía DuckDuckGo HTML
        organic_urls = await self._search_duckduckgo(query.target_subject, max_results=max_urls)
        for u in organic_urls:
            if u not in targets:
                targets.append(u)

        return targets[:max_urls]

    async def _search_duckduckgo(self, query_str: str, max_results: int = 5) -> List[str]:
        """Consulta DuckDuckGo HTML sin requerir API keys."""
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        }
        encoded_q = urllib.parse.quote(query_str)
        url = f"https://html.duckduckgo.com/html/?q={encoded_q}"

        found_urls = []
        try:
            timeout = aiohttp.ClientTimeout(total=8.0)
            async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session, session.get(url) as resp:
                if resp.status == 200:
                    html = await resp.text()
                    soup = BeautifulSoup(html, "html.parser")
                    links = soup.select("a.result__url, a.result__snippet, a.result__title")
                    for a in links:
                        raw_href = a.get("href", "")
                        # Desempaquetar redirección de DDG: /l/?uddg=...
                        if "uddg=" in raw_href:
                            m = re.search(r"uddg=([^&]+)", raw_href)
                            if m:
                                actual_url = urllib.parse.unquote(m.group(1))
                                if (
                                    actual_url.startswith("http")
                                    and not any(bad in actual_url for bad in ["duckduckgo.com", "ad_provider"])
                                    and actual_url not in found_urls
                                ):
                                    found_urls.append(actual_url)
                        elif raw_href.startswith("http") and "duckduckgo" not in raw_href:
                            if raw_href not in found_urls:
                                found_urls.append(raw_href)
                        if len(found_urls) >= max_results:
                            break
        except Exception as e:
            logger.warning(f"Error consultando DuckDuckGo: {e}")

        return found_urls
