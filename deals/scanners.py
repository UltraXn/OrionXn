"""
🌐 OrionXn Deals - Global Scanners
Monitorea fuentes de hardware a nivel mundial:
- 🇺🇸 Reddit r/buildapcsales (EE.UU.)
- 🇪🇺 Reddit r/bapcsaleseu (Unión Europea)
- 🇩🇪 Alternate.de (Alemania)
- 🇵🇱 Ceneo.pl (Polonia)
- 🇯🇵 Kakaku.com (Japón)
- 🇨🇳 AliExpress Choice (China - Sweet spots)
"""

import logging
import re
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional

from deals.benchmarks import calculate_deal_score, find_hardware_baseline
from deals.landed_cost import calculate_landed_cost, evaluate_arbitrage
from deals.solotodo import get_cheapest_in_chile
from deals.specs import disambiguate_variant_price, parse_query_specs, validate_product_against_specs

logger = logging.getLogger("orionXn.deals.scanners")


HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}

# Regex para extraer categoría, precio y tienda de títulos de Reddit r/buildapcsales
REDDIT_TITLE_REGEX = re.compile(
    r"\[(?P<cat>[^\]]+)\]\s*(?P<title>[^$€£¥]+?)(?:[-–—:]|\s)\s*[\$€£¥]\s*(?P<price>[\d\.,]+)(?:\s*(?:\([^)]*\))?\s*(?:at|@)\s*(?P<store>[^$]+))?",
    re.IGNORECASE,
)


def fetch_url(url: str, timeout: int = 10, encoding: str = "utf-8") -> Optional[str]:
    """Descarga el contenido de una URL con headers de navegador."""
    try:
        req = urllib.request.Request(url, headers=HEADERS)  # noqa: S310
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            raw = resp.read()
            return raw.decode(encoding, errors="ignore")
    except Exception as e:
        logger.warning(f"[Scanner] Error accediendo a {url}: {e}")
        return None


# ==============================================================================
# 1. SCANNER: REDDIT r/buildapcsales (EE.UU.)
# ==============================================================================
def scan_reddit_us(limit: int = 15) -> List[Dict[str, Any]]:
    """Escanea el feed RSS de r/buildapcsales en busca de ofertas y glitches."""
    url = "https://www.reddit.com/r/buildapcsales/new/.rss"
    content = fetch_url(url)
    if not content:
        return []

    deals = []
    try:
        root = ET.fromstring(content)  # noqa: S314
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        entries = root.findall("atom:entry", ns)

        for entry in entries[:limit]:
            title_elem = entry.find("atom:title", ns)
            link_elem = entry.find("atom:link", ns)
            if title_elem is None:
                continue

            raw_title = title_elem.text or ""
            link = link_elem.attrib.get("href") if link_elem is not None else ""

            match = REDDIT_TITLE_REGEX.search(raw_title)
            if match:
                cat_raw = match.group("cat").strip().lower()
                prod_title = match.group("title").strip()
                price_str = match.group("price").replace(",", "").strip()
                store = (match.group("store") or "US Retail").strip()

                try:
                    price_usd = float(price_str)
                except ValueError:
                    continue

                deals.append(
                    {
                        "title": prod_title or raw_title,
                        "raw_title": raw_title,
                        "category": cat_raw,
                        "price_local": price_usd,
                        "currency": "USD",
                        "origin_country": "US",
                        "store": store,
                        "link": link,
                        "flag": "🇺🇸",
                    }
                )
    except Exception as e:
        logger.error(f"[Scanner] Error parseando Reddit RSS: {e}")

    return deals


# ==============================================================================
# 2. SCANNER: ALTERNATE DE (Alemania / UE)
# ==============================================================================
def scan_alternate_de(query: str = "RTX", limit: int = 5) -> List[Dict[str, Any]]:
    """Busca ofertas en Alternate.de (precios en EUR)."""
    url = f"https://www.alternate.de/listing.xhtml?q={urllib.request.quote(query)}"
    html = fetch_url(url)
    if not html:
        return []

    deals = []
    try:
        # Extracción de nombres de producto y precios
        items = re.findall(
            r'class="product-name"[^>]*>([^<]+)</span>.*?€\s*([\d\.,]+)',
            html,
            re.DOTALL | re.IGNORECASE,
        )
        for name, price_str in items[:limit]:
            clean_price = price_str.replace(".", "").replace(",", ".").strip()
            try:
                price_eur = float(clean_price)
                deals.append(
                    {
                        "title": name.strip(),
                        "raw_title": f"{name.strip()} (€{price_eur})",
                        "category": "gpu" if "rtx" in query.lower() or "rx" in query.lower() else "default",
                        "price_local": price_eur,
                        "currency": "EUR",
                        "origin_country": "DE",
                        "store": "Alternate.de",
                        "link": url,
                        "flag": "🇩🇪",
                    }
                )
            except ValueError:
                continue
    except Exception as e:
        logger.error(f"[Scanner] Error parseando Alternate DE: {e}")

    return deals


