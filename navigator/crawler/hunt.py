"""
Motor Principal de Caza y Prospección Automática de Marketplaces (MarketplaceHunter).
Orquesta la navegación CDP, extracción masiva, clasificación ultra-rápida y toma de decisiones en batch.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from .classifier import ClassifyResult, FastClassifier, HuntSpec
from .extractor import extract_listings_from_html

if TYPE_CHECKING:
    from ..cdp_client import CDPClient

logger = logging.getLogger("orionXn.sirius.crawler.hunt")


class MarketplaceHunter:
    """
    Agente autónomo de prospección de marketplaces.
    Navega páginas de resultados, extrae en lote y clasifica a velocidad sobrehumana (Patrón Jev).
    """

    def __init__(
        self,
        spec: HuntSpec,
        start_url: str,
        max_pages: int = 3,
        max_items: int = 50,
        inference_engine: Optional[Any] = None,
        headless: bool = True,
    ):
        self.spec = spec
        self.start_url = start_url
        self.max_pages = max_pages
        self.max_items = max_items
        self.inference_engine = inference_engine
        self.headless = headless

        self.classifier = FastClassifier(spec=self.spec, inference_engine=self.inference_engine)
        self.results: List[ClassifyResult] = []
        self.seen_ids = set()

    async def run(self) -> Dict[str, Any]:
        """Ejecuta la misión de prospección completa."""
        t_start = time.perf_counter()
        logger.info("🚀 Iniciando MarketplaceHunter para '%s' en %s", self.spec.query, self.start_url)

        # Anti-SSRF guardrail
        low_url = self.start_url.lower()
        if any(h in low_url for h in ["127.0.0.1", "localhost", "169.254.", "file://", "ftp://"]):
            return {
                "status": "blocked",
                "error": f"URL {self.start_url} bloqueada por política de seguridad Anti-SSRF.",
                "results": [],
            }

        from ..cdp_client import CDPClient

        client = CDPClient(headless=self.headless)
        try:
            connected = await client.start()
            if not connected:
                return {
                    "status": "error",
                    "error": "No se pudo conectar a una instancia de navegador Chrome/Edge.",
                    "results": [],
                }

            current_url = self.start_url
            page_count = 0

            while current_url and page_count < self.max_pages and len(self.results) < self.max_items:
                page_count += 1
                logger.info("📄 Navegando página %d: %s", page_count, current_url)

                nav_ok = await client.navigate(current_url)
                if not nav_ok:
                    logger.warning("Fallo al navegar a %s", current_url)
                    break

                # Esperar estabilización del DOM dinámico
                await asyncio.sleep(2.0)

                # Obtener HTML de la página completa
                eval_res = await client.send(
                    "Runtime.evaluate", {"expression": "document.documentElement.outerHTML", "returnByValue": True}
                )
                html = eval_res.get("result", {}).get("value", "")
                if not html:
                    logger.warning("No se pudo obtener el HTML de la página %d", page_count)
                    break

                # 1. Extracción en lote (Extract)
                page_listings = extract_listings_from_html(html, current_url)
                logger.info("🔍 Extraídos %d listings de la página %d", len(page_listings), page_count)

                # Filtrar ya vistos
                new_listings = [listing for listing in page_listings if listing.id not in self.seen_ids]
                for listing in new_listings:
                    self.seen_ids.add(listing.id)

                if not new_listings:
                    logger.info("No se encontraron listings nuevos en página %d.", page_count)

                # 2. Clasificación en lote (Classify)
                batch_results = await self.classifier.classify_batch(new_listings)
                self.results.extend(batch_results)

                logger.info("⚡ Procesados %d items nuevos. Total acumulado: %d", len(batch_results), len(self.results))

                if len(self.results) >= self.max_items:
                    logger.info("Alcanzado límite máximo de items (%d). Finalizando.", self.max_items)
                    break

                # 3. Paginación automática (Next Page)
                next_url = await self._find_next_page(client)
                if next_url and next_url != current_url:
                    current_url = next_url
                else:
                    logger.info("No se detectó enlace a siguiente página o es la última.")
                    break

        except Exception as e:
            logger.error("Error en MarketplaceHunter loop: %s", e, exc_info=True)
            return {"status": "error", "error": str(e), "results": self.results}
        finally:
            await client.close()

        t_total = time.perf_counter() - t_start
        items_per_min = (len(self.results) / t_total * 60.0) if t_total > 0 else 0.0
        avg_latency = sum(r.latency_ms for r in self.results) / max(len(self.results), 1)

        accepted = [r for r in self.results if r.action in ("SAVE", "OFFER", "MESSAGE")]
        offers = [r for r in self.results if r.action == "OFFER"]

        summary = {
            "status": "success",
            "query": self.spec.query,
            "total_extracted": len(self.results),
            "accepted_count": len(accepted),
            "offers_count": len(offers),
            "discarded_count": len(self.results) - len(accepted),
            "total_time_seconds": round(t_total, 2),
            "items_per_minute": round(items_per_min, 1),
            "avg_latency_ms": round(avg_latency, 1),
            "results": self.results,
        }

        logger.info(
            "🏁 Misión completada en %.1fs: %d items procesados (%.1f items/min, avg %.1fms)",
            t_total,
            len(self.results),
            items_per_min,
            avg_latency,
        )
        return summary

    async def _find_next_page(self, client: CDPClient) -> Optional[str]:
        """Busca el enlace a la página siguiente mediante selectores comunes."""
        js_find_next = """
        (() => {
            const selectors = [
                "a[title*='Siguiente']",
                "a[aria-label*='Siguiente']",
                "a.andes-pagination__link--next",
                "li.andes-pagination__button--next a",
                "a[rel='next']",
                "a:contains('Siguiente')",
                "a:contains('Next')"
            ];
            for (const sel of selectors) {
                try {
                    const el = document.querySelector(sel);
                    if (el && el.href && !el.href.includes('#') && !el.href.startsWith('javascript:')) {
                        return el.href;
                    }
                } catch(e) {}
            }
            // Buscar texto libre 'Siguiente'
            const allLinks = Array.from(document.querySelectorAll('a'));
            for (const a of allLinks) {
                const txt = a.innerText.trim().toLowerCase();
                if (txt === 'siguiente' || txt === 'siguiente >' || txt === 'next') {
                    if (a.href && !a.href.includes('#')) return a.href;
                }
            }
            return null;
        })()
        """
        try:
            res = await client.send("Runtime.evaluate", {"expression": js_find_next, "returnByValue": True})
            return res.get("result", {}).get("value")
        except Exception:
            return None
