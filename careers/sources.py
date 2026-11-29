"""Fuentes de ofertas laborales. Cada una tiene un parser puro (testeable con fixtures)
y un fetcher async que usa el pool HTTP compartido de orion.

- GetOnBrd: API pública v0 (tech LatAm, salarios en USD/mes).
- Remotive: API pública de remotos. Piden no consultarla más de ~4 veces al día,
  así que se pide el listado completo una vez y se cachea REMOTIVE_TTL_S.
- freehire.me: agregador abierto de ~50 ATS con filtros por región/país.
- LinkedIn: endpoints públicos `jobs-guest` (parser portado de linkedin-search de
  ai-job-search, MIT). Va contra los términos de LinkedIn: solo bajo demanda,
  una página por búsqueda, nunca en el radar periódico.
"""

from __future__ import annotations

import asyncio
import html as html_lib
import json
import logging
import random
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import aiohttp

from careers.models import JobPosting
from careers.posting_guard import guard

logger = logging.getLogger("orionXn.careers.sources")

GETONBRD_SEARCH_URL = "https://www.getonbrd.com/api/v0/search/jobs"
REMOTIVE_URL = "https://remotive.com/api/remote-jobs"
FREEHIRE_SEARCH_URL = "https://freehire.me/api/v1/agent/jobs/search"
LINKEDIN_SEARCH_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
LINKEDIN_DETAIL_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting"
CHILETRABAJOS_SEARCH_URL = "https://www.chiletrabajos.cl/encuentra-un-empleo"
COMPUTRABAJO_SEARCH_URL = "https://cl.computrabajo.com/ofertas-de-trabajo/"
LEVER_COMPANIES_CL = ("fintual", "xepelin")
TEAMTAILOR_COMPANIES_CL = (("Global66", "https://global66.teamtailor.com/jobs.json"),)
CHILE_STARTUPS_TTL_S = 3600

API_UA = "OrionXn-careers/1.0 (+personal job radar)"
BROWSER_UA = "Mozilla/5.0 (compatible; orionxn-careers/1.0)"
DESC_MAX = 6000
REMOTIVE_TTL_S = 6 * 3600

_GETONBRD_SENIORITY = {1: "sin experiencia", 2: "junior", 3: "semi senior", 4: "senior", 5: "experto"}
_GETONBRD_REMOTE = {
    "fully_remote": (True, ""),
    "remote_local": (True, "solo país/zona local"),
    "temporarily_remote": (False, "remoto temporal"),
    "hybrid": (False, "híbrido"),
    "no_remote": (False, ""),
}


class SourceError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
async def _http_get(
    url: str,
    params: Sequence[Tuple[str, Any]] = (),
    *,
    accept: str = "application/json",
    user_agent: str = API_UA,
    timeout_s: float = 15.0,
    retries: int = 2,
) -> Tuple[int, str]:
    """GET con backoff en 429/5xx. Devuelve (status, cuerpo). 404 no es excepción."""
    from orion_tools.http_pool import get_shared_http_session

    session = await get_shared_http_session()
    headers = {"User-Agent": user_agent, "Accept": accept, "Accept-Language": "es-CL,es;q=0.9,en;q=0.8"}
    delay = 0.8
    for attempt in range(retries + 1):
        try:
            async with session.get(
                url, params=list(params), headers=headers, timeout=aiohttp.ClientTimeout(total=timeout_s)
            ) as resp:
                body = await resp.text(errors="replace")
                if resp.status == 429 or resp.status >= 500:
                    if attempt < retries:
                        await asyncio.sleep(delay + random.random() * 0.4)  # noqa: S311
                        delay *= 2
                        continue
                    raise SourceError(f"HTTP {resp.status} en {url}")
                if resp.status != 404 and resp.status >= 400:
                    raise SourceError(f"HTTP {resp.status} en {url}")
                return resp.status, body
        except aiohttp.ClientConnectionError as e:
            # Caída de red: fallar rápido, la fuente se degrada sin colgar la búsqueda
            raise SourceError(f"Sin conexión con {url}: {e}") from e
    raise SourceError(f"Reintentos agotados en {url}")


# ---------------------------------------------------------------------------
# Utilidades de parseo
# ---------------------------------------------------------------------------
def _clean_html_text(raw: str) -> Tuple[str, str]:
    """Texto visible de un HTML/markdown de la oferta + veredicto de posting_guard."""
    if not raw:
        return "", ""
    text, findings = guard(raw, "auto")
    return text[:DESC_MAX], findings.get("verdict", "")


def _txt(value: Any) -> str:
    """Texto plano de un campo de API (algunas devuelven entidades HTML, p. ej. '&amp;')."""
    return html_lib.unescape(str(value or "")).strip()


