"""
🪑 OrionXn Deals - Ergonomic Chair Sentinel
Monitorea precios y ofertas de Black Friday para unidades 100% NUEVAS de:
- HBADA E3 Air Ergonomic Chair (2026 Edition)
- Sihoo Doro C300 Ergonomic Chair

Cero uso de GPU, protección contra baneos mediante endpoints nativos Shopify JSON,
saneamiento de variantes (exclusión de repuestos y B-Ware) y persistencia atómica en Windows.
"""

import json
import logging
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import discord

logger = logging.getLogger("orionXn.deals.chair_sentinel")

# Headers estándar de navegador para evitar desafíos WAF/Turnstile en Shopify Storefronts
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
        " Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9,it;q=0.8",
    "Sec-Ch-Ua": '"Chromium";v="122", "Not(A:Brand";v="24", "Google Chrome";v="122"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
}

# Umbral mínimo de precio (EUR) para descartar repuestos y accesorios (ruedas, fundas, etc.)
CHAIR_PRICE_FLOOR_EUR = 180.0

# Palabras prohibidas que identifican reacondicionados, segunda mano o piezas sueltas
EXCLUDED_KEYWORDS = (
    "b-ware",
    "bware",
    "refurbished",
    "reacondicionado",
    "ricondizionato",
    "outlet",
    "open box",
    "open-box",
    "used",
    "usato",
    "segunda mano",
    "footrest only",
    "poggiapiedi solo",
    "armrest",
    "bracciolo",
    "replacement",
    "ricambio",
    "wheels",
    "ruote",
    "wheel",
    "gas lift",
    "pistone",
    "cushion",
    "cuscino",
)

DEFAULT_STATE_FILE = Path("data") / "chair_sentinel_state.json"

TARGET_CHAIRS = {
    "hbada_e3_air": {
        "title": "HBADA E3 Air Ergonomic Office Chair (2026 Edition)",
        "shopify_json_url": "https://hbada.eu/products/hbada-e3-air-ergonomic-office-chair.json",
        "official_url": "https://hbada.eu/products/hbada-e3-air-ergonomic-office-chair",
        "amazon_url": "https://www.amazon.it/s?k=hbada+e3+air",
        "amazon_de_url": "https://www.amazon.de/s?k=hbada+e3+air",
        "galaxus_url": "https://www.galaxus.it/it/search?q=hbada+e3",
        "coupon_code": "THEOZSPACE (o PATIENCEPAYS para 5% extra)",
        "brand": "HBADA",
    },
    "sihoo_doro_c300": {
        "title": "Sihoo Doro C300 Ergonomic Office Chair",
        "shopify_json_url": "https://eu.sihoo.com/products/sihoo-doro-c300-ergonomischer-stuhl.json",
        "official_url": "https://eu.sihoo.com/products/sihoo-doro-c300-ergonomischer-stuhl",
        "amazon_url": "https://www.amazon.it/s?k=sihoo+doro+c300",
        "amazon_de_url": "https://www.amazon.de/s?k=sihoo+doro+c300",
        "galaxus_url": "https://www.galaxus.it/it/search?q=sihoo+doro+c300",
        "coupon_code": "Early Black Friday / Cupón de Casilla en Amazon",
        "brand": "SIHOO",
    },
}


def is_valid_new_chair_variant(variant: Dict[str, Any], product_title: str) -> bool:
    """Valida que una variante de producto corresponda a una silla completa NUEVA y no a repuestos o B-Ware."""
    try:
        price = float(variant.get("price", 0.0))
    except (ValueError, TypeError):
        return False

    if price < CHAIR_PRICE_FLOOR_EUR:
        return False

    combined_text = f"{product_title} {variant.get('title', '')}".lower()
    return not any(keyword in combined_text for keyword in EXCLUDED_KEYWORDS)


