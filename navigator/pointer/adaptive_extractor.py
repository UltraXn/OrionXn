"""
Sirius Pointer — Adaptive Universal Extractor.
Extrae contenido agnóstico del DOM:
- Catálogos y listings repetitivos (precios, títulos, especificaciones)
- Tablas de datos comparativas
- Artículos, documentación técnica, noticias y repositorios
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from bs4 import BeautifulSoup

from navigator.crawler.sites import parse_price


@dataclass
class PointerItem:
    title: str
    url: str
    snippet: str
    item_type: str = "listing"  # "listing", "table_row", "article", "doc"
    price: Optional[float] = None
    currency: str = "USD"
    metadata: Dict[str, Any] = field(default_factory=dict)
    relevance_score: float = 1.0


class AdaptiveExtractor:
    """Extrae presas e información sin importar la estructura de la página."""

    @staticmethod
    def extract(html: str, base_url: str = "") -> List[PointerItem]:
        soup = BeautifulSoup(html, "html.parser")

        # Eliminar elementos irrelevantes (scripts, estilos, navbars pesadas, footers)
        for junk in soup(["script", "style", "noscript", "svg", "header", "footer"]):
            junk.decompose()

        items: List[PointerItem] = []

        # 1. Intentar extracción por tablas estructuradas (ej: comparadores, hosting specs)
        table_items = AdaptiveExtractor._extract_tables(soup, base_url)
        if table_items:
            items.extend(table_items)

        # 2. Intentar extracción por tarjetas/listings repetitivos
        card_items = AdaptiveExtractor._extract_cards(soup, base_url)
        if card_items:
            items.extend(card_items)

        # 3. Si no hay tarjetas ni tablas suficientes, extraer como artículo o documentación
        if len(items) < 3:
            doc_items = AdaptiveExtractor._extract_content(soup, base_url)
            items.extend(doc_items)

        # Deduplicar por título y URL
        unique_items = []
        seen = set()
        for it in items:
            key = (it.title.strip().lower(), it.url)
            if key not in seen and len(it.title) > 2:
                seen.add(key)
                unique_items.append(it)

        return unique_items

    @staticmethod
    def _extract_cards(soup: BeautifulSoup, base_url: str) -> List[PointerItem]:
        """Detecta patrones de tarjetas repetidas en el DOM."""
        items = []
        card_selectors = [
            "article",
            ".card",
            ".product",
            ".item",
            ".listing",
            "li[class*='item']",
            "div[class*='item']",
            "div[class*='product']",
            "div[class*='result']",
            ".server-row",
            ".plan-box",
        ]

        for sel in card_selectors:
            candidates = soup.select(sel)
            if len(candidates) >= 2:  # Si hay al menos 2 elementos repetidos
                for c in candidates:
                    a_el = c.select_one("a[href]")
                    if not a_el and c.name == "a" and c.get("href"):
                        a_el = c

                    url = a_el.get("href", "") if a_el else ""
                    if url.startswith("/"):
                        url = urllib_join(base_url, url)

                    # Extraer título
                    h_el = c.select_one("h1, h2, h3, h4, h5, .title, strong, [class*='title']")
                    title = h_el.get_text(strip=True) if h_el else (a_el.get_text(strip=True) if a_el else "")

                    if not title or len(title) < 4:
                        continue

                    # Ignorar elementos que están dentro de navs o menús
                    if c.find_parent("nav") or c.find_parent("header") or "menu" in (c.get("class") or []):
                        continue

                    # Extraer texto y precio
                    full_text = c.get_text(separator=" ", strip=True)
                    if len(full_text) < 25:
                        continue

                    price_val, currency = parse_price(full_text)

                    items.append(
                        PointerItem(
                            title=title[:120],
                            url=url,
                            snippet=full_text[:250],
                            item_type="listing",
                            price=price_val,
                            currency=currency,
                            metadata={"raw_length": len(full_text)},
                        )
                    )
                if len(items) >= 2:
                    break

        return items

    @staticmethod
    def _extract_tables(soup: BeautifulSoup, base_url: str) -> List[PointerItem]:
        """Extrae filas de tablas HTML con encabezados."""
        items = []
        for table in soup.select("table"):
            headers = [th.get_text(strip=True) for th in table.select("th")]
            rows = table.select("tbody tr, tr")
            if len(rows) < 2:
                continue

            for r in rows:
                cols = r.select("td")
                if not cols:
                    continue
                row_text = " | ".join(c.get_text(strip=True) for c in cols)
                a_el = r.select_one("a[href]")
                url = a_el.get("href", "") if a_el else ""
                if url.startswith("/"):
                    url = urllib_join(base_url, url)

                price_val, currency = parse_price(row_text)
                title = cols[0].get_text(strip=True) if cols else row_text[:80]

                items.append(
                    PointerItem(
                        title=title[:120],
                        url=url,
                        snippet=row_text[:250],
                        item_type="table_row",
                        price=price_val,
                        currency=currency,
                        metadata={"columns": len(cols), "headers": headers},
                    )
                )
        return items

    @staticmethod
    def _extract_content(soup: BeautifulSoup, base_url: str) -> List[PointerItem]:
        """Extrae secciones de contenido, artículos o documentación."""
        items = []
        for h in soup.select("h1, h2, h3"):
            htext = h.get_text(strip=True)
            if len(htext) < 5:
                continue

            # Obtener párrafos subsiguientes
            snippet_parts = []
            curr = h.find_next_sibling()
            count = 0
            while curr and count < 3:
                if curr.name in ["p", "div", "pre", "code"]:
                    snippet_parts.append(curr.get_text(strip=True))
                    count += 1
                elif curr.name in ["h1", "h2", "h3"]:
                    break
                curr = curr.find_next_sibling()

            snippet = " ".join(snippet_parts)
            items.append(
                PointerItem(
                    title=htext[:120],
                    url=base_url,
                    snippet=snippet[:300] if snippet else htext,
                    item_type="article",
                    metadata={"level": h.name},
                )
            )
        return items


def urllib_join(base: str, path: str) -> str:
    """Combina base URL con path relativo."""
    if not base:
        return path
    import urllib.parse

    return urllib.parse.urljoin(base, path)
