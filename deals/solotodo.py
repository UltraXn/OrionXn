"""
🇨🇱 OrionXn Deals - SoloTodo Benchmark Client
Conecta con la API pública de SoloTodo.com para obtener precios reales y vigentes
en el mercado minorista chileno (SP Digital, PC Factory, Falabella, Ripley, etc.).
"""

import contextlib
import json
import logging
import re
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from deals.specs import parse_query_specs, sanitize_solotodo_query, validate_product_against_specs

logger = logging.getLogger("orionXn.deals.solotodo")

SOLOTODO_BASE = "https://api.solotodo.com"
HEADERS = {
    "User-Agent": "OrionXn-DealHunter/1.0",
    "Accept": "application/json",
}

CATEGORY_MAP = {
    "gpu": 2,
    "tarjeta_de_video": 2,
    "cpu": 3,
    "procesador": 3,
    "motherboard": 5,
    "placa_madre": 5,
    "ram": 7,
    "hdd": 8,
    "disco_duro": 8,
    "psu": 9,
    "fuente_de_poder": 9,
    "case": 10,
    "gabinete": 10,
    "ssd": 39,
    "monitor": 4,
    "notebook": 1,
    "laptop": 1,
    "consola": 33,
    "cooler": 12,
    "cooler_cpu": 12,
    "cooler_aio": 12,
    "cooler_air": 12,
    "cpu_coolers": 12,
    "refrigeracion": 12,
    "refrigeracion_liquida": 12,
    "fan": 87,
    "ventilador": 87,
    "audifonos": 50,
    "audifono": 50,
    "headset": 50,
    "headsets": 50,
    "auriculares": 50,
    "auricular": 50,
    "headphones": 50,
    "headphone": 50,
    "mouse": 25,
    "teclado": 11,
    "teclados": 11,
    "keyboard": 11,
    "keyboards": 11,
}

_cache: Dict[str, Any] = {}
CACHE_TTL = 1800  # 30 minutos

# Registro de productos consultados y validados legítimamente desde la API de SoloTodo
_VERIFIED_PRODUCT_IDS: Dict[int, str] = {}


def register_verified_product(prod_id: int, slug: str = "") -> None:
    """Registra un ID de producto y slug verificados directamente desde la API de SoloTodo."""
    if prod_id:
        with contextlib.suppress(ValueError, TypeError):
            _VERIFIED_PRODUCT_IDS[int(prod_id)] = slug.lower().strip()


def is_verified_product_id(prod_id: int, slug: Optional[str] = None) -> bool:
    """Verifica si un ID de producto fue consultado legítimamente desde SoloTodo."""
    try:
        pid = int(prod_id)
    except (ValueError, TypeError):
        return False

    if pid not in _VERIFIED_PRODUCT_IDS:
        return False

    if slug:
        expected = _VERIFIED_PRODUCT_IDS[pid]
        clean_slug = slug.lower().strip()
        if expected and clean_slug and (expected not in clean_slug and clean_slug not in expected):
            return False
    return True


def _resolve_safe_solotodo_url(prod_id_str: str, slug_str: str, label_fallback: str = "") -> Optional[str]:
    try:
        prod_id = int(prod_id_str)
    except ValueError:
        prod_id = None

    if prod_id and is_verified_product_id(prod_id, slug_str):
        return None

    query_candidate = label_fallback.strip()
    if not query_candidate or query_candidate.startswith("http") or len(query_candidate) > 80:
        query_candidate = slug_str.replace("-", " ").replace("_", " ").strip()

    clean_search = re.sub(r"[\[\]\(\)\*\_`]", "", query_candidate).strip()
    if clean_search:
        return f"https://www.solotodo.cl/search?search={urllib.parse.quote_plus(clean_search)}"
    return "https://www.solotodo.cl/search"


def sanitize_solotodo_urls(text: str) -> str:
    """
    Neutraliza URLs de productos inventadas/alucinadas por LLMs en SoloTodo
    (ej: solotodo.cl/products/12318-ath-m50x que resuelve al microondas Whirlpool 12318).
    Convierte cualquier URL de producto no verificada en una URL de búsqueda limpia y segura.
    """
    if not text or "solotodo.cl" not in text:
        return text

    # 1. Enlaces markdown: [Texto](https://www.solotodo.cl/products/ID-slug)
    def _replace_md_solotodo(match):
        safe = _resolve_safe_solotodo_url(match.group(2), match.group(3) or "", match.group(1))
        return match.group(0) if safe is None else f"[{match.group(1)}]({safe})"

    md_pattern = re.compile(
        r"\[([^\]]+)\]\(https?://(?:www\.)?solotodo\.cl/products/(\d+)(?:-([^\)\s]+))?\)", re.IGNORECASE
    )
    sanitized = md_pattern.sub(_replace_md_solotodo, text)

    # 2. URLs directas (no en markdown)
    def _replace_raw_solotodo(match):
        safe = _resolve_safe_solotodo_url(match.group(2), match.group(3) or "")
        if safe is None:
            return match.group(0)
        prefix = match.group(1) or ""
        suffix = match.group(4) or ""
        return f"{prefix}{safe}{suffix}"

    raw_pattern = re.compile(
        r"(<|\()?(?:https?://(?:www\.)?solotodo\.cl/products/(\d+)(?:-([^\s\)>]+))?)(>|\))?", re.IGNORECASE
    )
    return raw_pattern.sub(_replace_raw_solotodo, sanitized)