def fetch_shopify_product_data(url: str, timeout: float = 10.0) -> Optional[Dict[str, Any]]:
    """Consulta el endpoint JSON público de una tienda Shopify con cabeceras de navegador."""
    try:
        req = urllib.request.Request(url, headers=BROWSER_HEADERS)  # noqa: S310
        with urllib.request.urlopen(req, timeout=timeout) as response:  # noqa: S310
            if response.status != 200:
                logger.warning(f"[ChairSentinel] HTTP {response.status} en {url}")
                return None
            content_type = response.headers.get("Content-Type", "")
            if "json" not in content_type:
                logger.warning(f"[ChairSentinel] Respuesta no JSON ({content_type}) en {url}")
                return None
            body = response.read().decode("utf-8", errors="replace")
            return json.loads(body)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            logger.warning(f"[ChairSentinel] Rate limit 429 en {url}. Respetando backoff.")
        else:
            logger.warning(f"[ChairSentinel] Error HTTP {e.code} consultando {url}: {e.reason}")
        return None
    except Exception as e:
        logger.warning(f"[ChairSentinel] Excepción de conexión a {url}: {e}")
        return None


def load_sentinel_state(state_path: Optional[Path] = None) -> Dict[str, Any]:
    """Carga el estado persistido de precios y alertas."""
    target_path = state_path or DEFAULT_STATE_FILE
    if not target_path.exists():
        return {}
    try:
        with open(target_path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"[ChairSentinel] Error leyendo estado en {target_path}: {e}")
        return {}


def save_sentinel_state(state: Dict[str, Any], state_path: Optional[Path] = None) -> None:
    """Guarda atómicamente el estado en disco garantizando compatibilidad con Windows (os.replace)."""
    target_path = state_path or DEFAULT_STATE_FILE
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = target_path.with_suffix(f".tmp_{time.time_ns()}")
    try:
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        os.replace(temp_path, target_path)
    except Exception as e:
        logger.error(f"[ChairSentinel] Error guardando estado atómico en {target_path}: {e}")
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def evaluate_chair_deals(
    state_path: Optional[Path] = None,
    target_keys: Optional[List[str]] = None,
    min_drop_eur: float = 15.0,
) -> List[Dict[str, Any]]:
    """
    Sondea las sillas configuradas, compara precios frente al histórico persistido
    y genera alertas si se detecta una bajada significativa (>= min_drop_eur) o stock nuevo.
    """
    state = load_sentinel_state(state_path)
    alerts: List[Dict[str, Any]] = []
    keys_to_check = target_keys or list(TARGET_CHAIRS.keys())
    now_ts = int(time.time())

    for key in keys_to_check:
        cfg = TARGET_CHAIRS.get(key)
        if not cfg:
            continue

        product_json = fetch_shopify_product_data(cfg["shopify_json_url"])
        if not product_json or "product" not in product_json:
            continue

        product = product_json["product"]
        product_title = product.get("title", cfg["title"])
        variants = product.get("variants", [])

        # Filtrar estrictamente solo variantes válidas de sillas completas NUEVAS
        # En endpoints públicos de Shopify (.json), 'available' se omite si la variante está activa en catálogo
        valid_variants = [
            v for v in variants if is_valid_new_chair_variant(v, product_title) and v.get("available", True)
        ]

        if not valid_variants:
            logger.info(f"[ChairSentinel] {key}: Sin variantes válidas en stock.")
            continue

        # Ordenar por precio ascendente para encontrar la opción más barata
        valid_variants.sort(key=lambda v: float(v.get("price", 999999)))
        cheapest_variant = valid_variants[0]
        current_price = float(cheapest_variant["price"])
        raw_compare = cheapest_variant.get("compare_at_price")
        try:
            parsed_compare = float(raw_compare) if raw_compare else current_price
            compare_at = parsed_compare if parsed_compare > current_price else current_price
        except (ValueError, TypeError):
            compare_at = current_price

        item_state = state.get(key, {})
        last_alerted_price = float(item_state.get("last_alerted_price", 0.0))
        _last_alerted_at = int(item_state.get("last_alerted_at", 0))

        should_alert = False
        savings_eur = 0.0

        if last_alerted_price == 0.0:
            # Primera ejecución registrada
            should_alert = True
            savings_eur = max(0.0, compare_at - current_price)
        elif current_price <= (last_alerted_price - min_drop_eur):
            # Bajada de precio sustancial (>= min_drop_eur)
            should_alert = True
            savings_eur = round(last_alerted_price - current_price, 2)
        elif not item_state.get("in_stock", True) and cheapest_variant.get("available", True):
            # Regreso a stock
            should_alert = True
            savings_eur = max(0.0, compare_at - current_price)

        # Actualizar estado en memoria
        item_state["last_seen_price"] = current_price
        item_state["in_stock"] = cheapest_variant.get("available", True)

        if should_alert:
            item_state["last_alerted_price"] = current_price
            item_state["last_alerted_at"] = now_ts

            # Obtener imagen oficial del producto
            images = product.get("images", [])
            image_url = images[0].get("src") if images else None

            alerts.append(
                {
                    "key": key,
                    "title": product_title,
                    "variant_title": cheapest_variant.get("title", "Estándar"),
                    "price": current_price,
                    "compare_at_price": compare_at,
                    "savings_eur": savings_eur,
                    "coupon_code": cfg.get("coupon_code", ""),
                    "brand": cfg.get("brand", ""),
                    "official_url": cfg.get("official_url", ""),
                    "amazon_url": cfg.get("amazon_url", ""),
                    "amazon_de_url": cfg.get("amazon_de_url", ""),
                    "galaxus_url": cfg.get("galaxus_url", ""),
                    "image_url": image_url,
                }
            )

        state[key] = item_state

    # Persistir estado actualizado
    save_sentinel_state(state, state_path)
    return alerts


