"""
orion_tools/erank_client.py — Cliente API para investigación de palabras clave en eRank (members.erank.com).
Reimplementa de forma nativa los contratos REST descubiertos mediante ingeniería inversa (REA),
con soporte para jar persistente de cookies rotadas (`data/erank_session.json`), keep-alive y
auto-renovación vía cookie `remember_web_*` de Laravel.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.parse
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiohttp

from orion_tools.http_pool import get_shared_http_session

logger = logging.getLogger("orionXn.orion_tools.erank_client")

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SESSION_PATH = ROOT_DIR / "data" / "erank_session.json"

__all__ = [
    "DEFAULT_SESSION_PATH",
    "ErankAuthError",
    "ErankClient",
    "ErankError",
    "ErankQuotaExceededError",
    "ErankRequestError",
    "load_session_store",
    "save_session_store",
    "session_diagnostics",
]


class ErankError(Exception):
    """Excepción base para errores relacionados con la API de eRank."""


class ErankAuthError(ErankError):
    """Sesión ausente, inválida o expirada."""


class ErankQuotaExceededError(ErankError):
    """Límite de búsquedas diario o por plan excedido."""


class ErankRequestError(ErankError):
    """Fallo en la llamada HTTP a los endpoints de eRank."""


def resolve_session_path(session_path: Optional[Path | str] = None) -> Path:
    if session_path is not None:
        return Path(session_path)
    env_path = os.getenv("ERANK_SESSION_PATH", "").strip()
    return Path(env_path) if env_path else DEFAULT_SESSION_PATH


def load_session_store(session_path: Optional[Path | str] = None) -> Dict[str, Any]:
    path = resolve_session_path(session_path)
    if not path.is_file():
        return {"cookies": {}, "updated_at": None, "last_keepalive_at": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("cookies"), dict):
            return data
    except Exception as exc:
        logger.warning("No se pudo leer %s: %s", path, exc)
    return {"cookies": {}, "updated_at": None, "last_keepalive_at": None}


def _has_long_lived_cookie(cookies: Dict[str, str]) -> bool:
    return any(k == "er_sess_x" or k.startswith(("remember_web", "er_sess")) for k in cookies)


def save_session_store(
    cookies: Dict[str, str],
    *,
    session_path: Optional[Path | str] = None,
    last_keepalive_at: Optional[str] = None,
) -> Path:
    path = resolve_session_path(session_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    prev = load_session_store(path)
    payload = {
        "cookies": {k: v for k, v in cookies.items() if k and v},
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "last_keepalive_at": last_keepalive_at or prev.get("last_keepalive_at"),
        "has_remember_cookie": _has_long_lived_cookie(cookies),
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return path


def session_diagnostics(session_path: Optional[Path | str] = None) -> Dict[str, Any]:
    """Return safe, non-secret status metadata about the persisted eRank session."""
    path = resolve_session_path(session_path)
    store = load_session_store(path)
    cookies = store.get("cookies") or {}
    return {
        "has_session_file": path.is_file(),
        "cookie_names": sorted(cookies.keys()),
        "has_sid": bool(cookies.get("sid_er") or os.getenv("ERANK_SID_COOKIE")),
        "has_xsrf": bool(cookies.get("XSRF-TOKEN") or os.getenv("ERANK_XSRF_TOKEN")),
        "has_remember_cookie": _has_long_lived_cookie(cookies),
        "updated_at": store.get("updated_at"),
        "last_keepalive_at": store.get("last_keepalive_at"),
    }


def _extract_set_cookie_updates(resp: aiohttp.ClientResponse) -> Dict[str, str]:
    """Extract rotated cookie key/value pairs from aiohttp response headers."""
    updates: Dict[str, str] = {}
    raw_headers = []
    if hasattr(resp, "headers") and resp.headers is not None:
        if hasattr(resp.headers, "getall"):
            raw_headers = list(resp.headers.getall("Set-Cookie", []))
        elif "Set-Cookie" in resp.headers:
            raw_headers = [resp.headers["Set-Cookie"]]

    for raw in raw_headers:
        jar: SimpleCookie = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            continue
        for name, morsel in jar.items():
            val = morsel.value
            if val and val.lower() != "deleted":
                updates[name] = val

    resp_cookies = getattr(resp, "cookies", None)
    if resp_cookies:
        for name, morsel in resp_cookies.items():
            val = getattr(morsel, "value", "")
            if val and val.lower() != "deleted":
                updates[name] = val

    return updates


class ErankClient:
    """Cliente asíncrono para consultar la API interna de eRank con rotación automática de cookies."""

    BASE_URL: str = "https://members.erank.com/api"
    WEB_ORIGIN: str = "https://members.erank.com"
    DEFAULT_USER_AGENT: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    )

    def __init__(
        self,
        sid_cookie: Optional[str] = None,
        xsrf_token: Optional[str] = None,
        session: Optional[aiohttp.ClientSession] = None,
        session_path: Optional[Path | str] = None,
        extra_cookies: Optional[Dict[str, str]] = None,
    ) -> None:
        self._session = session
        explicit_creds = sid_cookie is not None or xsrf_token is not None
        self._session_path = resolve_session_path(session_path)
        self._persist_session = (not explicit_creds) or (session_path is not None)

        cookies: Dict[str, str] = {}
        if self._persist_session:
            store = load_session_store(self._session_path)
            cookies.update(store.get("cookies") or {})

        env_sid = os.getenv("ERANK_SID_COOKIE")
        env_xsrf = os.getenv("ERANK_XSRF_TOKEN")
        env_remember_name = os.getenv("ERANK_REMEMBER_COOKIE_NAME", "").strip()
        env_remember_val = os.getenv("ERANK_REMEMBER_COOKIE_VALUE", "").strip()

        if env_sid and "sid_er" not in cookies:
            cookies["sid_er"] = env_sid
        if env_xsrf and "XSRF-TOKEN" not in cookies:
            cookies["XSRF-TOKEN"] = env_xsrf
        if env_remember_name and env_remember_val and env_remember_name not in cookies:
            cookies[env_remember_name] = env_remember_val

        if sid_cookie:
            cookies["sid_er"] = sid_cookie
        if xsrf_token:
            cookies["XSRF-TOKEN"] = xsrf_token
        if extra_cookies:
            cookies.update({k: v for k, v in extra_cookies.items() if k and v})

        self.cookies: Dict[str, str] = cookies
        self.sid_cookie: Optional[str] = cookies.get("sid_er")
        self.xsrf_token: Optional[str] = cookies.get("XSRF-TOKEN")

        if not self.sid_cookie or not self.xsrf_token:
            raise ErankAuthError(
                "Credenciales de eRank no configuradas. Ejecuta `python scripts/extract_erank_session.py --push-oci` "
                "o define ERANK_SID_COOKIE y ERANK_XSRF_TOKEN."
            )

    @property
    def has_remember_cookie(self) -> bool:
        return _has_long_lived_cookie(self.cookies)

    def _cookie_header(self) -> str:
        # Asegura sid_er y XSRF-TOKEN sincronizados con self.cookies
        if self.sid_cookie:
            self.cookies["sid_er"] = self.sid_cookie
        if self.xsrf_token:
            self.cookies["XSRF-TOKEN"] = self.xsrf_token
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items() if k and v)

    def _get_headers(self) -> Dict[str, str]:
        raw_xsrf = urllib.parse.unquote(self.xsrf_token or "")
        return {
            "User-Agent": self.DEFAULT_USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
            "X-Requested-With": "XMLHttpRequest",
            "X-XSRF-TOKEN": raw_xsrf,
            "Cookie": self._cookie_header(),
            "Referer": f"{self.WEB_ORIGIN}/keyword-tool",
            "Origin": self.WEB_ORIGIN,
        }

    def _capture_set_cookies(self, resp: aiohttp.ClientResponse, *, mark_keepalive: bool = False) -> bool:
        """Merge rotated Set-Cookie values into memory and persist to disk when changed."""
        updates = _extract_set_cookie_updates(resp)
        changed = False
        for name, val in updates.items():
            if self.cookies.get(name) != val:
                self.cookies[name] = val
                changed = True

        if "sid_er" in updates:
            self.sid_cookie = updates["sid_er"]
        if "XSRF-TOKEN" in updates:
            self.xsrf_token = updates["XSRF-TOKEN"]

        if self._persist_session and (changed or mark_keepalive):
            keepalive_ts = datetime.now(timezone.utc).isoformat() if mark_keepalive else None
            try:
                save_session_store(
                    self.cookies,
                    session_path=self._session_path,
                    last_keepalive_at=keepalive_ts,
                )
            except Exception as exc:
                logger.warning("No se pudo persistir rotación de cookies eRank: %s", exc)
        return changed

    async def _refresh_session_via_remember(self, session: aiohttp.ClientSession) -> bool:
        """Hit a Laravel web route with remember_web_* to transparently mint fresh sid_er + XSRF-TOKEN."""
        if not self.has_remember_cookie:
            return False
        headers = {
            "User-Agent": self.DEFAULT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Cookie": self._cookie_header(),
        }
        try:
            async with session.get(
                f"{self.WEB_ORIGIN}/keyword-tool",
                headers=headers,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=20.0),
            ) as resp:
                rotated = self._capture_set_cookies(resp)
                if rotated:
                    logger.info("♻️ [eRank] Sesión renovada automáticamente vía remember_web_* (HTTP %s).", resp.status)
                return rotated
        except Exception as exc:
            logger.warning("[eRank] Falló auto-renovación vía remember_web_*: %s", exc)
            return False

    async def _handle_response(self, resp: aiohttp.ClientResponse) -> None:
        if resp.status in (401, 403, 419):
            raise ErankAuthError(
                f"Sesión de eRank inválida o expirada (HTTP {resp.status}). "
                "Ejecuta `python scripts/extract_erank_session.py --push-oci` para renovar."
            )
        if resp.status == 429:
            raise ErankQuotaExceededError("Límite de búsquedas de eRank alcanzado para esta cuenta/día.")
        if resp.status >= 400:
            error_body = await resp.text()
            raise ErankRequestError(f"Error en solicitud a eRank ({resp.status}): {error_body}")

    async def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        json: Optional[Dict[str, Any]] = None,
        *,
        mark_keepalive: bool = False,
    ) -> Any:
        url = f"{self.BASE_URL.rstrip('/')}/{path.lstrip('/')}"
        session = self._session or await get_shared_http_session()
        clean_params = {k: v for k, v in params.items() if v is not None} if params else None

        for attempt in range(2):
            headers = self._get_headers()
            async with session.request(
                method=method,
                url=url,
                params=clean_params,
                json=json,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=30.0),
            ) as resp:
                rotated = self._capture_set_cookies(resp, mark_keepalive=mark_keepalive and resp.status == 200)
                if resp.status in (401, 419) and attempt == 0:
                    if rotated or await self._refresh_session_via_remember(session):
                        continue
                await self._handle_response(resp)
                return await resp.json()

        raise ErankAuthError("Sesión de eRank expirada tras reintento de auto-renovación.")

    async def _request_raw(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        json: Optional[Dict[str, Any]] = None,
    ) -> bytes:
        url = f"{self.BASE_URL.rstrip('/')}/{path.lstrip('/')}"
        session = self._session or await get_shared_http_session()
        clean_params = {k: v for k, v in params.items() if v is not None} if params else None

        for attempt in range(2):
            headers = self._get_headers()
            async with session.request(
                method=method,
                url=url,
                params=clean_params,
                json=json,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=45.0),
            ) as resp:
                rotated = self._capture_set_cookies(resp)
                if resp.status in (401, 419) and attempt == 0:
                    if rotated or await self._refresh_session_via_remember(session):
                        continue
                await self._handle_response(resp)
                return await resp.read()

        raise ErankAuthError("Sesión de eRank expirada tras reintento de auto-renovación.")

    async def keep_alive(self) -> Dict[str, Any]:
        """Ping liviano a /quota/daily (0 consumo de búsqueda) para mantener viva la sesión Laravel."""
        daily = await self._request("GET", "/quota/daily", mark_keepalive=True)
        return {
            "ok": True,
            "daily": daily,
            "has_remember_cookie": self.has_remember_cookie,
        }

    async def search_related_keywords(
        self,
        keyword: str,
        country: str = "USA",
        marketplace: str = "etsy",
        page: int = 1,
        per_page: int = 50,
        sort_by: Optional[str] = None,
        sort_dir: str = "desc",
        opensearch_filters: str = "default_match",
    ) -> Dict[str, Any]:
        """Consulta el término en Keyword Tool y devuelve búsquedas, competencia y CTR."""
        params = {
            "keyword": keyword,
            "marketplace": marketplace,
            "country": country,
            "page": page,
            "per_page": per_page,
            "sort_by": sort_by,
            "sort_dir": sort_dir,
            "opensearch_filters": opensearch_filters,
        }
        return await self._request("GET", "/keyword-tool/related-searches", params=params)

    async def get_etsy_tags(
        self,
        keyword: str,
        country: str = "USA",
        marketplace: str = "etsy",
        opensearch_filters: str = "default_match",
    ) -> List[Dict[str, Any]]:
        """Extrae la frecuencia de tags usados por competidores posicionados."""
        params = {
            "keyword": keyword,
            "marketplace": marketplace,
            "country": country,
            "opensearch_filters": opensearch_filters,
        }
        return await self._request("GET", "/keyword-tool/etsy-tags", params=params)

    async def get_competition(
        self,
        keyword: str,
        keywords: List[str],
    ) -> Dict[str, Any]:
        """Obtiene el número de listings en competencia para una lista de palabras clave."""
        payload = {
            "keyword": keyword,
            "keywords": keywords,
        }
        return await self._request("POST", "/keyword-tool/competition", json=payload)

    async def get_google_data(
        self,
        keywords: List[str],
    ) -> Dict[str, Any]:
        """Obtiene el volumen de búsqueda y tendencia en Google para una lista de palabras."""
        payload = {"keywords": keywords}
        return await self._request("POST", "/keyword-tool/google-data", json=payload)

    async def get_keyword_difficulty(
        self,
        keyword: str,
        competition: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Calcula la dificultad algorítmica de posicionamiento."""
        payload = {
            "keyword": keyword,
            "competition": competition,
        }
        return await self._request("POST", "/keyword-tool/keyword-difficulty", json=payload)

    async def autocomplete(self, query: str) -> List[str]:
        """Consulta sugerencias predictivas de búsqueda en eRank."""
        params = {"query": query}
        res = await self._request("GET", "/keyword-tool/autocomplete", params=params)
        return res if isinstance(res, list) else res.get("data", [])

    async def check_quota(self) -> Dict[str, Any]:
        """Consulta el uso y saldo restante de búsquedas diarias y por plan."""
        daily = await self._request("GET", "/quota/daily", mark_keepalive=True)
        none_daily = await self._request("GET", "/quota/none-daily")
        return {
            "daily": daily,
            "none_daily": none_daily,
        }

    async def export_related_searches(
        self,
        keyword: str,
        country: str = "USA",
        marketplace: str = "etsy",
        columns: Optional[List[str]] = None,
        output_path: Optional[Path | str] = None,
    ) -> Path:
        """
        Descarga el CSV exportado de eRank directamente al disco.
        Ideal para generar automáticamente los artefactos M04 del Vault.
        """
        payload = {
            "keyword": keyword,
            "marketplace": marketplace,
            "country": country,
            "columns": columns if columns is not None else [],
        }
        content = await self._request_raw("POST", "/keyword-tool/related-searches/export", json=payload)

        if output_path is None:
            output_path = Path("metricas") / f"M04_erank_{keyword.replace(' ', '_')}.csv"
        else:
            output_path = Path(output_path)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(content)
        logger.info(f"Reporte CSV de eRank guardado exitosamente en: {output_path}")
        return output_path
