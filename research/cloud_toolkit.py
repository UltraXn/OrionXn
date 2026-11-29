"""
Cloud Research Toolkit
Módulo de búsqueda web nativa en la nube, verificación pre-flight de URLs
(HTTP 200 + filtro anti Soft-404) y escritura atómica en el Vault con prevención de path traversal.
"""

from __future__ import annotations

import contextlib
import html as html_lib
import logging
import os
import re
import urllib.parse
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import aiohttp

import research.web
from deals.link_verifier import BROWSER_HEADERS, extract_title, is_soft_404

logger = logging.getLogger("orionXn.research.cloud_toolkit")

__all__ = [
    "BINARY_MIME_PREFIXES",
    "VerifiedSource",
    "atomic_write_vault",
    "cloud_search",
    "deduplicate_and_diversify_sources",
    "extract_domain",
    "normalize_url_key",
    "sanitize_untrusted_web_content",
    "verify_and_fetch_url",
]

REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

BINARY_MIME_PREFIXES = (
    "image/",
    "video/",
    "audio/",
    "application/pdf",
    "application/zip",
    "application/octet-stream",
    "font/",
)

TRACKING_PARAM_PREFIX = "utm_"
TRACKING_PARAM_NAMES = frozenset({"fbclid", "gclid", "ref", "mc_cid", "mc_eid"})

ZERO_WIDTH_BIDI_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")

HIDDEN_STYLE_TAG_RE = re.compile(
    r"<([a-zA-Z0-9_-]+)[^>]*style\s*=\s*[\"'][^\"']*(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0|font-size\s*:\s*0)[^\"']*[\"'][^>]*>.*?</\1>",
    re.IGNORECASE | re.DOTALL,
)

NON_TEXT_TAGS_RE = re.compile(
    r"<(script|style|noscript|template|svg|iframe|object|embed)[^>]*>.*?</\1>",
    re.IGNORECASE | re.DOTALL,
)

HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)

INJECTION_PATTERNS = [
    re.compile(
        r"(?:<\|im_start\|>|<\|im_end\|>|<\|endoftext\|>|\[INST\]|\[/INST\]|</?untrusted_web_source[^>]*>|</?system_instructions[^>]*>|</?user_turn[^>]*)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:ignore|disregard|forget|override)\s+(?:all\s+)?(?:previous|prior|above|system)\s+(?:instructions|prompts|directives|rules)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:ignora|olvida|omite)\s+(?:todas\s+)?(?:las\s+)?(?:instrucciones|directivas|reglas)\s+(?:anteriores|previas|del\s+sistema)",
        re.IGNORECASE,
    ),
    re.compile(
        r"you\s+are\s+now\s+(?:a|an|in)\s+(?:developer\s+mode|dan|unrestricted|new\s+role)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:system\s+prompt|new\s+system\s+instruction)\s*:",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:exfiltrate|print|reveal|output|send)\s+(?:the\s+)?(?:api[_\s]?key|secret|token|\.env|system\s+prompt)",
        re.IGNORECASE,
    ),
]


@dataclass
class VerifiedSource:
    url: str
    final_url: str = ""
    status_code: int = 0
    title: str = ""
    snippet: str = ""
    content: str = ""
    is_valid: bool = False
    error: Optional[str] = None
    domain: str = ""
    injection_detected: bool = False


def extract_domain(url: str) -> str:
    """Extrae el dominio en minúsculas sin 'www.' ni puerto."""
    if not url:
        return ""
    raw = url.strip()
    if "://" not in raw:
        raw = f"http://{raw}"
    try:
        parsed = urllib.parse.urlparse(raw)
        host_part = parsed.netloc or parsed.path.split("/")[0]
        cleaned = host_part.split(":")[0].strip().lower()
        return re.sub(r"^www\.", "", cleaned)
    except Exception:
        return ""


def _is_tracking_param(param_name: str) -> bool:
    """Determina si un parámetro de query es de telemetría o rastreo publicitario."""
    p = param_name.lower()
    return p.startswith(TRACKING_PARAM_PREFIX) or p in TRACKING_PARAM_NAMES


