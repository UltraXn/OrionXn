"""
🛒 OrionXn Deals - eBay Live Deal & Liquidation Engine
Buscador en tiempo real de liquidaciones, open-box y oportunidades extremas en eBay.
Incluye filtros heurísticos anti-scam (cajas vacías, repuestos, pines doblados)
y cálculo de Deal Score con Landed Cost puesto en Chile.
"""

import logging
import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import config
from deals.benchmarks import calculate_deal_score, find_hardware_baseline
from deals.landed_cost import calculate_landed_cost
from deals.specs import parse_query_specs, validate_product_against_specs

logger = logging.getLogger("orionXn.deals.ebay")

# Patrones estrictos de señuelos, estafas y artículos defectuosos en eBay
JUNK_TITLE_PATTERNS = [
    r"\b(box\s*only|solo\s*caja|caja\s*vacia|empty\s*box)\b",
    r"\b(no\s*cpu|no\s*gpu|no\s*processor)\b",
    r"\b(for\s*parts|parts\s*only|para\s*repuesto|repuestos?)\b",
    r"\b(bent\s*pins?|pines?\s*doblados?)\b",
    r"\b(broken|dead|damaged|no\s*post|does\s*not\s*work|not\s*working)\b",
    r"\b(as-is|as\s*is|para\s*reparar)\b",
    r"\b(cooler\s*only|disipador\s*solo|fan\s*only|ventilador\s*solo)\b",
    r"\b(keychain|llavero|sticker|calcomania)\b",
    r"\b(untested|no\s*probado)\b",
    r"\b(read\s*description|leer\s*descripcion)\b",
]

# Regex para extraer precios en dólares de snippets o títulos
PRICE_EXTRACTOR_REGEX = re.compile(
    r"(?:US\s*)?[\$]\s*(?P<price>[0-9]{2,5}(?:\.[0-9]{2})?)",
    re.IGNORECASE,
)


def build_ebay_deal_url(query: str, max_price: Optional[float] = None) -> str:
    """
    Construye una URL oficial de eBay con filtros de alta precisión:
    - LH_BIN=1: Solo 'Buy It Now' (Cómpralo Ya)
    - LH_ItemCondition=1000|1500|2000|2500|3000: Nuevo, Open Box, Refurbished, Usado funcional
      (Excluye explícitamente 7000 = Para piezas / roto)
    - _sop=10: Ordenado por 'Recién publicados' (primer llegado, primer servido)
    """
    clean_q = re.sub(r"(?i)\b(ebay|en ebay|precio|comprar|barato|oferta)\b", "", query).strip() or query.strip()
    enc_q = urllib.parse.quote_plus(clean_q)
    url = f"https://www.ebay.com/sch/i.html?_nkw={enc_q}&LH_BIN=1&LH_ItemCondition=1000%7C1500%7C2000%7C2500%7C3000&_sop=10"
    if max_price and max_price > 0:
        url += f"&_udhi={max_price:.2f}"
    return url


def is_valid_genuine_listing(title: str, query: str = "") -> Tuple[bool, str]:
    """
    Valida heurísticamente que una publicación de eBay corresponda al producto genuino
    y no a una caja vacía, piezas rotas o variantes señuelo.
    """
    t_lower = title.lower()

    # 1. Filtro Anti-Junk / Anti-Scam
    for pat in JUNK_TITLE_PATTERNS:
        if re.search(pat, t_lower, re.IGNORECASE):
            return False, f"Descartado por señuelo o daño: detectado patrón '{pat}' en título."

    # 2. Validación de especificaciones físicas y de socket
    if query:
        spec = parse_query_specs(query)
        # Extraer precio preliminar si viene en título para chequeo de piso
        m_p = PRICE_EXTRACTOR_REGEX.search(title)
        price_val = float(m_p.group("price")) if m_p else 100.0
        is_val, reason = validate_product_against_specs(title, price_val, spec)
        if not is_val:
            return False, f"Incompatible con especificación solicitada: {reason}"

    return True, "OK"


async def search_ebay_live_deals(query: str, max_results: int = 5) -> List[Dict[str, Any]]:
    """
    Consulta en vivo listados de eBay para encontrar ofertas activas y liquidaciones.
    Utiliza Tavily API para saltar protecciones anti-bot de Akamai y extraer URLs / precios reales.
    """
    results: List[Dict[str, Any]] = []
    tavily_key = getattr(config, "TAVILY_API_KEY", "")
    baseline = find_hardware_baseline(query)

    clean_query = re.sub(r"(?i)\b(ebay|en ebay|precio|comprar|barato|oferta)\b", "", query).strip() or query.strip()

    if tavily_key:
        try:
            import aiohttp

            tavily_query = f'"{clean_query}" site:ebay.com/itm "USD"'
            payload = {
                "api_key": tavily_key,
                "query": tavily_query,
                "max_results": max_results * 2,
                "search_depth": "advanced",
            }
            async with (
                aiohttp.ClientSession() as session,
                session.post("https://api.tavily.com/search", json=payload, timeout=12) as resp,
            ):
                if resp.status == 200:
                    data = await resp.json()
                    for item in data.get("results", []):
                        url = item.get("url", "")
                        if "ebay.com/itm" not in url:
                            continue

                        title = item.get("title", "")
                        snippet = item.get("content", "")

                        # Validar título
                        is_gen, _ = is_valid_genuine_listing(f"{title} {snippet}", query=clean_query)
                        if not is_gen:
                            continue

                        # Intentar extraer precio de la publicación
                        price_match = PRICE_EXTRACTOR_REGEX.search(f"{title} {snippet}")
                        price_usd = float(price_match.group("price")) if price_match else None

                        # Si no pudimos extraer el precio del snippet, pero tenemos baseline,
                        # podemos dejar el link verificado para inspección
                        deal_score_data = None
                        landed_data = None
                        if price_usd and baseline:
                            deal_score_data = calculate_deal_score(price_usd, baseline)
                            landed_data = calculate_landed_cost(
                                price_local=price_usd,
                                currency="USD",
                                category=baseline["category"],
                                origin_country="US",
                                platform="eBay",
                            )

                        clean_url = url.split("?")[0]
                        results.append(
                            {
                                "title": title.replace(" - eBay", "").strip(),
                                "url": clean_url,
                                "price_usd": price_usd,
                                "snippet": snippet[:200],
                                "deal_score": deal_score_data,
                                "landed": landed_data,
                                "store": "eBay (EE.UU.)",
                                "country": "US",
                                "flag": "🇺🇸",
                            }
                        )

                        if len(results) >= max_results:
                            break
        except Exception as e:
            logger.warning(f"[search_ebay_live_deals] Error consultando Tavily: {e}")

    # Ordenar resultados: primero los que tienen TIER_S o TIER_A, luego por precio menor
    def sort_key(x):
        tier = x.get("deal_score", {}).get("tier", "TIER_C") if x.get("deal_score") else "TIER_Z"
        tier_order = {"TIER_S": 0, "TIER_A": 1, "TIER_B": 2, "TIER_C": 3, "TIER_F": 4, "TIER_Z": 5}
        price = x.get("price_usd") or 999999.0
        return (tier_order.get(tier, 5), price)

    results.sort(key=sort_key)
    return results