def _named(items: Any) -> List[str]:
    """Nombres legibles de una relación JSON:API ({'data': [{'id': 2, 'attributes': {'name': ...}}]}).

    GetOnBrd devuelve ids numéricos sin expandir: no sirven para puntuar, se descartan.
    """
    out = []
    for it in ((items or {}).get("data") or []) if isinstance(items, dict) else []:
        if not isinstance(it, dict):
            continue
        name = (it.get("attributes") or {}).get("name") or it.get("id")
        if isinstance(name, str) and name.strip() and not name.strip().isdigit():
            out.append(_txt(name))
    return out


def _iso_from_unix(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return ""


def _iso(value: Any) -> str:
    if not value:
        return ""
    s = str(value).strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _num(value: Any) -> Optional[float]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


_SALARY_RE = re.compile(r"(\d[\d.,]*)\s*([kK])?")
_EXP_SUFFIX_RE = re.compile(
    r"^\s*(?:\+|plus)?\s*(?:(?:-|to|a)\s*\d+\+?\s*)?(?:(?:of|de)\s+)?(?:years?|a[ñn]os?|yrs?|experienc(?:e|ia)|exp)\b",
    re.IGNORECASE,
)
_HOUR_RE = re.compile(
    r"(?:/\s*(?:h|hr|hrs|hora|horas|hour|hours)\b|\b(?:hours?|hourly|horas?|hrs?)\b)",
    re.IGNORECASE,
)
_MONTH_RE = re.compile(
    r"(?:/\s*(?:mo|mes(?:es)?|months?)\b|\b(?:months?|monthly|mes(?:es)?|mensual(?:es)?)\b)",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(
    # Solo marcas de período ("/year", "annual", "per year", "al año"). Un "years"/"años" suelto suele ser
    # experiencia ("10+ years exp") y no convierte el sueldo en anual.
    r"(?:/\s*(?:yr|year|a[ñn]o)s?\b|\b(?:annual(?:ly)?|anual(?:es)?|yearly)\b|\b(?:per|por|al?)\s*(?:year|a[ñn]o)\b)",
    re.IGNORECASE,
)


def _parse_salary_text(text: str) -> Tuple[Optional[float], Optional[float], str, str]:
    """'$80k - $100k', 'USD 4,000 - 5,000 / month' -> (min, max, moneda, periodo)."""
    if not text:
        return None, None, "", ""
    t = text.replace("–", "-")
    cur = "USD" if ("$" in t or "usd" in t.lower()) else ("EUR" if ("€" in t or "eur" in t.lower()) else "")
    vals = []
    for m in _SALARY_RE.finditer(t):
        after = t[m.end() :]
        if _EXP_SUFFIX_RE.search(after):
            continue
        digits = m.group(1).replace(",", "").replace(".", "") if len(m.group(1)) > 4 else m.group(1).replace(",", "")
        try:
            v = float(digits)
        except ValueError:
            continue
        if m.group(2):
            v *= 1000
        if v >= 10:
            vals.append(v)
    if not vals:
        return None, None, cur, ""
    low = t.lower()
    period = (
        "hour"
        if _HOUR_RE.search(low)
        else ("month" if _MONTH_RE.search(low) else ("year" if _YEAR_RE.search(low) else ""))
    )
    if not period and vals:
        top = max(vals)
        if top <= 250:
            period = "hour"
        elif top > 20000:
            period = "year"
    return min(vals), max(vals), cur, period


# ---------------------------------------------------------------------------
# GetOnBrd
# ---------------------------------------------------------------------------
def parse_getonbrd(payload: Dict[str, Any]) -> List[JobPosting]:
    out: List[JobPosting] = []
    for item in (payload or {}).get("data") or []:
        attrs = item.get("attributes") or {}
        title = _txt(attrs.get("title"))
        if not title:
            continue
        comp = (attrs.get("company") or {}).get("data") or {}
        company = _txt((comp.get("attributes") or {}).get("name") or comp.get("id"))
        url = (item.get("links") or {}).get("public_url") or f"https://www.getonbrd.com/jobs/{item.get('id', '')}"
        modality = attrs.get("remote_modality") or ""
        remote, scope = _GETONBRD_REMOTE.get(modality, (bool(attrs.get("remote")), ""))
        if attrs.get("remote_zone"):
            scope = str(attrs.get("remote_zone"))
        countries = [str(c) for c in (attrs.get("countries") or []) if c]
        cities = _named(attrs.get("location_cities"))
        location = ", ".join([*cities, *(_txt(c) for c in countries if c)])
        sen = ((attrs.get("seniority") or {}).get("data") or {}).get("id")
        tags = _named(attrs.get("tags"))
        raw_desc = "\n".join(str(attrs.get(k) or "") for k in ("description", "functions", "desirable", "benefits"))
        desc, verdict = _clean_html_text(raw_desc)
        lang = {"spa": "es", "eng": "en"}.get(str(attrs.get("lang") or ""), str(attrs.get("lang") or ""))
        out.append(
            JobPosting(
                source="getonbrd",
                ext_id=str(item.get("id", "")),
                title=title,
                company=company or "?",
                url=url,
                location=location,
                remote=remote,
                remote_scope=scope,
                salary_min=_num(attrs.get("min_salary")),
                salary_max=_num(attrs.get("max_salary")),
                salary_currency="USD" if (attrs.get("min_salary") or attrs.get("max_salary")) else "",
                salary_period="month" if (attrs.get("min_salary") or attrs.get("max_salary")) else "",
                seniority=_GETONBRD_SENIORITY.get(sen, "") if isinstance(sen, int) else "",
                lang=lang,
                posted_at=_iso_from_unix(attrs.get("published_at")),
                tags=[str(t) for t in tags if t],
                description=desc,
                guard_verdict=verdict,
            )
        )
    return out


async def fetch_getonbrd(query: str, limit: int = 30) -> List[JobPosting]:
    params = [("query", query), ("per_page", min(max(limit, 1), 100)), ("page", 1), ("expand", '["company"]')]
    status, body = await _http_get(GETONBRD_SEARCH_URL, params)
    if status == 404:
        return []
    return parse_getonbrd(json.loads(body))


# ---------------------------------------------------------------------------
# Remotive (cacheado: un listado completo cada REMOTIVE_TTL_S)
# ---------------------------------------------------------------------------
_remotive_cache: Dict[str, Any] = {"at": 0.0, "jobs": []}
_remotive_lock = asyncio.Lock()


def parse_remotive(payload: Dict[str, Any]) -> List[JobPosting]:
    out: List[JobPosting] = []
    for j in (payload or {}).get("jobs") or []:
        title = _txt(j.get("title"))
        if not title:
            continue
        smin, smax, cur, period = _parse_salary_text(j.get("salary") or "")
        desc, verdict = _clean_html_text(j.get("description") or "")
        out.append(
            JobPosting(
                source="remotive",
                ext_id=str(j.get("id", "")),
                title=title,
                company=_txt(j.get("company_name")) or "?",
                url=j.get("url") or "",
                location=j.get("candidate_required_location") or "",
                remote=True,
                remote_scope=j.get("candidate_required_location") or "",
                salary_min=smin,
                salary_max=smax,
                salary_currency=cur,
                salary_period=period,
                lang="en",
                posted_at=_iso(j.get("publication_date")),
                tags=[str(t) for t in (j.get("tags") or [])] + ([j["category"]] if j.get("category") else []),
                description=desc,
                guard_verdict=verdict,
            )
        )
    return out


async def fetch_remotive(query: str, limit: int = 30) -> List[JobPosting]:
    async with _remotive_lock:
        if time.time() - _remotive_cache["at"] > REMOTIVE_TTL_S or not _remotive_cache["jobs"]:
            _, body = await _http_get(REMOTIVE_URL, timeout_s=25.0)
            _remotive_cache["jobs"] = parse_remotive(json.loads(body))
            _remotive_cache["at"] = time.time()
        jobs = list(_remotive_cache["jobs"])
    terms = [t for t in re.split(r"\s+OR\s+|,", query or "") if t.strip()]
    if terms:

        def hit(j: JobPosting) -> bool:
            hay = f"{j.title} {' '.join(j.tags)} {j.description}".lower()
            return any(t.strip().lower() in hay for t in terms)

        jobs = [j for j in jobs if hit(j)]
    return jobs[:limit]


# ---------------------------------------------------------------------------
# freehire.me
# ---------------------------------------------------------------------------
def parse_freehire(payload: Dict[str, Any]) -> List[JobPosting]:
    out: List[JobPosting] = []
    for j in (payload or {}).get("data") or []:
        title = _txt(j.get("title"))
        if not title:
            continue
        enr = j.get("enrichment") or {}
        mode = (j.get("work_mode") or "").lower()
        regions = [str(r) for r in (j.get("regions") or [])]
        desc, verdict = _clean_html_text(j.get("description") or "")
        smin, smax = _num(enr.get("salary_min")), _num(enr.get("salary_max"))

        raw_period = (
            str(enr.get("salary_period") or enr.get("period") or j.get("salary_period") or j.get("period") or "")
            .strip()
            .lower()
        )

        if any(w in raw_period for w in ("hour", "hr", "hora")):
            s_period = "hour"
        elif any(w in raw_period for w in ("month", "mo", "mes")):
            s_period = "month"
        elif any(w in raw_period for w in ("year", "yr", "annual", "año")):
            s_period = "year"
        elif smin or smax:
            top = smax or smin
            s_period = "hour" if top and top <= 250 else "year"
        else:
            s_period = ""

        out.append(
            JobPosting(
                source="freehire",
                ext_id=str(j.get("public_slug", "")),
                title=title,
                company=_txt(j.get("company")) or "?",
                url=j.get("url") or f"https://freehire.me/jobs/{j.get('public_slug', '')}",
                location=j.get("location") or "",
                remote=(mode == "remote") if mode else None,
                remote_scope=",".join(regions + [str(c) for c in (j.get("countries") or [])]),
                salary_min=smin,
                salary_max=smax,
                salary_currency=(enr.get("salary_currency") or "") if (smin or smax) else "",
                salary_period=s_period,
                seniority=str(enr.get("seniority") or ""),
                posted_at=_iso(j.get("posted_at") or j.get("created_at")),
                tags=[str(s) for s in (j.get("skills") or [])]
                + ([str(enr["category"])] if enr.get("category") else []),
                description=desc,
                guard_verdict=verdict,
            )
        )
    return out


async def fetch_freehire(
    query: str,
    limit: int = 30,
    *,
    regions: Sequence[str] = (),
    countries: Sequence[str] = (),
    remote: bool = False,
    posted_within_days: int = 21,
) -> List[JobPosting]:
    terms = [t.strip() for t in re.split(r"\s+OR\s+|,", query or "") if t.strip()][:5]
    params: List[Tuple[str, Any]] = [
        ("q", " OR ".join(terms)),
        ("limit", min(max(limit, 1), 50)),
        ("offset", 0),
        ("posted_within_days", posted_within_days),
        ("description_format", "markdown"),
    ]
    params += [("regions", r) for r in regions]
    params += [("countries", c.lower()) for c in countries]
    if remote:
        params.append(("work_mode", "remote"))
    status, body = await _http_get(FREEHIRE_SEARCH_URL, params)
    if status == 404:
        raise SourceError("freehire: endpoint /agent/jobs/search no existe en esta instancia")
    return parse_freehire(json.loads(body))


# ---------------------------------------------------------------------------
# LinkedIn (jobs-guest). Solo bajo demanda.
# ---------------------------------------------------------------------------
def _strip(fragment: str) -> str:
    return html_lib.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def parse_linkedin_cards(markup: str) -> List[JobPosting]:
    """Tarjetas de la búsqueda guest; un trozo por URN para que una tarjeta rota no rompa el resto."""
    out: List[JobPosting] = []
    for chunk in re.split(r'data-entity-urn="urn:li:jobPosting:', markup or "")[1:]:
        m_id = re.match(r"(\d+)", chunk)
        if not m_id:
            continue
        job_id = m_id.group(1)
        link = re.search(r'class="base-card__full-link[^"]*"[^>]*href="([^"]+)"', chunk, re.I)
        url = html_lib.unescape(link.group(1)).split("?")[0] if link else ""
        title = ""
        h3 = re.search(r'class="base-search-card__title"[^>]*>([\s\S]*?)</h3>', chunk, re.I)
        if h3:
            title = _strip(h3.group(1))
        if not title:
            sr = re.search(r'class="sr-only"[^>]*>([\s\S]*?)</span>', chunk, re.I)
            title = _strip(sr.group(1)) if sr else ""
        if not title:
            continue
        sub = re.search(r'class="base-search-card__subtitle"[^>]*>([\s\S]*?)</h4>', chunk, re.I)
        company = _strip(sub.group(1)) if sub else ""
        loc = re.search(r'class="job-search-card__location"[^>]*>([\s\S]*?)</span>', chunk, re.I)
        location = _strip(loc.group(1)) if loc else ""
        dt = re.search(r'class="job-search-card__listdate[^"]*"[^>]*datetime="([^"]+)"', chunk, re.I)
        low_loc = location.lower()
        out.append(
            JobPosting(
                source="linkedin",
                ext_id=job_id,
                title=title,
                company=company or "?",
                url=url or f"https://www.linkedin.com/jobs/view/{job_id}",
                location=location,
                remote=True if ("remote" in low_loc or "remoto" in low_loc) else None,
                posted_at=_iso(dt.group(1)) if dt else "",
            )
        )
    return out


def _div_inner(markup: str, class_name: str) -> Optional[str]:
    """Contenido de un <div class=...> respetando divs anidados."""
    m = re.search(r'<div[^>]*class="[^"]*' + re.escape(class_name) + r'[^"]*"[^>]*>', markup, re.I)
    if not m:
        return None
    i, depth = m.end(), 1
    while depth and i < len(markup):
        nxt_open, nxt_close = markup.find("<div", i), markup.find("</div>", i)
        if nxt_close == -1:
            return None
        if nxt_open != -1 and nxt_open < nxt_close:
            depth, i = depth + 1, nxt_open + 4
        else:
            depth, i = depth - 1, nxt_close + 6
    return markup[m.end() : i - 6]


def parse_linkedin_detail(markup: str) -> Dict[str, Any]:
    """Descripción (pasada por posting_guard), criterios y si sigue aceptando postulaciones."""
    desc_html = _div_inner(markup, "show-more-less-html__markup") or _div_inner(markup, "description__text") or ""
    desc, verdict = _clean_html_text(desc_html)
    criteria = {}
    for m in re.finditer(
        r'class="description__job-criteria-subheader"[^>]*>([\s\S]*?)</h3>[\s\S]*?'
        r'class="description__job-criteria-text[^"]*"[^>]*>([\s\S]*?)</span>',
        markup,
        re.I,
    ):
        criteria[_strip(m.group(1)).lower()] = _strip(m.group(2))
    start = re.search(r'class="(?:show-more-less-html__markup|description__text)', markup, re.I)
    top = markup[: start.start()] if start else markup
    active = not re.search(
        r"closed-job__flavor|no longer accepting applications|ya no se aceptan solicitudes", top, re.I
    )
    return {
        "description": desc,
        "guard_verdict": verdict,
        "seniority": criteria.get("seniority level", criteria.get("nivel de antigüedad", "")),
        "employment_type": criteria.get("employment type", criteria.get("tipo de empleo", "")),
        "active": active,
    }


_linkedin_cooldown_until: float = 0.0


async def fetch_linkedin(query: str, location: str, *, remote: bool = False, days: int = 7) -> List[JobPosting]:
    global _linkedin_cooldown_until
    if time.time() < _linkedin_cooldown_until:
        logger.debug("[careers.sources] LinkedIn en cooldown por rate limit (429). Omitiendo.")
        return []
    params: List[Tuple[str, Any]] = [("keywords", query), ("location", location or "Remote"), ("start", 0)]
    if days > 0:
        params.append(("f_TPR", f"r{days * 86400}"))
    if remote:
        params.append(("f_WT", "2"))
    try:
        status, body = await _http_get(
            LINKEDIN_SEARCH_URL, params, accept="text/html", user_agent=BROWSER_UA, retries=1
        )
    except SourceError as e:
        if "429" in str(e):
            _linkedin_cooldown_until = time.time() + 1800.0  # 30 minutos de cooldown
            logger.warning("[careers.sources] LinkedIn respondió HTTP 429. Cooldown de 30m activado.")
            return []
        raise
    if status in (404, 429):
        if status == 429:
            _linkedin_cooldown_until = time.time() + 1800.0
            logger.warning("[careers.sources] LinkedIn respondió HTTP 429. Cooldown de 30m activado.")
        return []
    jobs = parse_linkedin_cards(body)
    if remote:
        for j in jobs:
            j.remote = True
    return jobs


async def fetch_linkedin_detail(job_id: str) -> Dict[str, Any]:
    status, body = await _http_get(
        f"{LINKEDIN_DETAIL_URL}/{job_id}", accept="text/html", user_agent=BROWSER_UA, retries=1
    )
    if status == 404:
        return {"description": "", "guard_verdict": "", "active": False}
    return parse_linkedin_detail(body)


# ---------------------------------------------------------------------------
# Chiletrabajos (chiletrabajos.cl)
# ---------------------------------------------------------------------------
_CHILETRABAJOS_EXT_ID_RE = re.compile(r"-(\d+)$")


def parse_chiletrabajos(html_text: str) -> List[JobPosting]:
    """Parsea el HTML de chiletrabajos.cl extrayendo JobPosting."""
    if not html_text:
        return []
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_text, "html.parser")
    items = soup.find_all(class_=re.compile(r"\bjob-item\b"))
    out: List[JobPosting] = []

    for item in items:
        title_tag = item.find("h2", class_=re.compile(r"\btitle\b")) or item.find("h2")
        a_tag = (title_tag.find("a") if title_tag else None) or item.find("a", class_=re.compile(r"font-weight-bold"))
        title = _txt(a_tag.get_text() if a_tag else (title_tag.get_text() if title_tag else ""))
        if not title:
            continue
        href = a_tag.get("href", "") if a_tag else ""
        if not href:
            onclick_div = item.find(attrs={"onclick": re.compile(r"window\.location\.href='([^']+)'")})
            if onclick_div:
                m_oc = re.search(r"window\.location\.href='([^']+)'", onclick_div.get("onclick", ""))
                if m_oc:
                    href = m_oc.group(1)
        if href.startswith("/"):
            url = f"https://www.chiletrabajos.cl{href}"
        elif href and not href.startswith("http"):
            url = f"https://www.chiletrabajos.cl/{href.lstrip('/')}"
        else:
            url = href

        ext_id = ""
        m_id = _CHILETRABAJOS_EXT_ID_RE.search(url.split("?")[0].rstrip("/"))
        if m_id:
            ext_id = m_id.group(1)
        if not ext_id:
            btn_guardar = item.find(class_=re.compile(r"guardar"))
            if btn_guardar and btn_guardar.get("data-id"):
                ext_id = str(btn_guardar.get("data-id"))
        if not ext_id:
            ext_id = url or title

        company = ""
        location = "Chile"
        metas = item.find_all("h3", class_=re.compile(r"\bmeta\b"))
        if metas:
            first_meta = metas[0]
            loc_a = first_meta.find("a")
            if loc_a:
                location = _txt(loc_a.get_text()) + ", Chile"
            raw_meta = _txt(first_meta.get_text())
            company = raw_meta.split(",", 1)[0].strip() if "," in raw_meta else raw_meta.strip()
        if not company:
            company = "Empresa en Chile"

        p_desc = item.find("p", class_=re.compile(r"\bdescription\b")) or item.find("p")
        raw_desc = p_desc.get_text() if p_desc else title
        desc, verdict = _clean_html_text(raw_desc)

        comb_text = f"{title} {location} {raw_desc}".lower()
        if any(h in comb_text for h in ("híbrido", "hibrido")):
            remote = True
            scope = "híbrido Chile"
        elif any(r in comb_text for r in ("remoto", "teletrabajo", "home office")):
            remote = True
            scope = "remoto Chile"
        else:
            remote = False
            scope = "presencial Chile"

        out.append(
            JobPosting(
                source="chiletrabajos",
                ext_id=ext_id,
                title=title,
                company=company,
                url=url,
                location=location,
                remote=remote,
                remote_scope=scope,
                lang="es",
                description=desc,
                guard_verdict=verdict,
            )
        )
    return out


async def fetch_chiletrabajos(query: str, limit: int = 25) -> List[JobPosting]:
    params = [("2", query), ("categoria", "2007"), ("f", "2")]
    status, body = await _http_get(
        CHILETRABAJOS_SEARCH_URL,
        params,
        accept="text/html,application/xhtml+xml",
        user_agent=BROWSER_UA,
        retries=1,
    )
    if status == 404:
        return []
    jobs = parse_chiletrabajos(body)
    return jobs[:limit]


# ---------------------------------------------------------------------------
# Computrabajo (cl.computrabajo.com)
# ---------------------------------------------------------------------------
_CLP_SALARY_RE = re.compile(r"\$\s*([0-9]{1,3}(?:\.[0-9]{3})+)")


def parse_computrabajo(html_text: str) -> List[JobPosting]:
    """Parsea el HTML de cl.computrabajo.com extrayendo JobPosting."""
    if not html_text:
        return []
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_text, "html.parser")
    articles = soup.find_all("article", class_=re.compile(r"\bbox_offer\b"))
    out: List[JobPosting] = []

    for art in articles:
        ext_id = str(art.get("data-id") or art.get("id") or "")
        h2 = art.find("h2")
        a_title = (h2.find("a") if h2 else None) or art.find("a", class_=re.compile(r"js-o-link"))
        title = _txt(a_title.get_text() if a_title else "")
        if not title:
            continue
        href = (a_title.get("href", "") if a_title else "").split("#")[0]
        if href.startswith("/"):
            url = f"https://cl.computrabajo.com{href}"
        elif href and not href.startswith("http"):
            url = f"https://cl.computrabajo.com/{href.lstrip('/')}"
        else:
            url = href or (f"https://cl.computrabajo.com/ofertas-de-trabajo/{ext_id}" if ext_id else "")

        if not ext_id:
            ext_id = url or title

        comp_tag = (
            art.find("a", attrs={"offer-grid-article-company-url": True})
            or art.find("a", class_=re.compile(r"\bfc_base\b"))
            or art.find(class_=re.compile(r"\bit-blank\b"))
        )
        company = _txt(comp_tag.get_text()) if comp_tag else "Empresa en Chile"
        if not company or company in ("Postular", "Guardar", "Denunciar"):
            company = "Empresa en Chile"

        location = "Chile"
        loc_tags = art.find_all("p", class_=re.compile(r"\bfc_base\b"))
        for p in loc_tags:
            t = _txt(p.get_text())
            if any(
                term in t.lower()
                for term in (
                    "santiago",
                    "metropolitana",
                    "valparaíso",
                    "valparaiso",
                    "concepción",
                    "concepcion",
                    "chile",
                    "región",
                    "region",
                )
            ):
                location = t
                break
        if location == "Chile":
            sp = art.find("span", class_=re.compile(r"mr10"))
            if sp:
                t_sp = _txt(sp.get_text())
                if t_sp:
                    location = f"{t_sp}, Chile"

        art_text = art.get_text()
        sal_matches = _CLP_SALARY_RE.findall(art_text)
        s_min: Optional[float] = None
        s_max: Optional[float] = None
        s_cur = ""
        s_per = ""
        if sal_matches:
            try:
                vals = [float(m.replace(".", "")) for m in sal_matches]
                if vals:
                    s_min = min(vals)
                    s_max = max(vals)
                    s_cur = "CLP"
                    s_per = "month"
            except (ValueError, TypeError):
                pass

        low_text = art_text.lower()
        if any(h in low_text for h in ("híbrido", "hibrido", "presencial y remoto")):
            remote = True
            scope = "híbrido Chile"
        elif any(r in low_text for r in ("desde casa", "remoto", "teletrabajo", "home office")):
            remote = True
            scope = "remoto Chile"
        else:
            remote = False
            scope = "presencial Chile"

        desc, verdict = _clean_html_text(art_text)

        out.append(
            JobPosting(
                source="computrabajo",
                ext_id=ext_id,
                title=title,
                company=company,
                url=url,
                location=location,
                remote=remote,
                remote_scope=scope,
                salary_min=s_min,
                salary_max=s_max,
                salary_currency=s_cur,
                salary_period=s_per,
                lang="es",
                description=desc,
                guard_verdict=verdict,
            )
        )
    return out


