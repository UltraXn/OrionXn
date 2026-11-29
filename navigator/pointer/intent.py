"""
Sirius Pointer — Compilador de Intención Universal.
Analiza la solicitud en lenguaje natural y extrae:
- Modo de caza (deals, infrastructure, research, general)
- Restricciones numéricas (precio mínimo/máximo, año, RAM, etc.)
- Palabras clave requeridas y negativas
- Fuentes o URLs sugeridas
"""

import contextlib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class PointerQuery:
    raw_query: str
    target_subject: str
    mode: str = "general"  # "deals", "infrastructure", "research", "general"
    currency: str = "USD"
    max_price: Optional[float] = None
    min_price: Optional[float] = None
    required_keywords: List[str] = field(default_factory=list)
    negative_keywords: List[str] = field(default_factory=list)
    target_urls: List[str] = field(default_factory=list)
    attributes: Dict[str, Any] = field(default_factory=dict)


class IntentCompiler:
    """Compila órdenes en lenguaje natural en especificaciones de búsqueda ejecutables."""

    @staticmethod
    def compile(text: str, override_urls: Optional[List[str]] = None) -> PointerQuery:
        clean_text = text.strip()
        lower = clean_text.lower()

        # 1. Detectar Modo
        mode = "general"
        if any(w in lower for w in ["dedicado", "baremetal", "vps", "hosting", "datacenter", "servidor"]):
            mode = "infrastructure"
        elif any(
            w in lower
            for w in ["precio", "oferta", "comprar", "ganga", "barato", "descuento", "costo", "under", "menos de", "$"]
        ):
            mode = "deals"
        elif any(
            w in lower
            for w in [
                "paper",
                "cve",
                "vulnerabilidad",
                "documentacion",
                "libreria",
                "como hacer",
                "tutorial",
                "investiga",
                "noticias",
            ]
        ):
            mode = "research"

        # 2. Detectar Moneda
        currency = "USD"
        if "clp" in lower or "pesos chilenos" in lower:
            currency = "CLP"
        elif "ars" in lower or "pesos argentinos" in lower:
            currency = "ARS"
        elif "eur" in lower or "€" in clean_text:
            currency = "EUR"

        # 3. Detectar Restricciones de Precio / Límite
        max_price = None
        min_price = None

        max_match = re.search(r"(?:menos de|max(?:imo)?|bajo|under|<|hasta)\s*[$€]?\s*(\d+(?:[.,]\d+)?)", lower)
        if max_match:
            with contextlib.suppress(ValueError):
                max_price = float(max_match.group(1).replace(",", "."))

        min_match = re.search(r"(?:mas de|min(?:imo)?|desde|over|>)\s*[$€]?\s*(\d+(?:[.,]\d+)?)", lower)
        if min_match:
            with contextlib.suppress(ValueError):
                min_price = float(min_match.group(1).replace(",", "."))

        # 4. Extraer URLs directas si existen en el texto
        extracted_urls = re.findall(r"https?://[^\s<>\"']+", clean_text)
        if override_urls:
            extracted_urls.extend(override_urls)

        # 5. Descarte de señuelos típicos según modo
        negatives = []
        if mode in ["deals", "infrastructure"]:
            negatives = ["caja vacia", "caja", "falla", "para repuesto", "repuesto", "ventilador solo"]
            if mode == "infrastructure" and ("baremetal" in lower or "dedicado" in lower):
                negatives.extend(["vps", "cloud slice", "shared hosting", "hibrido"])

        # 6. Limpieza del sujeto de búsqueda
        subject = clean_text
        for u in extracted_urls:
            subject = subject.replace(u, "")
        subject = re.sub(
            r"\b(busca|encuentra|rastrea|dame|quiero|ofertas? de|precios? de|menos de \d+|bajo \d+|under \d+)\b",
            "",
            subject,
            flags=re.IGNORECASE,
        )
        subject = re.sub(r"\s+", " ", subject).strip()
        if not subject:
            subject = clean_text

        return PointerQuery(
            raw_query=clean_text,
            target_subject=subject,
            mode=mode,
            currency=currency,
            max_price=max_price,
            min_price=min_price,
            negative_keywords=negatives,
            target_urls=extracted_urls,
        )
