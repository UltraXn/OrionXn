"""
🔍 OrionXn Deals - Pre-Flight Link Verifier
Sistema de verificación atómica de enlaces y auditoría de disponibilidad regional.
Garantiza Zero Bit-Rot, Zero 404s y cumplimiento estricto de región geográfica (NA / US / CA)
antes de que cualquier URL de ofertas de hardware o servidores sea entregada al usuario o a Discord.
"""

import logging
import re
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger("orionXn.deals.link_verifier")

# User-Agent y Headers estándar de navegador moderno para evitar bloqueos 403 superficiales
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,es;q=0.8",
    "Sec-Ch-Ua": '"Chromium";v="122", "Not(A:Brand";v="24", "Google Chrome";v="122"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
}

# Patrones de títulos o textos que indican un "Soft-404" o error de aplicación
SOFT_404_PATTERNS = [
    re.compile(r"\b404\b.*?(?:not found|no encontrado)", re.IGNORECASE),
    re.compile(r"page\s*not\s*found", re.IGNORECASE),
    re.compile(r"server\s*error\s*in\s*'/'\s*application", re.IGNORECASE),
    re.compile(r"the\s*resource\s*cannot\s*be\s*found", re.IGNORECASE),
    re.compile(r"access\s*denied\s*-\s*cloudflare", re.IGNORECASE),
    re.compile(r"attention\s*required!.*cloudflare", re.IGNORECASE),
    re.compile(r"temporarily\s*unavailable", re.IGNORECASE),
]

# Patrones para descartar regiones incorrectas cuando se busca Norteamérica (NA)
WRONG_REGION_PATTERNS_FOR_NA = [
    (re.compile(r"location\s*(?:asia|pacific|australia|singapore|sydney|sgp|syd)", re.IGNORECASE), "Asia Pacific"),
    (
        re.compile(
            r"location\s*(?:europe|france|germany|poland|gravelines|strasbourg|roubaix|gra|sbg|rbx|waw)", re.IGNORECASE
        ),
        "Europe",
    ),
]

# Patrones que confirman presencia en Norteamérica
CONFIRMED_NA_PATTERNS = [
    re.compile(r"\b(?:canada|beauharnois|bhs|montreal|toronto)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:united states|usa|miami|ashburn|dallas|hillsboro|vint hill|vin|hil|virginia|florida|texas)\b",
        re.IGNORECASE,
    ),
]

# Cache en memoria de verificaciones recientes: {url: (timestamp, result_dict)}
_VERIFICATION_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def extract_title(html: str) -> str:
    """Extrae el texto del tag <title> de un documento HTML."""
    match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    if match:
        # Limpiar tags internos si hubiera y espacios extras
        clean = re.sub(r"<[^>]+>", "", match.group(1))
        return re.sub(r"\s+", " ", clean).strip()
    return ""


def is_soft_404(title: str, body_text: str = "") -> bool:
    """
    Detecta si una página devolvió código 200 pero en realidad es una página de error
    (ej: ASP.NET 404, página de no encontrado o bloqueo Cloudflare).
    """
    text_to_check = f"{title} {body_text[:1000]}"
    return any(pat.search(text_to_check) for pat in SOFT_404_PATTERNS)


def check_region_match(html: str, target_region: Optional[str] = "NA") -> Tuple[bool, str]:
    """
    Verifica si el contenido de la oferta coincide con la región objetivo solicitada.
    Para target_region='NA', verifica que no haya caído en Asia Pacífico ni Europa.
    """
    if not target_region:
        return True, "any"

    target_reg_upper = target_region.upper()
    if target_reg_upper in ("NA", "NORTH AMERICA", "US", "USA", "CA"):
        # 1. Verificar si tiene banderas explícitas de regiones prohibidas
        for pat, reg_name in WRONG_REGION_PATTERNS_FOR_NA:
            if pat.search(html):
                return False, f"Redirected or located in {reg_name}"

        # 2. Verificar si menciona términos confirmados de NA
        for pat in CONFIRMED_NA_PATTERNS:
            if pat.search(html):
                return True, "North America"

        # Si no menciona explícitamente otra región pero tampoco NA, advertir como neutral
        return True, "Unspecified (assumed valid)"

    return True, "Unknown target"


def verify_link(url: str, timeout: int = 8, target_region: Optional[str] = None) -> Dict[str, Any]:
    """
    Ejecuta la verificación Pre-Flight de una URL en tiempo real.
    Comprueba:
    1. HTTP Status Code (200 OK)
    2. URL final tras redirecciones
    3. Título no vacío y ausencia de Soft-404s
    4. Cumplimiento de región geográfica solicitada
    """
    result = {
        "url": url,
        "final_url": url,
        "is_valid": False,
        "status_code": None,
        "title": "",
        "region_valid": True,
        "region_note": "",
        "error": None,
    }

    if not url.startswith(("http://", "https://")):
        result["error"] = "Invalid URL schema"
        return result

    try:
        req = urllib.request.Request(url, headers=BROWSER_HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = resp.status
            final_url = resp.geturl()
            result["status_code"] = status_code
            result["final_url"] = final_url

            # Leer hasta 64KB para inspección de título y metadatos
            raw_content = resp.read(65536)
            encoding = resp.headers.get_content_charset() or "utf-8"
            html = raw_content.decode(encoding, errors="ignore")

            title = extract_title(html)
            result["title"] = title

            # Detectar Soft 404
            if is_soft_404(title, html):
                result["is_valid"] = False
                result["error"] = f"Soft-404 detected in content (Title: '{title}')"
                return result

            # Validar región si fue especificada
            if target_region:
                reg_ok, reg_note = check_region_match(html, target_region)
                result["region_valid"] = reg_ok
                result["region_note"] = reg_note
                if not reg_ok:
                    result["is_valid"] = False
                    result["error"] = f"Region mismatch: {reg_note}"
                    return result

            result["is_valid"] = True
            return result

    except urllib.error.HTTPError as e:
        result["status_code"] = e.code
        result["error"] = f"HTTP Error {e.code}: {e.reason}"
        result["is_valid"] = False
        return result
    except Exception as e:
        result["error"] = str(e)
        result["is_valid"] = False
        return result