async def fetch_computrabajo(query: str, limit: int = 25) -> List[JobPosting]:
    params = [("q", query)]
    status, body = await _http_get(
        COMPUTRABAJO_SEARCH_URL,
        params,
        accept="text/html,application/xhtml+xml",
        user_agent=BROWSER_UA,
        retries=1,
    )
    if status == 404:
        return []
    jobs = parse_computrabajo(body)
    return jobs[:limit]


# ---------------------------------------------------------------------------
# Chile Startups (Lever + Teamtailor)
# ---------------------------------------------------------------------------
_TECH_PROFILE_TERMS = (
    "developer",
    "engineer",
    "software",
    "fullstack",
    "full stack",
    "backend",
    "frontend",
    "python",
    "typescript",
    "react",
    "devops",
    "ai",
    "ia",
    "data",
    "desarrollador",
    "ingeniero",
)

_chile_startups_cache: Dict[str, Any] = {"at": 0.0, "jobs": []}
_chile_startups_lock = asyncio.Lock()


def parse_lever_jobs(payload: Any, company: str) -> List[JobPosting]:
    """Parsea el listado JSON de ofertas públicas de Lever para una empresa chilena."""
    out: List[JobPosting] = []
    items = payload if isinstance(payload, list) else (payload.get("data") if isinstance(payload, dict) else [])
    for it in items or []:
        if not isinstance(it, dict):
            continue
        ext_id = str(it.get("id") or "")
        title = _txt(it.get("text"))
        if not title:
            continue
        url = str(it.get("hostedUrl") or (f"https://jobs.lever.co/{company}/{ext_id}" if ext_id else ""))
        cats = it.get("categories") or {}
        loc = _txt(cats.get("location") or "")
        wpt = str(it.get("workplaceType") or "").lower()
        if wpt == "remote" or "remot" in loc.lower():
            remote = True
            scope = "remoto Chile"
        elif wpt == "hybrid" or "híbr" in loc.lower() or "hibr" in loc.lower():
            remote = True
            scope = "híbrido Chile"
        else:
            remote = False
            scope = "presencial Chile"

        location = loc or "Santiago, Chile"
        tags = [t for t in (cats.get("team"), cats.get("department"), cats.get("commitment")) if t]
        raw_desc = str(it.get("descriptionPlain") or it.get("description") or title)
        desc, verdict = _clean_html_text(raw_desc)
        created_at = it.get("createdAt")
        posted_at = _iso_from_unix(created_at / 1000.0) if isinstance(created_at, int | float) else _iso(created_at)

        out.append(
            JobPosting(
                source="chile_startups",
                ext_id=ext_id or url,
                title=title,
                company=company.title() if company.islower() else company,
                url=url,
                location=location,
                remote=remote,
                remote_scope=scope,
                posted_at=posted_at,
                tags=[str(t) for t in tags],
                description=desc,
                guard_verdict=verdict,
            )
        )
    return out


