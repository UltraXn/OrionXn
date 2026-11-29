"""Ofertas publicadas como posts de LinkedIn ("¡Estamos buscando…!", "We're hiring…").

Dos entradas, ninguna usa la cuenta del Creador:
  - parse_post(): texto de un post (pegado por el Creador o el resumen de un buscador) → JobPosting.
  - fetch_linkedin_posts(): busca posts públicos en linkedin.com/posts con el buscador de orion
    (Tavily si hay TAVILY_API_KEY, si no DuckDuckGo). Los buscadores los indexan con 1 a 3 días
    de atraso y solo ven los posts públicos.
El texto del post es de terceros: pasa por posting_guard antes de llegar al LLM. Un post casi
nunca trae formulario propio, así que la postulación queda manual salvo que enlace a un ATS.
"""

from __future__ import annotations

import asyncio
import hashlib
import html as html_lib
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from careers.models import JobPosting
from careers.posting_guard import guard

logger = logging.getLogger("orionXn.careers.posts")

SOURCE = "linkedin_post"
DESC_MAX = 6000
# El radar consulta posts como mucho una vez cada POSTS_EVERY_HOURS por consulta (cuida la cuota de Tavily)
POSTS_EVERY_HOURS = float(os.getenv("JOB_POSTS_EVERY_HOURS", "6") or 6)
POSTS_MAX_QUERIES = 5

_HIRING = re.compile(
    r"(estamos buscando|buscamos|estamos contratando|contratando|nos encontramos en (?:la )?b[uú]squeda|"
    r"en b[uú]squeda de|b[uú]squeda laboral|vacante|oportunidad laboral|¡oportunidad|sumate|s[uú]mate|"
    r"we(?:'|’)re hiring|we are hiring|now hiring|#hiring|\bhiring\b|looking for|join our team|open position)",
    re.I,
)
_ROLE = re.compile(
    r"(developer|engineer|desarrollador(?:a)?|ingenier[oa]|programador(?:a)?|full ?-?stack|back-?end|front-?end|"
    r"devops|\bsre\b|data (?:engineer|scientist|analyst)|tech lead|arquitect[oa]|\bqa\b|software)",
    re.I,
)
_TITLE_DECOR = re.compile(r"[✨⭐🌟💥🔥🚀💼👉👇📢📣🎉*_|]+")
_TITLE_AFTER = re.compile(
    r"(?:estamos buscando|buscamos|en b[uú]squeda de|looking for|we(?:'|’)re hiring|we are hiring|hiring)\s*"
    r"(?:(?:un|una|a|an|our|nuestro|nuestra|next|new|nuevo|nueva)\s+)?[:\-–]?\s*(.{3,110}?)"
    r"(?=\s+(?:para|to|que|who|with|con|in|en|y|and)\b|[.!¡\n]|$)",
    re.I,
)
_SENIORITY = re.compile(
    r"\b(semi[ -]?senior|ssr|senior|sr|junior|jr|lead|staff|principal|mid[ -]?level|trainee)\b", re.I
)
_REMOTE = re.compile(r"\b(remoto|remota|remote|100% remote|home ?office|teletrabajo|work from home|wfh)\b", re.I)
_ONSITE = re.compile(r"\b(presencial|on-?site|in-office|en oficina)\b", re.I)
_MD_LINK = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")
_URL = re.compile(r"https?://[^\s)<>\]\"']+")
_HASHTAG = re.compile(r"#([A-Za-zÁÉÍÓÚáéíóúÑñ0-9+.]{2,30})")
_COMPANY = re.compile(
    r"(?:plataforma de|empresa|compañ[ií]a|company|startup|cliente|client|at|join)\s+"
    r"([A-Z][\w&\-]*(?:\.(?:io|ai|com|co|dev|app))?(?:\s+[A-Z][\w&\-]*(?:\.(?:io|ai|com|co|dev|app))?){0,3})"
)
_NOT_COMPANY = {"caba", "buenos", "chile", "argentina", "latam", "remote", "remoto", "linkedin", "our", "the"}
# Restos de la interfaz de LinkedIn cuando el Creador copia un post desde el navegador
_CHROME_LINE = re.compile(
    r"^(seguir|follow|conectar|connect|• ?\d+(?:er|º|st|nd|rd|th)?\+?|\d+(?:er|º|st|nd|rd|th)\+?|"
    r"ver más|see more|…más|\.\.\.more|editado|edited|promocionado|promoted)$",
    re.I,
)
_ES_MONTHS = {
    "ene": 1,
    "feb": 2,
    "mar": 3,
    "abr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "ago": 8,
    "sep": 9,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dic": 12,
}
_EN_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_ATS_HOSTS = ("greenhouse.io", "lever.co", "workable.com", "ashbyhq.com", "getonbrd.com", "getonbrd.cl")


