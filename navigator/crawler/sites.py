"""
Perfiles de extracción específicos para marketplaces comunes (MercadoLibre, Facebook Marketplace, Genérico).
"""

import re
from typing import Any, Dict, List, Optional

from bs4 import BeautifulSoup


def parse_price(text: str) -> tuple[Optional[float], str]:
    """Extrae valor numérico y moneda aproximada de un texto de precio."""
    if not text:
        return None, "USD"

    clean = text.replace("\xa0", " ").strip()
    upper = clean.upper()

    # Extraer dígitos
    num_str = re.sub(r"[^\d.,]", "", clean)
    if not num_str:
        return None, "USD"

    # Determinar moneda
    if "US$" in upper or "USD" in upper:
        currency = "USD"
    elif "CLP" in upper or "CHILEN" in upper:
        currency = "CLP"
    elif "ARS" in upper:
        currency = "ARS"
    elif "€" in clean or "EUR" in upper:
        currency = "EUR"
    elif "R$" in upper or "BRL" in upper:
        currency = "BRL"
    elif "$" in clean:
        currency = "CLP" if "." in clean or re.search(r"\$\s*\d{4,}", clean) else "USD"
    else:
        # Sin símbolo explícito: si usa separador de miles con punto (ej: 450.000) o > 4 dígitos, suele ser CLP en sitios locales
        currency = "CLP" if "." in clean and len(clean.split(".")[-1]) == 3 else "USD"

    # Normalizar separadores decimales/miles
    if "," in num_str and "." in num_str:
        if num_str.rfind(",") > num_str.rfind("."):
            # Estilo europeo: 1.250,50
            num_str = num_str.replace(".", "").replace(",", ".")
        else:
            # Estilo US: 1,250.50
            num_str = num_str.replace(",", "")
    elif "." in num_str:
        parts = num_str.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            # Separador de miles (ej: 350.000)
            num_str = num_str.replace(".", "")
    elif "," in num_str:
        parts = num_str.split(",")
        num_str = num_str.replace(",", ".") if len(parts) == 2 and len(parts[1]) <= 2 else num_str.replace(",", "")

    try:
        val = float(num_str)
        return val, currency
    except ValueError:
        return None, currency


def extract_mercadolibre(html: str) -> List[Dict[str, Any]]:
    """Extrae listings de una página de resultados de MercadoLibre."""
    soup = BeautifulSoup(html, "html.parser")
    items = []

    # Selectores típicos de MercadoLibre (lista y grilla)
    containers = soup.select("li.ui-search-layout__item, div.ui-search-result, div.poly-card")

    for c in containers:
        # Título y URL
        title_el = c.select_one("h2.ui-search-item__title, a.ui-search-link, h2.poly-box, a.poly-component__title")
        if not title_el:
            continue
        title = title_el.get_text(strip=True)
        link = title_el.get("href") or (
            title_el.parent.get("href") if title_el.parent and title_el.parent.name == "a" else ""
        )
        if not link:
            link_el = c.select_one(
                "a[href*='/MLA-'], a[href*='/MLC-'], a[href*='/MLM-'], a[href*='/MLU-'], a.poly-component__title"
            )
            if link_el:
                link = link_el.get("href", "")

        # Precio
        price_el = c.select_one("span.andes-money-amount__fraction, span.price-tag-fraction, div.poly-price__current")
        price_text = price_el.get_text(strip=True) if price_el else ""
        price_val, currency = parse_price(price_text)

        # Ubicación / Vendedor
        seller_el = c.select_one(
            "span.ui-search-item__group__element.ui-search-item__seller-info, span.poly-component__seller"
        )
        seller = seller_el.get_text(strip=True) if seller_el else None

        location_el = c.select_one(
            "span.ui-search-item__group__element.ui-search-item__location, span.poly-component__location"
        )
        location = location_el.get_text(strip=True) if location_el else None

        # Imagen
        img_el = c.select_one("img.ui-search-result-image__element, img.poly-component__picture")
        img_url = (img_el.get("data-src") or img_el.get("src")) if img_el else None

        # Snippet compacto
        raw_text = f"Título: {title} | Precio: {price_val} {currency} | Vendedor: {seller or 'N/A'} | Ubicación: {location or 'N/A'}"

        items.append(
            {
                "title": title,
                "price": price_val,
                "currency": currency,
                "url": str(link or ""),
                "seller": seller,
                "location": location,
                "description_snippet": title,
                "image_url": str(img_url or ""),
                "raw_text": raw_text,
                "metadata": {"site": "mercadolibre"},
            }
        )

    return items


