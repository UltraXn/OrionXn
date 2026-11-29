import contextlib

"""
Sirius Guard — validación única de URLs antes de navegar (anti-SSRF).

Perfiles:
- "public": bot de Discord y herramientas de Orion. Solo http(s) hacia IPs públicas.
- "dev": MCP local de Rigel (Antigravity). Además permite loopback (QA de apps en localhost)
  y CGNAT (Tailscale); sigue bloqueando metadatos cloud, redes privadas/reservadas y file://.
"""

import asyncio
import ipaddress
import socket
from typing import List, Optional, Tuple, Union
from urllib.parse import urlsplit

PROFILES = ("public", "dev")

_METADATA_HOSTS = {"metadata.google.internal", "metadata", "metadata.azure.internal"}
_CGNAT = ipaddress.ip_network("100.64.0.0/10")

IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]


class BlockedURLError(ValueError):
    """La URL apunta a un destino que el perfil de seguridad no permite."""


def _ip_block_reason(ip: IPAddress, profile: str) -> Optional[str]:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return None if profile == "dev" else "loopback"
    if ip.is_link_local:
        return "link-local / metadatos cloud"
    if profile == "public" and isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT:
        return "CGNAT"
    if ip.is_private or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
        return "red privada o reservada"
    return None


def _resolve(host: str) -> List[IPAddress]:
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError, OSError):
        return []
    ips: List[IPAddress] = []
    for info in infos:
        with contextlib.suppress(ValueError):
            ips.append(ipaddress.ip_address(info[4][0].split("%")[0]))
    return ips


def check_url(url: str, profile: str = "public", resolve: bool = True) -> Tuple[bool, str]:
    """Devuelve (permitida, motivo). Con resolve=True valida también las IPs a las que resuelve el host."""
    if profile not in PROFILES:
        raise ValueError(f"Perfil de guard desconocido: {profile}")
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return False, "URL inválida"
    if parts.scheme not in ("http", "https"):
        return False, f"esquema no permitido: '{parts.scheme or 'vacío'}'"
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        return False, "URL sin host"
    if host in _METADATA_HOSTS:
        return False, "metadatos cloud"
    if host == "localhost" or host.endswith(".localhost"):
        return (True, "ok") if profile == "dev" else (False, "loopback")

    try:
        literal: Optional[IPAddress] = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    candidates = [literal] if literal is not None else (_resolve(host) if resolve else [])
    for ip in candidates:
        reason = _ip_block_reason(ip, profile)
        if reason:
            return False, f"{reason} ({ip})"
    return True, "ok"


async def ensure_url_allowed(url: str, profile: str = "public") -> None:
    """Lanza BlockedURLError si la URL no está permitida. La resolución DNS corre fuera del event loop."""
    ok, reason = await asyncio.to_thread(check_url, url, profile)
    if not ok:
        raise BlockedURLError(f"URL bloqueada por Sirius Guard ({profile}): {reason}")


def cdp_blocked_patterns(allow_localhost: bool) -> List[str]:
    """Patrones para Network.setBlockedURLs: misma política que check_url, para http y https."""
    hosts = [
        "169.254.*",
        "metadata.google.internal",
        "10.*",
        "192.168.*",
        "0.0.0.0",
        *[f"172.{n}.*" for n in range(16, 32)],
    ]
    if not allow_localhost:
        hosts += ["127.*", "localhost", "[::1]"]
        hosts += [f"100.{n}.*" for n in range(64, 128)]
    patterns: List[str] = []
    for scheme in ("http", "https"):
        for h in hosts:
            # "10.*" ya cubre puertos; un host exacto necesita su forma con y sin puerto.
            patterns += [f"{scheme}://{h}"] if h.endswith("*") else [f"{scheme}://{h}/*", f"{scheme}://{h}:*"]
    patterns.append("file://*")
    patterns += ["*coinhive*", "*cryptoloot*", "*coin-hive*", "*monerominer*", "*webminerpool*", "*minr*"]
    return patterns
