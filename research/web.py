"""Búsqueda estructurada y lectura de páginas para research/."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Dict, List
from urllib.parse import urlsplit, urlunsplit

import aiohttp

logger = logging.getLogger("orionXn.research")

JUNK_URL_PATTERNS = (
    "tavily.com/knowledge/",
    "tavily.com/blog/",
    "pinterest.com/pin/",
    "facebook.com/login",
    "instagram.com/accounts/login",
    "linkedin.com/login",
)


def is_junk_url(url: str) -> bool:
    u_low = (url or "").lower()
    return any(pat in u_low for pat in JUNK_URL_PATTERNS)


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower() or "https", host, path, parts.query, ""))


async def _tavily(query: str, n: int) -> List[Dict]:
    import config

    key = getattr(config, "TAVILY_API_KEY", "")
    if not key:
        return []
    payload = {"api_key": key, "query": query, "max_results": n + 2, "search_depth": "basic"}
    async with (
        aiohttp.ClientSession() as session,
        session.post("https://api.tavily.com/search", json=payload, timeout=aiohttp.ClientTimeout(total=15)) as resp,
    ):
        if resp.status != 200:
            return []
        data = await resp.json()
    rows = [
        {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")}
        for r in data.get("results", [])
        if r.get("url") and not is_junk_url(r.get("url", ""))
    ]
    return rows[:n]


def _ddg_sync(query: str, n: int) -> List[Dict]:
    try:
        from duckduckgo_search import DDGS
    except ImportError:
        try:
            from ddgs import DDGS  # type: ignore
        except ImportError:
            return []
    with DDGS() as ddgs:
        rows = list(ddgs.text(query, max_results=n + 2))
    cleaned = [
        {"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")}
        for r in rows
        if r.get("href") and not is_junk_url(r.get("href", ""))
    ]
    return cleaned[:n]


async def search(query: str, n: int = 5) -> List[Dict]:
    """[{'title', 'url', 'snippet'}] desde Tavily, o DuckDuckGo si no hay clave o falla."""
    try:
        rows = await _tavily(query, n)
        if rows:
            return rows
    except Exception as e:
        logger.debug("Tavily falló para %r: %s", query, e)
    try:
        return await asyncio.to_thread(_ddg_sync, query, n)
    except Exception as e:
        logger.warning("Búsqueda falló para %r: %s", query, e)
        return []


async def _fetch_reddit_json(url: str) -> str:
    """Extrae título, cuerpo y comentarios principales de un hilo de Reddit vía JSON público."""
    parts = urlsplit(url.strip())
    clean_path = parts.path.rstrip("/")
    if not clean_path.endswith(".json"):
        clean_path += ".json"
    json_url = f"https://www.reddit.com{clean_path}?limit=15&raw_json=1"
    headers = {"User-Agent": "Mozilla/5.0 (compatible; OrionXnResearch/2.0; +https://github.com/Nero)"}
    try:
        async with (
            aiohttp.ClientSession(headers=headers) as session,
            session.get(json_url, timeout=aiohttp.ClientTimeout(total=10)) as resp,
        ):
            if resp.status != 200:
                return ""
            data = await resp.json()
        if not isinstance(data, list) or not data:
            return ""
        post_children = data[0].get("data", {}).get("children", [])
        if not post_children:
            return ""
        post = post_children[0].get("data", {})
        title = post.get("title", "")
        selftext = post.get("selftext", "")
        sub = post.get("subreddit_name_prefixed", "r/reddit")
        score = post.get("score", 0)
        lines = [f"# [{sub}] {title} (Score: {score})", selftext.strip(), "\n## Comentarios destacados:"]
        if len(data) > 1:
            comm_children = data[1].get("data", {}).get("children", [])
            for c in comm_children[:12]:
                c_data = c.get("data", {})
                body = (c_data.get("body") or "").strip()
                author = c_data.get("author") or "user"
                c_score = c_data.get("score", 0)
                if body and body not in ("[deleted]", "[removed]"):
                    lines.append(f"- **{author}** ({c_score} pts): {body[:600]}")
        return "\n".join(line for line in lines if line)
    except Exception as e:
        logger.debug("Reddit JSON fallback falló para %s: %s", url, e)
        return ""


async def fetch(url: str) -> str:
    """Texto de la página con la lectura de tools.py (guardas anti-SSRF, Sirius CDP y fallback HTTP)."""
    if re.search(r"https?://(?:www\.|old\.)?reddit\.com/r/[^/]+/comments/", url, re.I):
        reddit_text = await _fetch_reddit_json(url)
        if reddit_text:
            return reddit_text
    from tools import tool_web_browse_markdown

    text = await tool_web_browse_markdown(url)
    if not text or text.startswith(("⛔", "❌")) or "bloqueado por seguridad de red" in text.lower():
        return ""
    return text


async def llm(messages: List[Dict], max_tokens: int = 1800, temperature: float = 0.2) -> str:
    """Una completación con el motor híbrido de orion (mismo fallback de proveedores)."""
    engine = _engine()
    res = await engine.chat_completion(messages, temperature=temperature, max_tokens=max_tokens)
    choices = res.get("choices") if isinstance(res, dict) else None
    if not choices:
        return ""
    return (choices[0].get("message") or {}).get("content") or ""


_ENGINE = None


def _engine():
    global _ENGINE
    if _ENGINE is None:
        from inference import HybridInferenceEngine

        _ENGINE = HybridInferenceEngine()
    return _ENGINE
