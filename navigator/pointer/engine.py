"""
Sirius Pointer Engine — Motor Orquestador de Reconocimiento y Caza Universal.
Coordina:
1. Compilación de intención (IntentCompiler)
2. Auto-descubrimiento de fuentes (SourceExplorer)
3. Navegación Headless vía CDP (CDPClient)
4. Extracción adaptativa (AdaptiveExtractor)
5. Filtrado y Hand-off opcional a Sirius Dogo (sirius_mcp)
"""

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional

from navigator.cdp_client import CDPClient
from navigator.guard import ensure_url_allowed
from navigator.pointer.adaptive_extractor import AdaptiveExtractor, PointerItem
from navigator.pointer.explorer import SourceExplorer
from navigator.pointer.intent import IntentCompiler, PointerQuery

logger = logging.getLogger("orionXn.sirius.pointer.engine")


class SiriusPointerEngine:
    def __init__(self, headless: bool = True, cdp: Optional[CDPClient] = None):
        self.headless = headless
        self.cdp = cdp or CDPClient(headless=headless, allow_localhost=False)
        self.explorer = SourceExplorer()

    async def point(
        self, command_or_query: str, max_sources: int = 4, max_items: int = 25, hand_off_to_dogo: bool = False
    ) -> Dict[str, Any]:
        """
        Ejecuta una misión de rastreo universal completa a partir de una orden en lenguaje natural.
        """
        start_time = time.time()

        # 1. Compilar intención
        query: PointerQuery = IntentCompiler.compile(command_or_query)
        logger.info(
            f"Objetivo: '{query.target_subject}' | Modo: {query.mode} | Presupuesto: {query.max_price} {query.currency}"
        )

        # 2. Auto-descubrimiento de fuentes
        target_urls = await self.explorer.discover(query, max_urls=max_sources)
        logger.info(f"Fuentes identificadas ({len(target_urls)}): {target_urls}")

        if not target_urls:
            return {
                "status": "no_sources",
                "query": query.__dict__,
                "results": [],
                "message": "No se encontraron fuentes relevantes para la orden.",
            }

        # 3. Navegación y extracción adaptativa
        await self.cdp.start()
        all_items: List[PointerItem] = []

        try:
            for url in target_urls:
                logger.info(f"Pointer rastreando: {url}")
                try:
                    await ensure_url_allowed(url, "public")
                    await self.cdp.navigate(url, timeout=12.0)
                    await asyncio.sleep(2.5)  # Dejar margen a hydration / AJAX

                    html = await self.cdp.evaluate("document.documentElement.outerHTML")
                    extracted = AdaptiveExtractor.extract(html, base_url=url)
                    logger.info(f"  -> {len(extracted)} presas extraídas de {url}")
                    all_items.extend(extracted)
                except Exception as e:
                    logger.warning(f"Falla rastreando {url}: {e}")
        finally:
            await self.cdp.close()

        # 4. Filtrado inteligente de presas
        filtered_items = self._filter_items(all_items, query)

        # 5. Hand-off opcional a Sirius Dogo si se requiere verificación atómica de checkout
        dogo_verifications = []
        if hand_off_to_dogo and query.mode in ["deals", "infrastructure"]:
            logger.info("Activando Sirius Dogo para auditoría de carritos...")
            from navigator.sirius_core import audit_cart_public

            for item in filtered_items[:3]:
                if item.url and any(k in item.url for k in ["cart", "order", "checkout", "plan"]):
                    try:
                        dogo_verifications.append(
                            {"url": item.url, "dogo_audit": await audit_cart_public(item.url, wait_seconds=2.5)}
                        )
                    except Exception as e:
                        logger.warning(f"Dogo no pudo trabar {item.url}: {e}")

        total_time = round(time.time() - start_time, 2)

        return {
            "status": "success",
            "query": query.__dict__,
            "total_extracted": len(all_items),
            "total_accepted": len(filtered_items),
            "sources_visited": target_urls,
            "execution_time_seconds": total_time,
            "results": [item.__dict__ for item in filtered_items[:max_items]],
            "dogo_audits": dogo_verifications,
        }

    def _filter_items(self, items: List[PointerItem], query: PointerQuery) -> List[PointerItem]:
        """Aplica filtros numéricos, negativos y semánticos."""
        accepted = []
        for it in items:
            text_lower = f"{it.title} {it.snippet}".lower()

            # Descarte por palabras negativas
            if any(neg in text_lower for neg in query.negative_keywords):
                continue

            # Filtro de precio máximo
            if query.max_price is not None and it.price is not None and it.price > query.max_price:
                continue

            # Filtro de precio mínimo (eliminar señuelos / accesorios)
            if query.min_price is not None and it.price is not None and it.price < query.min_price:
                continue

            accepted.append(it)

        # Ordenar: primero los que tienen precio dentro de presupuesto si es deals/infra
        if query.mode in ["deals", "infrastructure"]:
            accepted.sort(key=lambda x: (x.price is None, x.price or 0))

        return accepted