def is_job_post(text: str) -> bool:
    return bool(_HIRING.search(text or "") and _ROLE.search(text or ""))


def _clean_title(raw: str) -> str:
    t = _TITLE_DECOR.sub(" ", raw)
    t = re.sub(r"[^\w\s()/+#.&,-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" -–:,.")
    return t[:100]


def _title(text: str) -> str:
    # 1) El rol suele ir destacado entre emojis o asteriscos: ✨Full Stack Developer (Semi Senior)✨
    for m in re.finditer(r"(?:✨|\*\*|\*|⭐|🌟)\s*([^✨*⭐🌟\n]{3,110}?)\s*(?:✨|\*\*|\*|⭐|🌟)", text):
        if _ROLE.search(m.group(1)):
            return _clean_title(m.group(1))
    # 2) Lo que sigue a "buscamos…", "we're hiring…"
    for m in _TITLE_AFTER.finditer(text):
        cand = _clean_title(m.group(1))
        if _ROLE.search(cand):
            return cand
    # 3) La primera línea que nombra un rol
    for line in text.splitlines():
        if _ROLE.search(line):
            return _clean_title(line)
    return ""


def _company(text: str) -> str:
    for m in _COMPANY.finditer(text):
        name = m.group(1).strip(" .,")
        if name.split()[0].lower() not in _NOT_COMPANY:
            return name[:60]
    return ""


def _posted_at(text: str, now: datetime) -> str:
    for line in text.splitlines()[:12]:
        line = line.strip().lower().rstrip(".")
        m = re.fullmatch(r"(\d{1,2}) de ([a-z]+)\.?(?: de (\d{4}))?", line)
        month = m and (_ES_MONTHS.get(m.group(2)[:4]) or _ES_MONTHS.get(m.group(2)[:3]))
        if month:
            year = int(m.group(3) or now.year)
            d = datetime(year, month, int(m.group(1)), tzinfo=timezone.utc)
            if d > now + timedelta(days=1) and not m.group(3):
                d = d.replace(year=year - 1)
            return d.isoformat()
        m = re.fullmatch(r"([a-z]{3})\w* (\d{1,2})(?:, (\d{4}))?", line)
        if m and m.group(1) in _EN_MONTHS:
            d = datetime(int(m.group(3) or now.year), _EN_MONTHS[m.group(1)], int(m.group(2)), tzinfo=timezone.utc)
            if d > now + timedelta(days=1) and not m.group(3):
                d = d.replace(year=d.year - 1)
            return d.isoformat()
        m = re.fullmatch(r"(\d{1,2}) ?(h|hr|hrs|d|día|días|sem|w|wk|mes|mo)\b.*", line)
        if m:
            n, unit = int(m.group(1)), m.group(2)
            days = {
                "h": 0,
                "hr": 0,
                "hrs": 0,
                "d": n,
                "día": n,
                "días": n,
                "sem": 7 * n,
                "w": 7 * n,
                "wk": 7 * n,
                "mes": 30 * n,
                "mo": 30 * n,
            }[unit]
            return (now - timedelta(days=days)).replace(microsecond=0).isoformat()
    return ""


def _links(raw: str) -> List[str]:
    urls = [u.rstrip(".,;") for u in _URL.findall(raw)]
    keep = []
    for u in urls:
        host, path = (urlparse(u).hostname or "").lower(), urlparse(u).path
        if host.endswith("linkedin.com") and not path.startswith("/jobs/"):
            continue  # perfiles, hashtags y búsquedas de LinkedIn no son el enlace para postular
        if u not in keep:
            keep.append(u)
    return keep


def parse_post(raw: str, url: str = "", author: str = "", now: Optional[datetime] = None) -> Optional[JobPosting]:
    """Texto de un post → JobPosting, o None si no es una oferta (falta el 'buscamos' o el rol)."""
    now = now or datetime.now(timezone.utc)
    raw = html_lib.unescape(raw or "")
    links = _links(raw)
    if not author:
        m = re.search(r"\[([^\]]{3,80})\]\(https?://[^)]*linkedin\.com/in/", raw)
        author = m.group(1).strip() if m else ""
    plain = _MD_LINK.sub(lambda m: m.group(1), raw)
    text, findings = guard(plain, "text")
    lines = [ln for ln in text.splitlines() if not _CHROME_LINE.match(ln.strip())]
    if author and lines and lines[0].strip() == author:
        lines = lines[1:]
    body = "\n".join(lines).strip()
    if not is_job_post(body):
        return None
    title = _title(body)
    if not title:
        return None

    remote: Optional[bool] = None
    if _REMOTE.search(body):
        remote = True
    elif _ONSITE.search(body):
        remote = False
    apply_url = next((u for u in links if any((urlparse(u).hostname or "").endswith(h) for h in _ATS_HOSTS)), "")
    apply_url = apply_url or (links[0] if links else "")
    # Si el post enlaza a un ATS conocido, esa es la oferta (Rigel puede llenarla); si no, el post
    job_url = (
        apply_url
        if apply_url and any((urlparse(apply_url).hostname or "").endswith(h) for h in _ATS_HOSTS)
        else (url or apply_url)
    )
    m = re.search(r"(?:activity|ugcPost|share)[-:](\d{8,})", url or "")
    ext_id = m.group(1) if m else hashlib.sha1(body[:400].encode("utf-8"), usedforsecurity=False).hexdigest()[:16]
    company = _company(body) or (f"{author} (post)" if author else "Post de LinkedIn")
    seniority = ", ".join(dict.fromkeys(s.lower() for s in _SENIORITY.findall(title + "\n" + body[:600])))
    tags = list(dict.fromkeys(t.lower() for t in _HASHTAG.findall(raw)))[:15]

    extra = [f"Post de LinkedIn de {author}." if author else "Post de LinkedIn."]
    if url:
        extra.append(f"Post: {url}")
    if apply_url:
        extra.append(f"Enlace para postular: {apply_url}")
    description = (body + "\n\n" + "\n".join(extra))[:DESC_MAX]
    return JobPosting(
        source=SOURCE,
        ext_id=ext_id,
        title=title,
        company=company,
        url=job_url,
        remote=remote,
        seniority=seniority,
        posted_at=_posted_at(text, now),
        tags=tags,
        description=description,
        guard_verdict=findings.get("verdict", ""),
    )


# ---------------------------------------------------------------------------
# Búsqueda de posts públicos
# ---------------------------------------------------------------------------
_last_run: Dict[str, float] = {}


def _author_from_title(title: str) -> str:
    m = re.match(r"\s*(.{2,80}?)\s+(?:on|en) LinkedIn\b", title or "")
    if m:
        return m.group(1).strip()
    m = re.match(r"\s*(.{2,80}?)(?:’s|'s) Post\b", title or "")
    return m.group(1).strip() if m else ""


def parse_search_results(results: List[Dict[str, Any]], now: Optional[datetime] = None) -> List[JobPosting]:
    """Resultados del buscador ({url|href, title, content|body}) → ofertas. Ignora lo que no es un post."""
    jobs, seen = [], set()
    for r in results or []:
        url = str(r.get("url") or r.get("href") or "")
        path = urlparse(url).path
        if not (urlparse(url).hostname or "").endswith("linkedin.com") or not path.startswith(
            ("/posts/", "/feed/update/")
        ):
            continue
        title = str(r.get("title") or "")
        content = str(r.get("content") or r.get("body") or "")
        author = _author_from_title(title)
        headline = re.sub(r"^.*?(?:on|en) LinkedIn\s*[:|-]\s*", "", title)
        headline = re.sub(
            r"\s*[|·-]\s*\d+\s+(?:comments?|comentarios?|reactions?|reacciones?)\b.*$", "", headline, flags=re.I
        )
        job = parse_post(f"{headline}\n{content}", url=url, author=author, now=now)
        if job and job.key not in seen:
            seen.add(job.key)
            jobs.append(job)
    return jobs


def _search_query(query: str) -> str:
    return f'("hiring" OR "buscando" OR "buscamos" OR "contratando") "{query}" (remote OR remoto)'


async def _tavily(query: str, max_results: int, api_key: str) -> List[Dict[str, Any]]:
    import aiohttp

    from orion_tools.http_pool import get_shared_http_session

    session = await get_shared_http_session()
    payload = {
        "api_key": api_key,
        "query": _search_query(query),
        "max_results": max_results,
        "include_domains": ["linkedin.com"],
        "time_range": "week",
        "search_depth": "basic",
    }
    async with session.post(
        "https://api.tavily.com/search", json=payload, timeout=aiohttp.ClientTimeout(total=15)
    ) as resp:
        if resp.status >= 400:
            raise RuntimeError(f"Tavily HTTP {resp.status}")
        data = await resp.json(content_type=None)
    return list(data.get("results") or [])


def _ddg(query: str, max_results: int) -> List[Dict[str, Any]]:
    try:
        from duckduckgo_search import DDGS
    except ImportError:
        from ddgs import DDGS  # type: ignore
    with DDGS() as ddgs:
        return list(
            ddgs.text(f"site:linkedin.com/posts {_search_query(query)}", timelimit="w", max_results=max_results)
        )


_tavily_cooldown_until: float = 0.0


async def fetch_linkedin_posts(query: str, max_results: int = 10, *, force: bool = False) -> List[JobPosting]:
    """Posts públicos de la última semana que ofrecen un puesto para `query`. Nunca abre LinkedIn."""
    global _tavily_cooldown_until
    if not force and time.time() - _last_run.get(query, 0) < POSTS_EVERY_HOURS * 3600:
        return []

    try:
        import config

        api_key = getattr(config, "TAVILY_API_KEY", "") or ""
    except ImportError:
        api_key = os.getenv("TAVILY_API_KEY", "")

    provider_succeeded = False
    results: List[Dict[str, Any]] = []
    if api_key and time.time() >= _tavily_cooldown_until:
        try:
            results = await _tavily(query, max_results, api_key)
            provider_succeeded = True
        except Exception as e:
            err_msg = str(e)
            if "432" in err_msg or "429" in err_msg or "limit" in err_msg.lower():
                _tavily_cooldown_until = time.time() + 7200.0  # 2 horas de cooldown
                logger.warning(
                    "[careers.posts] Tavily cuota agotada o rate limit (%s). "
                    "Activando cooldown de 2h y usando fallback de DuckDuckGo.",
                    err_msg,
                )
            else:
                logger.warning("[careers.posts] Error en Tavily (%s). Usando fallback de DuckDuckGo.", err_msg)
            results = []

    if not results:
        try:
            results = await asyncio.to_thread(_ddg, query, max_results)
            provider_succeeded = True
        except Exception as e:
            logger.warning("[careers.posts] Fallo en fallback de DuckDuckGo para '%s': %s", query, e)
            results = []

    if provider_succeeded:
        _last_run[query] = time.time()

    return parse_search_results(results)