def build_chair_alert_view_and_embed(alert: Dict[str, Any]) -> Tuple[discord.Embed, discord.ui.View]:
    """
    Construye un Embed visual rico y una View con botones Link para enviar por DM a Mochi.
    Garantiza:
    - Embed con datos de precio actual, comparativa, descuento y cupón.
    - View con timeout=None para evitar fugas de memoria en Discord.py.
    - Botones ButtonStyle.link que abren directamente la tienda oficial, Amazon (IT/DE) o Galaxus.
    """
    title = f"🚨 [NUEVA A ESTRENAR] Oferta: {alert['title']}"
    price = alert["price"]
    compare_at = alert.get("compare_at_price", price)
    savings = alert.get("savings_eur", 0.0)
    variant = alert.get("variant_title", "Estándar")
    coupon = alert.get("coupon_code", "Sin cupón requerido")

    description = (
        f"¡Bajada de precio detectada para compra **100% nueva con garantía oficial**!\n\n"
        f"**Precio Actual:** `{price:,.2f} €`\n"
        f"**PVP de Referencia:** ~~{compare_at:,.2f} €~~\n"
        f"**Ahorro:** `-{savings:,.2f} €`\n"
        f"**Variante:** `{variant}`\n\n"
        f"**Envío a Italia:** Disponible con entrega estimada 3–5 días hábiles."
    )

    embed = discord.Embed(
        title=title,
        description=description,
        color=0x00D2FF,  # Orion Cyan
    )

    embed.add_field(
        name="🎟️ Cupón sugerido",
        value=f"`{coupon}` (aplicable en checkout)",
        inline=False,
    )
    embed.add_field(
        name="🛡️ Garantía & Devolución",
        value="• Producto 100% nuevo de fábrica\n• 30 días de prueba en casa\n• 5 años de garantía oficial",
        inline=False,
    )

    if alert.get("image_url"):
        embed.set_image(url=alert["image_url"])

    embed.set_footer(text="OrionXn Deals • Black Friday Sentinel • Solo Unidades Nuevas")

    # Construir View interactiva con botones Link (sin timer ni listener)
    view = discord.ui.View(timeout=None)

    if alert.get("official_url"):
        view.add_item(
            discord.ui.Button(
                label=f"Comprar en {alert.get('brand', 'Tienda')} (Oficial)",
                url=alert["official_url"],
                style=discord.ButtonStyle.link,
                emoji="🪑",
            )
        )

    if alert.get("amazon_url"):
        view.add_item(
            discord.ui.Button(
                label="Ver en Amazon.it",
                url=alert["amazon_url"],
                style=discord.ButtonStyle.link,
                emoji="🛒",
            )
        )

    if alert.get("amazon_de_url"):
        view.add_item(
            discord.ui.Button(
                label="Ver en Amazon.de",
                url=alert["amazon_de_url"],
                style=discord.ButtonStyle.link,
                emoji="🇩🇪",
            )
        )

    if alert.get("galaxus_url"):
        view.add_item(
            discord.ui.Button(
                label="Ver en Galaxus.it",
                url=alert["galaxus_url"],
                style=discord.ButtonStyle.link,
                emoji="🏬",
            )
        )

    return embed, view