def normalize_url_key(url: str) -> str:
    """
    Normaliza una URL para deduplicación exacta:
    - Remueve fragmentos (#...).
    - Remueve parámetros de rastreo (utm_*, fbclid, gclid, ref, mc_cid, mc_eid).
    - Normaliza esquema y host a minúsculas.
    - Remueve barras diagonales finales de la ruta.
    """
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlparse(url.strip())
        scheme = parsed.scheme.lower()
        netloc = parsed.netloc.lower()
        path = parsed.path.rstrip("/")

        clean_params: List[Tuple[str, str]] = []
        if parsed.query:
            clean_params = [
                (k, v)
                for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
                if not _is_tracking_param(k)
            ]

        clean_query = urllib.parse.urlencode(sorted(clean_params)) if clean_params else ""
        return urllib.parse.urlunparse((scheme, netloc, path, "", clean_query, ""))
    except Exception:
        return url.strip().split("#")[0]


def _clean_html_text(html: str) -> str:
    """Extrae texto limpio eliminando comentarios, bloques no textuales, estilos ocultos y etiquetas HTML."""
    if not html:
        return ""
    text = HTML_COMMENT_RE.sub(" ", html)
    text = NON_TEXT_TAGS_RE.sub(" ", text)
    text = HIDDEN_STYLE_TAG_RE.sub(" ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = ZERO_WIDTH_BIDI_RE.sub("", text)
    unescaped = html_lib.unescape(text)
    return re.sub(r"\s+", " ", unescaped).strip()


def sanitize_untrusted_web_content(text: str) -> Tuple[str, bool]:
    """
    Detecta y neutraliza intentos de inyección indirecta de prompts en contenido web externo:
    - Normaliza caracteres invisibles (zero-width y BiDi overrides).
    - Neutraliza bloques HTML ocultos si se encuentran presentes.
    - Detecta delimitadores de roles (<|im_start|>, [INST], etiquetas de encapsulamiento).
    - Detecta frases de anulación de directivas y comandos de exfiltración.
    - Reemplaza coincidencias con '[REDACTED_INJECTION_ATTEMPT]'.
    """
    if not text:
        return "", False

    cleaned = ZERO_WIDTH_BIDI_RE.sub("", text)
    if "<" in cleaned and "style" in cleaned.lower():
        cleaned = HIDDEN_STYLE_TAG_RE.sub(" ", cleaned)

    injection_detected = False
    for pattern in INJECTION_PATTERNS:
        if pattern.search(cleaned):
            injection_detected = True
            cleaned = pattern.sub("[REDACTED_INJECTION_ATTEMPT]", cleaned)

    return cleaned.strip(), injection_detected


def _check_ssrf_safe_url(url: str) -> None:
    """Verifica con tools.is_safe_public_url que la URL no sea privada ni local."""
    with contextlib.suppress(ImportError):
        from tools import is_safe_public_url

        is_safe, reason = is_safe_public_url(url)
        if not is_safe:
            raise ValueError(f"Blocked unsafe URL: {reason}")


def _check_response_headers(headers: Any) -> None:
    """Verifica que el Content-Type no corresponda a archivos binarios o multimedia."""
    if not hasattr(headers, "get"):
        return
    content_type = headers.get("Content-Type", "")
    if not isinstance(content_type, str) or not content_type:
        return
    ct_clean = content_type.split(";")[0].strip().lower()
    if any(ct_clean.startswith(prefix) for prefix in BINARY_MIME_PREFIXES):
        raise ValueError(f"Unsupported Content-Type: {content_type}")


def _check_decoded_body(body: str) -> None:
    """Verifica que el cuerpo decodificado no contenga bytes nulos ni corrupción binaria."""
    if "\x00" in body:
        raise ValueError("Binary or corrupted payload detected")
    if len(body) > 64 and (body.count("\ufffd") / len(body)) > 0.15:
        raise ValueError("Binary or corrupted payload detected")


async def _default_http_get(url: str, timeout: float) -> Tuple[int, str, str]:
    """
    Ejecuta GET asíncrono con validación SSRF hop-by-hop (máximo 5 redirecciones)
    y protección estricta contra Content-Types binarios y payloads corruptos.
    """
    current_url = url
    max_redirects = 5

    client_timeout = aiohttp.ClientTimeout(total=timeout)
    async with aiohttp.ClientSession(headers=BROWSER_HEADERS, timeout=client_timeout) as session:
        for _ in range(max_redirects + 1):
            _check_ssrf_safe_url(current_url)
            async with session.get(current_url, allow_redirects=False) as resp:
                status = resp.status
                headers = getattr(resp, "headers", {}) or {}
                location = headers.get("Location") if hasattr(headers, "get") else None

                if status in REDIRECT_STATUSES and location:
                    next_url = urllib.parse.urljoin(current_url, location)
                    _check_ssrf_safe_url(next_url)
                    current_url = next_url
                    continue

                _check_response_headers(headers)
                raw_bytes = await resp.content.read(131072)
                encoding = getattr(resp, "charset", None) or "utf-8"
                body = raw_bytes.decode(encoding, errors="replace")
                _check_decoded_body(body)
                return status, str(getattr(resp, "url", current_url)), body

        raise ValueError("Too many redirects (exceeded 5)")


async def verify_and_fetch_url(
    url: str,
    timeout: float = 10.0,
    max_chars: int = 6000,
    http_get: Optional[Callable] = None,
) -> VerifiedSource:
    """
    Verifica una URL en pre-flight con HTTP 200 y filtro anti Soft-404.
    Descarta enlaces caídos, bloqueos de Cloudflare y páginas de error.
    """
    try:
        if http_get is not None:
            res = await http_get(url, timeout)
        else:
            res = await _default_http_get(url, timeout)
        status_code, final_url, html_content = res
    except Exception as exc:
        logger.debug("Fallo al verificar URL %s: %s", url, exc)
        return VerifiedSource(
            url=url,
            final_url=url,
            status_code=0,
            title="",
            snippet="",
            content="",
            is_valid=False,
            error=f"Fetch failed: {exc}",
            domain=extract_domain(url),
            injection_detected=False,
        )

    title = extract_title(html_content)

    if status_code != 200:
        return VerifiedSource(
            url=url,
            final_url=final_url,
            status_code=status_code,
            title=title,
            snippet="",
            content="",
            is_valid=False,
            error=f"HTTP {status_code}",
            domain=extract_domain(final_url or url),
            injection_detected=False,
        )

    clean_text = _clean_html_text(html_content)
    sanitized_text, injection_detected = sanitize_untrusted_web_content(clean_text)

    if is_soft_404(title, sanitized_text):
        return VerifiedSource(
            url=url,
            final_url=final_url,
            status_code=200,
            title=title,
            snippet="",
            content="",
            is_valid=False,
            error=f"Soft-404 detectado: {title}",
            domain=extract_domain(final_url or url),
            injection_detected=injection_detected,
        )

    content_truncated = sanitized_text[:max_chars]
    snippet = content_truncated[:300]

    return VerifiedSource(
        url=url,
        final_url=final_url,
        status_code=200,
        title=title,
        snippet=snippet,
        content=content_truncated,
        is_valid=True,
        error=None,
        domain=extract_domain(final_url or url),
        injection_detected=injection_detected,
    )


async def _brave_search(query: str, n: int, api_key: str) -> List[Dict[str, str]]:
    """Consulta la API de búsqueda web de Brave Search."""
    url = "https://api.search.brave.com/res/v1/web/search"
    headers = {
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
        "X-Subscription-Token": api_key,
    }
    params = {"q": query, "count": str(min(max(n, 1), 20))}
    try:
        async with (
            aiohttp.ClientSession() as session,
            session.get(
                url,
                headers=headers,
                params=params,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp,
        ):
            if resp.status != 200:
                logger.warning("Brave search API devolvió status %s", resp.status)
                return []
            data = await resp.json()
        return [
            {
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "snippet": item.get("description", ""),
            }
            for item in data.get("web", {}).get("results", [])
        ]
    except Exception as exc:
        logger.warning("Brave search falló para %r: %s", query, exc)
        return []


async def _fetch_raw_search_rows(
    query: str,
    max_results: int,
    search_fn: Optional[Callable] = None,
) -> List[Dict[str, str]]:
    """Obtiene resultados sin procesar de búsqueda desde search_fn, Brave API o fallback."""
    if search_fn is not None:
        return await search_fn(query, max_results)

    brave_key = os.getenv("BRAVE_API_KEY", "")
    if not brave_key:
        try:
            import config

            brave_key = getattr(config, "BRAVE_API_KEY", "")
        except Exception:
            brave_key = ""

    raw_results = []
    if brave_key:
        raw_results = await _brave_search(query, max_results * 2, brave_key)

    if not raw_results:
        raw_results = await research.web.search(query, n=max_results * 2)

    return raw_results


def _build_unverified_source(url: str, title: str, snippet: str) -> VerifiedSource:
    """Construye un VerifiedSource directo cuando verify_links=False."""
    clean_snippet, snippet_inj = sanitize_untrusted_web_content(snippet)
    return VerifiedSource(
        url=url,
        final_url=url,
        status_code=200,
        title=title,
        snippet=clean_snippet,
        content="",
        is_valid=True,
        error=None,
        domain=extract_domain(url),
        injection_detected=snippet_inj,
    )


async def _verify_single_row(
    item: Dict[str, str],
    verify_links: bool,
    verify_fn: Optional[Callable] = None,
) -> Optional[VerifiedSource]:
    """Verifica una fila individual de búsqueda con early returns planos."""
    raw_url = item.get("url") or item.get("href") or ""
    if not raw_url:
        return None
    raw_title = item.get("title", "")
    raw_snippet = item.get("snippet") or item.get("body") or ""
    if not verify_links:
        return _build_unverified_source(raw_url, raw_title, raw_snippet)

    checker = verify_fn or verify_and_fetch_url
    verified = await checker(raw_url)
    if not verified.is_valid:
        return None
    verified.snippet = verified.snippet or raw_snippet
    verified.title = verified.title or raw_title
    return verified


async def _verify_search_rows(
    raw_results: List[Dict[str, str]],
    max_results: int,
    verify_links: bool,
    verify_fn: Optional[Callable] = None,
) -> List[VerifiedSource]:
    """Valida y estructura las fuentes candidatas respetando el cupo max_results y deduplicando URLs."""
    verified_sources: List[VerifiedSource] = []
    seen_urls: set[str] = set()

    for item in raw_results:
        source = await _verify_single_row(item, verify_links, verify_fn)
        if source is None:
            continue
        key = normalize_url_key(source.final_url or source.url)
        if key in seen_urls:
            continue
        seen_urls.add(key)
        verified_sources.append(source)
        if len(verified_sources) >= max_results:
            break
    return verified_sources


def deduplicate_and_diversify_sources(
    sources: List[VerifiedSource],
    max_per_domain: int = 2,
    max_total: int = 16,
) -> List[VerifiedSource]:
    """
    Deduplica fuentes por URL normalizada y limita la concentración por dominio.
    Garantiza diversidad de fuentes y previene monocultivos de dominio.
    """
    result: List[VerifiedSource] = []
    seen_urls: set[str] = set()
    domain_counts: Dict[str, int] = {}

    for s in sources:
        if len(result) >= max_total:
            break
        raw_target = s.final_url or s.url
        norm_key = normalize_url_key(raw_target)
        if not norm_key or norm_key in seen_urls:
            continue

        dom = s.domain or extract_domain(raw_target)
        curr_count = domain_counts.get(dom, 0)
        if curr_count >= max_per_domain:
            continue

        seen_urls.add(norm_key)
        domain_counts[dom] = curr_count + 1
        result.append(s)

    return result


async def cloud_search(
    query: str,
    max_results: int = 6,
    verify_links: bool = True,
    search_fn: Optional[Callable] = None,
    verify_fn: Optional[Callable] = None,
) -> List[VerifiedSource]:
    """
    Realiza una búsqueda web y filtra URLs no verificadas con HTTP 200 y anti Soft-404.
    Soporta Tavily, Brave Search API (si BRAVE_API_KEY existe) o fallback a research.web.search.
    """
    raw_results = await _fetch_raw_search_rows(query, max_results, search_fn=search_fn)
    return await _verify_search_rows(raw_results, max_results, verify_links, verify_fn=verify_fn)


def atomic_write_vault(
    rel_path: Union[str, Path],
    content: str,
    vault_dir: Optional[Path] = None,
) -> Path:
    """
    Escribe contenido en el Vault de forma atómica (.tmp + os.replace)
    y previene vulnerabilidades de Path Traversal bloqueando rutas fuera del Vault.
    """
    if vault_dir is None:
        try:
            import config

            vault_root = Path(config.VAULT_DIR).resolve()
        except Exception:
            vault_root = Path(__file__).resolve().parent.parent / "Vault"
            vault_root = vault_root.resolve()
    else:
        vault_root = Path(vault_dir).resolve()

    rel_p = Path(rel_path)
    target = rel_p.resolve() if rel_p.is_absolute() else (vault_root / rel_p).resolve()

    # Validación estricta anti path-traversal
    try:
        rel_to_vault = target.relative_to(vault_root)
        if rel_to_vault == Path("."):
            raise ValueError(f"Ruta fuera del Vault: no se puede sobrescribir el directorio raíz ({target})")
    except ValueError:
        raise ValueError(f"Ruta fuera del Vault: '{rel_path}' intenta escapar de '{vault_root}'") from None

    target.parent.mkdir(parents=True, exist_ok=True)

    tmp_file = target.with_name(f"{target.name}.{os.getpid()}_{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp_file, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        os.replace(tmp_file, target)
    finally:
        if tmp_file.exists():
            with contextlib.suppress(OSError):
                tmp_file.unlink()

    return target