def parse_teamtailor_jobs(payload: Any, company: str) -> List[JobPosting]:
    """Parsea el feed JSON de Teamtailor (jobs.json) para una empresa chilena."""
    out: List[JobPosting] = []
    items = []
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get("items") or payload.get("data") or []

    for it in items:
        if not isinstance(it, dict):
            continue
        jp = it.get("_jobposting") or {}
        ext_id = str(it.get("id") or (jp.get("identifier", {}) or {}).get("value") or "")
        title = _txt(it.get("title") or jp.get("title"))
        if not title:
            continue
        url = str(it.get("url") or "")
        raw_desc = str(it.get("content_html") or it.get("body") or jp.get("description") or title)
        desc, verdict = _clean_html_text(raw_desc)

        location = "Santiago, Chile"
        j_loc = jp.get("jobLocation")
        if isinstance(j_loc, list) and j_loc:
            first_loc = j_loc[0]
            if isinstance(first_loc, dict):
                addr = first_loc.get("address") or {}
                parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry") or "Chile"]
                loc_str = ", ".join(p for p in parts if p)
                if loc_str:
                    location = loc_str
        elif isinstance(j_loc, dict):
            addr = j_loc.get("address") or {}
            parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry") or "Chile"]
            loc_str = ", ".join(p for p in parts if p)
            if loc_str:
                location = loc_str

        date_pub = it.get("date_published") or jp.get("datePosted")
        posted_at = _iso(date_pub)

        comb = f"{title} {location} {raw_desc}".lower()
        if any(h in comb for h in ("híbrido", "hibrido")):
            remote = True
            scope = "híbrido Chile"
        elif any(r in comb for r in ("remoto", "remote", "teletrabajo", "home office")):
            remote = True
            scope = "remoto Chile"
        else:
            remote = False
            scope = "presencial Chile"

        out.append(
            JobPosting(
                source="chile_startups",
                ext_id=ext_id or url,
                title=title,
                company=company,
                url=url,
                location=location,
                remote=remote,
                remote_scope=scope,
                posted_at=posted_at,
                description=desc,
                guard_verdict=verdict,
            )
        )
    return out


