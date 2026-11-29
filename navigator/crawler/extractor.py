"""
Extractor de listings para Orion Marketplace Crawler.
Normaliza resultados en objetos `Listing` tipados y compactos.
"""

import hashlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from .sites import extract_facebook_marketplace, extract_generic_listings, extract_mercadolibre


@dataclass
class Listing:
    title: str
    price: Optional[float]
    currency: str
    url: str
    seller: Optional[str] = None
    location: Optional[str] = None
    description_snippet: str = ""
    image_url: Optional[str] = None
    raw_text: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        """Hash determinista del listing para deduplicación."""
        if self.url and not self.url.startswith("#"):
            # Usar path normalizado de URL
            parsed = urlparse(self.url)
            clean_url = f"{parsed.netloc}{parsed.path}".rstrip("/")
            return hashlib.sha256(clean_url.encode("utf-8")).hexdigest()[:16]
        content = f"{self.title}_{self.price}_{self.location}"
        return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]

    def to_compact_text(self) -> str:
        """Genera el texto compacto óptimo para alimentar el SLM (mínimo tokens)."""
        parts = [f"Artículo: {self.title}"]
        if self.price is not None:
            parts.append(f"Precio: {self.price:,.0f} {self.currency}")
        if self.location:
            parts.append(f"Ubicación: {self.location}")
        if self.seller:
            parts.append(f"Vendedor: {self.seller}")
        if self.description_snippet and self.description_snippet != self.title:
            parts.append(f"Detalle: {self.description_snippet[:100]}")
        return " | ".join(parts)


def detect_site(url: str) -> str:
    """Infiere el sitio a partir de la URL."""
    low = url.lower()
    if "mercadolibre." in low or "mercadolibre.cl" in low or "mercadolibre.com" in low:
        return "mercadolibre"
    if "facebook.com/marketplace" in low:
        return "facebook_marketplace"
    return "generic"


def extract_listings_from_html(html: str, site_or_url: Optional[str] = None) -> List[Listing]:
    """
    Parsea HTML y retorna una lista de Listings únicos.
    Detecta automáticamente el sitio según la URL o permite forzarlo.
    """
    site = "generic"
    if site_or_url:
        site = detect_site(site_or_url) if ("." in site_or_url or "/" in site_or_url) else site_or_url

    raw_items: List[Dict[str, Any]] = []
    if site == "mercadolibre":
        raw_items = extract_mercadolibre(html)
    elif site == "facebook_marketplace":
        raw_items = extract_facebook_marketplace(html)

    # Si el extractor específico no obtuvo resultados o es genérico, intentar genérico
    if not raw_items:
        raw_items = extract_generic_listings(html)

    listings: List[Listing] = []
    seen_ids = set()

    for item in raw_items:
        l = Listing(
            title=item.get("title", "Sin título"),
            price=item.get("price"),
            currency=item.get("currency", "USD"),
            url=item.get("url", ""),
            seller=item.get("seller"),
            location=item.get("location"),
            description_snippet=item.get("description_snippet", ""),
            image_url=item.get("image_url"),
            raw_text=item.get("raw_text", ""),
            metadata=item.get("metadata", {}),
        )
        if l.id not in seen_ids:
            seen_ids.add(l.id)
            listings.append(l)

    return listings