# ==============================================================================
# 3. SCANNER: KAKAKU JP (Japón)
# ==============================================================================
def scan_kakaku_jp(query: str = "RTX 4060", limit: int = 5) -> List[Dict[str, Any]]:
    """Busca precios en Kakaku.com (Japón - Shift_JIS)."""
    encoded_query = urllib.request.quote(query)
    url = f"https://kakaku.com/search_results/{encoded_query}/"
    html = fetch_url(url, encoding="shift_jis")
    if not html:
        return []

    deals = []
    try:
        # Detectar bloques de producto con precio en Yenes
        matches = re.findall(
            r'class="p-item_name"[^>]*>([^<]+)</a>.*?[\¥|&yen;]([0-9,]+)',
            html,
            re.DOTALL | re.IGNORECASE,
        )
        for name, price_str in matches[:limit]:
            clean_price = price_str.replace(",", "").strip()
            try:
                price_jpy = float(clean_price)
                deals.append(
                    {
                        "title": name.strip(),
                        "raw_title": f"{name.strip()} (¥{price_jpy:,.0f})",
                        "category": "gpu",
                        "price_local": price_jpy,
                        "currency": "JPY",
                        "origin_country": "JP",
                        "store": "Kakaku.com (Japón)",
                        "link": url,
                        "flag": "🇯🇵",
                    }
                )
            except ValueError:
                continue
    except Exception as e:
        logger.error(f"[Scanner] Error parseando Kakaku JP: {e}")

    return deals


# ==============================================================================
# 4. SCANNER: SWEET SPOTS ALIEXPRESS CHOICE (China)
# ==============================================================================
ALIEXPRESS_SWEET_SPOTS = [
    {
        "title": "DeepCool AK620 Dual Tower CPU Cooler",
        "category": "cooler_air",
        "price_usd": 32.0,
        "store": "AliExpress Choice (SII)",
        "origin_country": "CN",
        "search_chile": "DeepCool AK620",
        "flag": "🇨🇳",
        "link": "https://aliexpress.com",
    },
    {
        "title": "Thermalright Peerless Assassin 120 SE",
        "category": "cooler_air",
        "price_usd": 24.5,
        "store": "AliExpress Choice (SII)",
        "origin_country": "CN",
        "search_chile": "Thermalright Peerless Assassin",
        "flag": "🇨🇳",
        "link": "https://aliexpress.com",
    },
    {
        "title": "Arctic P12 PWM PST 120mm (Pack de 5)",
        "category": "fan",
        "price_usd": 21.0,
        "store": "AliExpress Choice (SII)",
        "origin_country": "CN",
        "search_chile": "Arctic P12 PWM",
        "flag": "🇨🇳",
        "link": "https://aliexpress.com",
    },
    {
        "title": "Memoria RAM DDR5 32GB (2x16GB) 6000MHz CL30",
        "category": "ram",
        "price_usd": 68.0,
        "store": "AliExpress Choice (SII)",
        "origin_country": "CN",
        "search_chile": "DDR5 32GB 6000MHz",
        "flag": "🇨🇳",
        "link": "https://aliexpress.com",
    },
    {
        "title": "SSD NVMe M.2 2TB PCIe 4.0 (7000 MB/s)",
        "category": "ssd",
        "price_usd": 78.0,
        "store": "AliExpress Choice (SII)",
        "origin_country": "CN",
        "search_chile": "SSD 2TB NVMe",
        "flag": "🇨🇳",
        "link": "https://aliexpress.com",
    },
]


def scan_aliexpress_sweet_spots() -> List[Dict[str, Any]]:
    """Devuelve las gangas probadas de AliExpress Choice para comparación inmediata."""
    results = []
    for s in ALIEXPRESS_SWEET_SPOTS:
        item = dict(s)
        item["price_local"] = item["price_usd"]
        item["currency"] = "USD"
        item["raw_title"] = f"{item['title']} (${item['price_usd']} USD)"
        results.append(item)
    return results


# ==============================================================================
# 5. SCANNER: SLICKDEALS COMPUTERS & LIQUIDATIONS (EE.UU.)
# ==============================================================================
SLICKDEALS_FEEDS = [
    ("cpu", "https://slickdeals.net/newsearch.php?mode=frontpage&q=cpu&rss=1"),
    ("gpu", "https://slickdeals.net/newsearch.php?mode=frontpage&q=gpu&rss=1"),
    ("ram", "https://slickdeals.net/newsearch.php?mode=frontpage&q=ddr5&rss=1"),
    ("ssd", "https://slickdeals.net/newsearch.php?mode=frontpage&q=nvme&rss=1"),
]


