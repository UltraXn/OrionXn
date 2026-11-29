"""careers/link_verifier.py — Verificador pre-flight de disponibilidad de ofertas laborales.

Garantiza Zero Bit-Rot, Zero 404s y detección temprana de vacantes expiradas, cerradas o cubiertas
antes de alertar al Creador, consumir tokens LLM o preparar paquetes de postulación.

Detecta:
1. Códigos HTTP de error (404 Not Found, 410 Gone, 5xx Server Error).
2. Redirecciones a índices generales de empleo (e.g. /careers, /jobs) cuando la URL original tenía slug/id específico.
3. Soft-404s y frases explícitas de empleo cerrado/reclamado en portales ATS
   (e.g. "Position Not Found", "Role Has Been Claimed", "No Longer Available", "Ya no se aceptan solicitudes").
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from typing import Dict, Optional, Tuple
from urllib.parse import urlparse

import aiohttp

logger = logging.getLogger("orionXn.careers.link_verifier")

# User-Agent y headers estándar de navegador moderno
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,es;q=0.8",
    "Sec-Ch-Ua": '"Chromium";v="124", "Google Chrome";v="124"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
}

# Patrones de texto que indican que la vacante está cerrada, cubierta o expirada
CLOSED_JOB_PATTERNS = [
    # Inglés: Portales ATS, Sequoia Connect, Greenhouse, Lever, Workday, etc.
    re.compile(r"position\s*not\s*found", re.IGNORECASE),
    re.compile(r"role\s*has\s*been\s*claimed", re.IGNORECASE),
    re.compile(r"(?:this\s*)?position\s*is\s*(?:no\s*longer|currently\s*not)\s*available", re.IGNORECASE),
    re.compile(r"this\s*particular\s*position\s*is\s*unavailable", re.IGNORECASE),
    re.compile(r"our\s*apologies\s*[\u2013\-]\s*this\s*position\s*is\s*no\s*longer\s*available", re.IGNORECASE),
    re.compile(r"no\s*longer\s*available", re.IGNORECASE),
    re.compile(r"no\s*longer\s*accepting\s*applications", re.IGNORECASE),
    re.compile(r"not\s*accepting\s*applications", re.IGNORECASE),
    re.compile(r"job\s*(?:posting\s*)?(?:is\s*)?closed", re.IGNORECASE),
    re.compile(r"job\s*(?:posting\s*)?has\s*expired", re.IGNORECASE),
    re.compile(r"this\s*job\s*has\s*expired", re.IGNORECASE),
    re.compile(r"posting\s*has\s*expired", re.IGNORECASE),
    re.compile(r"job\s*is\s*no\s*longer\s*open", re.IGNORECASE),
    re.compile(r"job\s*not\s*found", re.IGNORECASE),
    re.compile(r"listing\s*not\s*found", re.IGNORECASE),
    re.compile(r"(?:this\s*)?role\s*has\s*been\s*filled", re.IGNORECASE),
    re.compile(r"(?:this\s*)?position\s*has\s*been\s*filled", re.IGNORECASE),
    re.compile(r"vacancy\s*has\s*been\s*filled", re.IGNORECASE),
    re.compile(r"this\s*vacancy\s*is\s*closed", re.IGNORECASE),
    re.compile(r"the\s*job\s*you\s*are\s*looking\s*for\s*(?:is\s*no\s*longer|has\s*been)", re.IGNORECASE),
    re.compile(r"we\s*invite\s*you\s*to\s*use\s*our\s*searchwidget", re.IGNORECASE),
    re.compile(r"closed-job__flavor", re.IGNORECASE),  # LinkedIn marker
    # Español: GetOnBrd, portales locales y empresas hispanas
    re.compile(r"ya\s*no\s*se\s*aceptan\s*solicitudes", re.IGNORECASE),
    re.compile(r"ya\s*no\s*acepta\s*solicitudes", re.IGNORECASE),
    re.compile(r"esta\s*oferta\s*(?:de\s*empleo\s*)?ha\s*finalizado", re.IGNORECASE),
    re.compile(r"oferta\s*finalizada", re.IGNORECASE),
    re.compile(r"oferta\s*(?:de\s*empleo\s*)?no\s*disponible", re.IGNORECASE),
    re.compile(r"esta\s*vacante\s*ya\s*no\s*est[aá]\s*disponible", re.IGNORECASE),
    re.compile(r"esta\s*posici[oó]n\s*ya\s*no\s*est[aá]\s*disponible", re.IGNORECASE),
    re.compile(r"posici[oó]n\s*no\s*encontrada", re.IGNORECASE),
    re.compile(r"puesto\s*no\s*encontrado", re.IGNORECASE),
    re.compile(r"vacante\s*no\s*disponible", re.IGNORECASE),
    re.compile(r"vacante\s*cerrada", re.IGNORECASE),
    re.compile(r"el\s*puesto\s*ha\s*sido\s*cubierto", re.IGNORECASE),
    re.compile(r"puesto\s*cubierto", re.IGNORECASE),
    re.compile(r"proceso\s*(?:de\s*selecci[oó]n\s*)?cerrado", re.IGNORECASE),
    # Soft-404 genéricos
    re.compile(r"\b404\b.*?(?:not found|no encontrado)", re.IGNORECASE),
    re.compile(r"page\s*not\s*found", re.IGNORECASE),
    re.compile(r"p[aá]gina\s*no\s*encontrada", re.IGNORECASE),
    re.compile(r"recurso\s*no\s*encontrado", re.IGNORECASE),
    re.compile(r"server\s*error\s*in\s*'/'\s*application", re.IGNORECASE),
    re.compile(r"the\s*resource\s*cannot\s*be\s*found", re.IGNORECASE),
]

# Rutas estándar de índice general de carreras a donde redirigen cuando la oferta expiró
GENERIC_CAREERS_PATHS = {
    "",
    "/",
    "/careers",
    "/careers/",
    "/jobs",
    "/jobs/",
    "/job-search",
    "/job-openings",
    "/vacantes",
    "/vacantes/",
    "/trabaja-con-nosotros",
    "/en/careers",
    "/es/carreras",
    "/openings",
    "/openings/",
}

# Cache en memoria: {url: (timestamp, is_available, reason)}
_AVAILABILITY_CACHE: Dict[str, Tuple[float, bool, str]] = {}
CACHE_TTL_CLOSED = 3600.0  # 1 hora para ofertas cerradas
CACHE_TTL_ACTIVE = 900.0  # 15 minutos para ofertas activas


def extract_title(html: str) -> str:
    """Extrae y limpia el tag <title> de un documento HTML."""
    match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    if match:
        clean = re.sub(r"<[^>]+>", "", match.group(1))
        return re.sub(r"\s+", " ", clean).strip()
    return ""


def is_job_closed(title: str, body_text: str = "") -> Tuple[bool, str]:
    """Evalúa si el título o los primeros 32KB de contenido indican que la vacante está cerrada."""
    sample = f"{title} {body_text[:32768]}"
    for pat in CLOSED_JOB_PATTERNS:
        match = pat.search(sample)
        if match:
            return True, match.group(0).strip()
    return False, ""


def is_redirected_to_generic_index(orig_url: str, final_url: str) -> bool:
    """Detecta si una URL con ID/slug específico fue redirigida a la página principal de empleos."""
    if not orig_url or not final_url:
        return False
    orig_parsed = urlparse(orig_url)
    final_parsed = urlparse(final_url)

    # Si la URL original tenía query (?id=...) o una ruta con >= 2 segmentos de job
    orig_path_clean = orig_parsed.path.rstrip("/").lower()
    final_path_clean = final_parsed.path.rstrip("/").lower()

    if orig_path_clean == final_path_clean and orig_parsed.query == final_parsed.query:
        return False

    orig_has_slug = bool(orig_parsed.query) or len([p for p in orig_parsed.path.split("/") if p]) >= 2
    return bool(
        orig_has_slug
        and not final_parsed.query
        and (final_path_clean in GENERIC_CAREERS_PATHS or final_path_clean.endswith(("/careers", "/jobs", "/vacantes")))
    )


DUMMY_HOSTS = {"example.com", "example.org", "example.net", "localhost", "127.0.0.1", "x"}


def is_verification_enabled() -> bool:
    """Indica si la verificación de disponibilidad está habilitada en este entorno."""
    val = os.getenv("JOB_VERIFY_LINKS")
    if val is not None:
        return val.strip().lower() not in ("0", "false", "no", "off")
    # En entorno de pytest, no consultar la red pública viva salvo que se active explícitamente
    return "PYTEST_CURRENT_TEST" not in os.environ


def clear_cache() -> None:
    """Limpia el cache de disponibilidad."""
    _AVAILABILITY_CACHE.clear()


async def check_job_availability(
    url: str,
    timeout_s: float = 7.0,
    session: Optional[aiohttp.ClientSession] = None,
) -> Tuple[bool, str]:
    """Verificación atómica en tiempo real de si una oferta de trabajo sigue activa.

    Devuelve: (is_available, motivo_o_detalle)
    """
    clean_url = (url or "").strip()
    if not clean_url or not clean_url.startswith(("http://", "https://")):
        return False, "URL inválida o vacía"

    if session is None:
        if not is_verification_enabled():
            return True, "verification_disabled"

        parsed = urlparse(clean_url)
        if (parsed.hostname or "").lower() in DUMMY_HOSTS:
            return True, "dummy_test_host"

    now = time.time()
    cached = _AVAILABILITY_CACHE.get(clean_url)
    if cached:
        ts, is_avail, reason = cached
        ttl = CACHE_TTL_CLOSED if not is_avail else CACHE_TTL_ACTIVE
        if now - ts < ttl:
            return is_avail, reason

    # Obtener sesión
    close_session = False
    if session is None:
        try:
            from orion_tools.http_pool import get_shared_http_session

            session = await get_shared_http_session()
        except Exception:
            connector = aiohttp.TCPConnector(limit=16)
            session = aiohttp.ClientSession(connector=connector)
            close_session = True

    try:
        timeout = aiohttp.ClientTimeout(total=timeout_s, connect=3.5)
        async with session.get(
            clean_url,
            headers=BROWSER_HEADERS,
            timeout=timeout,
            allow_redirects=True,
            max_redirects=5,
        ) as resp:
            status = resp.status
            final_url = str(resp.url)

            # 1. Códigos de error HTTP claros
            if status in (404, 410):
                reason = f"HTTP {status} (oferta no encontrada o eliminada)"
                _AVAILABILITY_CACHE[clean_url] = (now, False, reason)
                return False, reason

            if status >= 500:
                reason = f"HTTP {status} (error en servidor de la empresa)"
                _AVAILABILITY_CACHE[clean_url] = (now, False, reason)
                return False, reason

            # 2. Redirección a índice genérico de empleos (Soft redirect)
            if is_redirected_to_generic_index(clean_url, final_url):
                reason = f"Redirigido a índice general de vacantes ({final_url})"
                _AVAILABILITY_CACHE[clean_url] = (now, False, reason)
                return False, reason

            # 3. Leer contenido HTML (hasta 64KB)
            raw_body = await resp.read()
            encoding = resp.charset or "utf-8"
            html_text = raw_body[:65536].decode(encoding, errors="replace")

            title = extract_title(html_text)

            # 4. Chequeo de texto de vacante cerrada o Soft-404
            closed, snippet = is_job_closed(title, html_text)
            if closed:
                reason = f"Vacante cerrada/expirada detectada en portal: '{snippet}'"
                _AVAILABILITY_CACHE[clean_url] = (now, False, reason)
                return False, reason

            _AVAILABILITY_CACHE[clean_url] = (now, True, "ok")
            return True, "ok"

    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        # En caso de fallo de conexión o timeout severo hacia el portal
        reason = f"Fallo de conexión o timeout ({type(e).__name__}): {e}"
        logger.debug("[link_verifier] Error al verificar %s: %s", clean_url, reason)
        # No cacheamos errores de conexión efímeros por tiempo largo
        return False, reason
    except Exception as e:
        reason = f"Error inesperado al verificar URL: {e}"
        logger.warning("[link_verifier] Excepción verificando %s: %s", clean_url, e)
        return False, reason
    finally:
        if close_session and session and not session.closed:
            await session.close()