async def fetch_chile_startups(query: str, limit: int = 25) -> List[JobPosting]:
    """Consulta en paralelo endpoints de Lever y Teamtailor de startups chilenas con caché de 1h."""
    async with _chile_startups_lock:
        if time.time() - _chile_startups_cache["at"] > CHILE_STARTUPS_TTL_S or not _chile_startups_cache["jobs"]:
            tasks = []
            sources_meta = []

            for comp in LEVER_COMPANIES_CL:
                tasks.append(_http_get(f"https://api.lever.co/v0/postings/{comp}?mode=json", timeout_s=15.0, retries=1))
                sources_meta.append(("lever", comp))

            for comp_name, tt_url in TEAMTAILOR_COMPANIES_CL:
                tasks.append(_http_get(tt_url, timeout_s=15.0, retries=1))
                sources_meta.append(("teamtailor", comp_name))

            raw_responses = await asyncio.gather(*tasks, return_exceptions=True)
            all_jobs: List[JobPosting] = []

            for (kind, name), resp in zip(sources_meta, raw_responses, strict=False):
                if isinstance(resp, BaseException):
                    logger.warning("[chile_startups] Error fetching %s (%s): %s", name, kind, resp)
                    continue
                status, body = resp
                if status == 404 or not body:
                    continue
                try:
                    data = json.loads(body)
                    if kind == "lever":
                        all_jobs.extend(parse_lever_jobs(data, name))
                    elif kind == "teamtailor":
                        all_jobs.extend(parse_teamtailor_jobs(data, name))
                except Exception as e:
                    logger.warning("[chile_startups] Error parsing %s (%s): %s", name, kind, e)

            _chile_startups_cache["jobs"] = all_jobs
            _chile_startups_cache["at"] = time.time()

        cached_jobs = list(_chile_startups_cache["jobs"])

    query_terms = [t.lower() for t in re.split(r"[\s,]+", query or "") if len(t) > 1]
    filtered: List[JobPosting] = []
    for j in cached_jobs:
        hay = f"{j.title} {' '.join(j.tags)} {j.description}".lower()
        title_low = j.title.lower()
        hit_query = any(t in hay for t in query_terms) if query_terms else False
        hit_tech = any(t in title_low for t in _TECH_PROFILE_TERMS)
        if query_terms:
            if hit_query or hit_tech:
                filtered.append(j)
        else:
            if hit_tech:
                filtered.append(j)

    return filtered[:limit]