def scan_slickdeals_computers(limit_per_feed: int = 5) -> List[Dict[str, Any]]:
    """Escanea los feeds RSS de Slickdeals en busca de liquidaciones y price mistakes."""
    deals = []
    price_regex = re.compile(r"[\$]\s*(?P<price>[0-9]{1,5}(?:\.[0-9]{2})?)")

    for cat_name, feed_url in SLICKDEALS_FEEDS:
        content = fetch_url(feed_url)
        if not content:
            continue

        try:
            root = ET.fromstring(content)  # noqa: S314
            items = root.findall(".//item")
            for it in items[:limit_per_feed]:
                title_elem = it.find("title")
                link_elem = it.find("link")
                if title_elem is None:
                    continue

                raw_title = title_elem.text or ""
                link = link_elem.text or "" if link_elem is not None else ""

                m = price_regex.search(raw_title)
                if not m:
                    continue

                try:
                    price_usd = float(m.group("price"))
                except ValueError:
                    continue

                if price_usd <= 5.0:
                    continue

                deals.append(
                    {
                        "title": raw_title.strip(),
                        "raw_title": raw_title.strip(),
                        "category": cat_name,
                        "price_local": price_usd,
                        "currency": "USD",
                        "origin_country": "US",
                        "store": "Slickdeals Liquidations",
                        "link": link.split("?")[0],
                        "flag": "🇺🇸",
                    }
                )
        except Exception as e:
            logger.error(f"[Scanner] Error parseando Slickdeals feed {cat_name}: {e}")

    return deals


# ==============================================================================
# PIPELINE UNIFICADO DE ARBITRAJE
# ==============================================================================
def find_profitable_arbitrage_deals(max_results: int = 10) -> List[Dict[str, Any]]:
    """
    Escanea múltiples mercados mundiales (Reddit, Slickdeals, AliExpress),
    calcula Landed Cost y contrasta contra SoloTodo para encontrar gangas reales.
    """
    candidates = []

    # 1. Recolectar de fuentes globales
    candidates.extend(scan_reddit_us(limit=10))
    candidates.extend(scan_slickdeals_computers(limit_per_feed=3))
    candidates.extend(scan_aliexpress_sweet_spots())

    profitable_deals = []

    for deal in candidates:
        title = deal["title"]
        cat = deal.get("category", "default")
        price = deal["price_local"]
        curr = deal["currency"]
        origin = deal["origin_country"]
        store = deal.get("store", "Store")

        # 0. Validación de especificaciones y filtro anti-señuelo
        spec = parse_query_specs(title)
        if curr == "USD":
            corr_p, was_adj, expl = disambiguate_variant_price(title, price, spec)
            if was_adj:
                price = corr_p
                deal["notes"] = f"{deal.get('notes', '')} | {expl}" if deal.get("notes") else expl

        is_val, reason = validate_product_against_specs(title, price, spec)
        if not is_val:
            logger.debug(f"[Scanners] Descartado deal no conforme: {title} -> {reason}")
            continue

        # A. Calcular Landed Cost puesto en Chile
        landed = calculate_landed_cost(
            price_local=price,
            currency=curr,
            category=cat,
            origin_country=origin,
            platform=store,
        )

        # B. Consultar benchmark chileno en SoloTodo con filtro estricto
        search_query = deal.get("search_chile") or title
        chile_item = get_cheapest_in_chile(search_query, category=cat, strict_specs=True)

        if not chile_item or chile_item.get("offer_clp", 0) <= 0:
            continue

        chile_price = chile_item["offer_clp"]

        # C. Evaluar rentabilidad real tras aduanas y flete
        eval_result = evaluate_arbitrage(chile_price, landed)

        # D. Calcular Deal Score contra MSRP si existe baseline canónico
        base = find_hardware_baseline(title)
        deal_score = None
        if base and curr == "USD":
            deal_score = calculate_deal_score(price, base)
        elif base and curr == "EUR":
            deal_score = calculate_deal_score(price * 1.08, base)

        if eval_result["is_profitable"] or (deal_score and deal_score.get("is_extreme_deal")):
            profitable_deals.append(
                {
                    "deal": deal,
                    "landed": landed,
                    "chile_benchmark": chile_item,
                    "eval": eval_result,
                    "deal_score": deal_score,
                }
            )

    # Ordenar por porcentaje de ahorro descendente
    profitable_deals.sort(key=lambda x: x["eval"]["savings_pct"], reverse=True)
    return profitable_deals[:max_results]