def extract_facebook_marketplace(html: str) -> List[Dict[str, Any]]:
    """Extrae listings de HTML de Facebook Marketplace."""
    soup = BeautifulSoup(html, "html.parser")
    items = []

    # En FB Marketplace los listings suelen estar en contenedores con links a /marketplace/item/
    item_links = soup.select("a[href*='/marketplace/item/']")
    seen_urls = set()

    for a in item_links:
        href = a.get("href", "")
        clean_url = href.split("?")[0] if "?" in href else href
        if clean_url in seen_urls:
            continue
        seen_urls.add(clean_url)

        full_url = f"https://www.facebook.com{clean_url}" if clean_url.startswith("/") else clean_url
        text_content = a.get_text(separator=" | ", strip=True)
        if not text_content:
            continue

        # Parsear líneas de texto del card
        parts = [p.strip() for p in text_content.split("|") if p.strip()]
        price_val, currency = None, "USD"
        title = "Publicación Marketplace"
        location = None

        for part in parts:
            if any(char.isdigit() for char in part) and any(curr in part for curr in ["$", "€", "CLP", "USD", "ARS"]):
                price_val, currency = parse_price(part)
            elif len(part) > 5 and title == "Publicación Marketplace":
                title = part
            elif title != "Publicación Marketplace" and not location and len(part) < 30:
                location = part

        img_el = a.select_one("img")
        img_url = img_el.get("src") if img_el else None

        raw_text = f"Título: {title} | Precio: {price_val} {currency} | Ubicación: {location or 'N/A'} | Contenido: {text_content[:150]}"

        items.append(
            {
                "title": title,
                "price": price_val,
                "currency": currency,
                "url": full_url,
                "seller": None,
                "location": location,
                "description_snippet": text_content[:200],
                "image_url": str(img_url or ""),
                "raw_text": raw_text,
                "metadata": {"site": "facebook_marketplace"},
            }
        )

    return items


def extract_generic_listings(html: str) -> List[Dict[str, Any]]:
    """Extractor universal basado en heurísticas DOM sobre listas, tarjetas o artículos repetidos."""
    soup = BeautifulSoup(html, "html.parser")
    items = []

    # Buscar elementos típicos de tarjetas de e-commerce, servidores y tablas
    cards = soup.select(
        "article, tr, div[class*='card'], div[class*='item'], div[class*='product'], div[class*='server'], div[class*='plan'], div[class*='pricing'], li[class*='item']"
    )

    for c in cards:
        # Debe tener al menos un enlace y algo que parezca precio
        link_el = c.select_one("a[href]")
        if not link_el:
            continue
        href = link_el.get("href", "")
        if not href or href.startswith("#") or href.startswith("javascript:"):
            continue

        text = c.get_text(separator=" ", strip=True)
        # Buscar indicio de precio
        if not re.search(r"[\$€£]|CLP|USD|EUR|\b\d{2,}\s*(pesos|dólares|/mo|/month)", text, re.IGNORECASE):
            continue

        title_el = c.select_one("h1, h2, h3, h4, strong, [class*='title'], [class*='name'], td")
        title = title_el.get_text(strip=True) if title_el else link_el.get_text(strip=True)
        if len(title) < 3:
            continue

        price_val, currency = parse_price(text)
        img_el = c.select_one("img[src]")
        img_url = img_el.get("src") if img_el else None

        items.append(
            {
                "title": title[:100],
                "price": price_val,
                "currency": currency,
                "url": str(href),
                "seller": None,
                "location": None,
                "description_snippet": text[:180],
                "image_url": str(img_url or ""),
                "raw_text": f"Título: {title} | Precio: {price_val} {currency} | Resumen: {text[:120]}",
                "metadata": {"site": "generic"},
            }
        )

    return items