def _fetch_json(url: str) -> Optional[Dict[str, Any]]:
    now = time.time()
    if url in _cache:
        cached_time, cached_data = _cache[url]
        if now - cached_time < CACHE_TTL:
            return cached_data

    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            _cache[url] = (now, data)
            return data
    except Exception as e:
        logger.error(f"[SoloTodo] Error consultando {url}: {e}")
        return None


def _resolve_solotodo_search_params(
    query: str,
    category_name: Optional[str],
    strict_specs: bool,
    spec: Optional[Dict[str, Any]],
    limit: int,
) -> Tuple[str, Dict[str, Any]]:
    search_term = query
    cat_id = None
    if category_name:
        cat_id = CATEGORY_MAP.get(category_name.lower().strip())
    elif spec and spec.get("category") in CATEGORY_MAP:
        cat_id = CATEGORY_MAP.get(spec["category"])

    if strict_specs and spec and spec.get("category") != "default":
        search_term = sanitize_solotodo_query(spec)

    fetch_limit = max(limit * 5, 25) if strict_specs else limit
    params: Dict[str, Any] = {
        "search": search_term,
        "page_size": fetch_limit,
        "ordering": "offer_price_usd",
    }
    if cat_id:
        params["categories"] = cat_id
    return search_term, params


def _parse_product_entry(
    pe: Dict[str, Any], spec: Optional[Dict[str, Any]], strict_specs: bool
) -> Optional[Dict[str, Any]]:
    prod = pe.get("product", {})
    meta = pe.get("metadata", {})
    name = prod.get("name", "Producto desconocido")
    slug = prod.get("slug", "")
    prod_id = prod.get("id")

    if prod_id:
        register_verified_product(prod_id, slug)

    offer_usd = float(meta.get("offer_price_usd", 0) or 0)
    normal_usd = float(meta.get("normal_price_usd", 0) or 0)

    prices_curr = meta.get("prices_per_currency", [])
    offer_clp = float(prices_curr[0].get("offer_price", 0) or 0) if prices_curr else 0.0
    normal_clp = float(prices_curr[0].get("normal_price", 0) or 0) if prices_curr else 0.0

    if strict_specs and spec:
        is_valid, reason = validate_product_against_specs(name, offer_usd, spec, offer_clp)
        if not is_valid:
            logger.debug(f"[SoloTodo] Descartado producto no compatible con spec: {name} -> {reason}")
            return None

    return {
        "id": prod_id,
        "name": name,
        "slug": slug,
        "url": f"https://www.solotodo.cl/products/{prod_id}-{slug}" if prod_id else "https://www.solotodo.cl",
        "offer_clp": offer_clp,
        "normal_clp": normal_clp,
        "offer_usd": offer_usd,
        "normal_usd": normal_usd,
    }


def search_solotodo(
    query: str, category_name: Optional[str] = None, limit: int = 5, strict_specs: bool = True
) -> List[Dict[str, Any]]:
    """
    Busca productos en SoloTodo y retorna lista ordenada por precio de oferta en CLP,
    con validación estricta de especificaciones para eliminar variantes señuelo.
    """
    spec = parse_query_specs(query) if strict_specs else None
    search_term, params = _resolve_solotodo_search_params(query, category_name, strict_specs, spec, limit)

    url = f"{SOLOTODO_BASE}/products/browse/?{urllib.parse.urlencode(params)}"
    data = _fetch_json(url)
    if not data:
        return []

    raw_candidates = []
    for r in data.get("results", []):
        for pe in r.get("product_entries", []):
            item = _parse_product_entry(pe, spec, strict_specs)
            if item is not None:
                raw_candidates.append(item)

    # Si el filtrado estricto fue muy severo y no dejó resultados, reintentar con query original sin filtro estricto
    if not raw_candidates and strict_specs and search_term != query:
        logger.info(
            f"[SoloTodo] 0 resultados con búsqueda sanitizada '{search_term}', reintentando búsqueda general sin filtro estricto."
        )
        return search_solotodo(query, category_name=category_name, limit=limit, strict_specs=False)

    # Ordenar por offer_clp ascendente
    raw_candidates.sort(key=lambda x: x["offer_clp"] if x["offer_clp"] > 0 else 999999999)
    return raw_candidates[:limit]


def get_cheapest_in_chile(
    product_name: str, category: Optional[str] = None, strict_specs: bool = True
) -> Optional[Dict[str, Any]]:
    """Obtiene el precio más bajo y verificado en Chile para un modelo de producto."""
    items = search_solotodo(product_name, category_name=category, limit=3, strict_specs=strict_specs)
    if not items and strict_specs:
        items = search_solotodo(product_name, limit=3, strict_specs=False)

    if items:
        return items[0]
    return None
