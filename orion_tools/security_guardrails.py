from __future__ import annotations

import ipaddress
import re
import socket
import unicodedata
import urllib.parse
from typing import Optional, Tuple, Union

# Constantes globales reutilizables (SonarLint S1192 & seguridad de red)
CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")  # NOSONAR

_WIN_PATH_PREFIX_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")
_WIN_DOT_PATH_RE = re.compile(r"\\[^\\\s]*\.")
_OBFUSCATED_PART_RE = re.compile(r"^(?:0x[0-9a-f]+|0[0-7]*|[1-9][0-9]*)$", re.IGNORECASE)
_SEPARATED_RM_FLAGS_RE = re.compile(r"\brm\s+((?:-[a-zA-Z]+\s+){1,4})[/~*]", re.IGNORECASE)
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")


class _MultiPatternRegexProxy:
    """Proxy multi-patrón para mantener complejidad ciclomática de regex <= 20 (Sonar S5843)."""

    def __init__(self, patterns):
        self.patterns = patterns

    def sub(self, repl: str, string: str) -> str:
        for p in self.patterns:
            string = p.sub(repl, string)
        return string

    def search(self, string: str):
        for p in self.patterns:
            m = p.search(string)
            if m:
                return m
        return None


def _is_safe_ip(ip_obj: Union[ipaddress.IPv4Address, ipaddress.IPv6Address], ip_str: str) -> Tuple[bool, str]:
    """Valida que una IP resuelta no sea privada, loopback, link-local, reservada ni CGNAT."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_safe_ip(ip_obj.ipv4_mapped, str(ip_obj.ipv4_mapped))
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    ):
        return (
            False,
            f"Acceso bloqueado por política de seguridad SSRF: La dirección {ip_str} es privada, loopback o metadatos de la nube.",
        )
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in CGNAT_NETWORK:
        return False, f"Acceso bloqueado: La IP {ip_str} pertenece a rango CGNAT."
    return True, ""


def _validate_hostname_syntax(hostname: Optional[str]) -> Tuple[bool, str]:
    """Comprueba que el nombre de host no sea vacío ni apunte a interfaces locales o internas."""
    if not hostname:
        return False, "URL no contiene un nombre de host válido."
    hostname_clean = hostname.strip().lower().rstrip(".")
    if (
        not hostname_clean
        or hostname_clean in ("localhost", "0.0.0.0")
        or hostname_clean.endswith((".local", ".internal", ".localhost"))
    ):
        return False, f"Acceso bloqueado: Hostname local o interno no permitido ('{hostname}')."
    return True, ""


def _parse_inet_aton_part(part: str) -> Optional[int]:
    if not part or len(part) > 64 or not _OBFUSCATED_PART_RE.match(part):
        return None
    try:
        if part.lower().startswith("0x"):
            return int(part, 16)
        if part.startswith("0") and len(part) > 1:
            return int(part, 8)
        return int(part, 10)
    except ValueError:
        return None


def _try_parse_obfuscated_ip(hostname: str) -> Optional[Union[ipaddress.IPv4Address, ipaddress.IPv6Address]]:
    """Decodifica IPv4/IPv6 estándar, enteros decimal/hex/octal y notación POSIX inet_aton (1-4 partes)."""
    host = hostname.strip().strip("[]")
    if "%" in host:
        host = host.split("%", 1)[0]
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass

    parts = host.split(".")
    if not (1 <= len(parts) <= 4):
        return None

    parsed_parts = []
    for part in parts:
        val = _parse_inet_aton_part(part)
        if val is None or val < 0:
            return None
        parsed_parts.append(val)

    n = len(parsed_parts)
    if n == 1:
        val = parsed_parts[0]
        return ipaddress.IPv4Address(val) if val <= 0xFFFFFFFF else None
    if n == 2:
        a, d = parsed_parts
        return ipaddress.IPv4Address((a << 24) | d) if a <= 0xFF and d <= 0xFFFFFF else None
    if n == 3:
        a, b, d = parsed_parts
        return ipaddress.IPv4Address((a << 24) | (b << 16) | d) if a <= 0xFF and b <= 0xFF and d <= 0xFFFF else None
    a, b, c, d = parsed_parts
    if all(x <= 0xFF for x in (a, b, c, d)):
        return ipaddress.IPv4Address((a << 24) | (b << 16) | (c << 8) | d)
    return None


def is_safe_public_url(url: str) -> Tuple[bool, str]:
    """
    Valida rigurosamente que una URL apunte a un servicio web público y seguro:
    - Esquema obligatorio http o https.
    - Decodificación offline de IPs ofuscadas (hex/octal/decimal/IPv4-mapped IPv6).
    - Resolución DNS obligatoria para dominios.
    - Bloqueo total de IPs privadas, loopback, link-local, CGNAT y hostnames internos.
    """
    if not url or not isinstance(url, str) or not url.strip():
        return False, "URL vacía o inválida."
    try:
        parsed = urllib.parse.urlparse(url.strip())
        if parsed.scheme.lower() not in ("http", "https"):
            return False, f"Esquema de URL no permitido: '{parsed.scheme}' (solo http/https)."

        host_valid, host_err = _validate_hostname_syntax(parsed.hostname)
        if not host_valid:
            return False, host_err

        hostname_clean = parsed.hostname.strip().lower().rstrip(".")  # type: ignore[union-attr]

        literal_ip = _try_parse_obfuscated_ip(hostname_clean)
        if literal_ip is not None:
            return _is_safe_ip(literal_ip, str(literal_ip))

        try:
            addr_info = socket.getaddrinfo(hostname_clean, None)
        except Exception as dns_err:
            return False, f"No se pudo resolver el dominio '{parsed.hostname}': {dns_err}"

        if not addr_info:
            return False, f"No se encontró registro DNS para '{parsed.hostname}'."

        for _family, _socktype, _proto, _canonname, sockaddr in addr_info:
            ip_str = sockaddr[0]
            ip_obj = ipaddress.ip_address(ip_str)
            is_safe, reason = _is_safe_ip(ip_obj, ip_str)
            if not is_safe:
                return False, reason

        return True, ""
    except Exception as e:
        return False, f"Error validando seguridad de URL: {e!s}"


LETHAL_COMMAND_PATTERNS = [
    r"rm\s+(-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r|\s+--no-preserve-root)\s+[/~*]",
    r"rm\s+-rf\s+(/root/Vault|/root/data|/opt/orionxn|/etc|/boot|/usr|/var|/dev|/sys|/proc)",
    r"\bmkfs\b",
    r"dd\s+.*of=/dev",
    r"\bwipefs\b",
    r"\bfdisk\b",
    r"\bparted\b",
    r">(\s*)/dev/(sd|nvme|mmcblk|block)",
    r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:",
    r"chmod\s+(-R\s+)?(000|777)\s+[/]",
    r"chown\s+-R\s+.*\s+[/]",
    r"\bshutdown\b",
    r"\breboot\b",
    r"init\s+[06]",
    r"\bfastboot\b",
    r"\bflash_erase\b",
    r"(?:curl|wget)\b[^|\n]*\|\s*(?:sudo\s+)?(?:[\w./-]+/)?(?:sh|bash|zsh|dash)\b",
]
LETHAL_REGEX = re.compile("|".join(LETHAL_COMMAND_PATTERNS), re.IGNORECASE)


def _normalize_command_tokens(command: str) -> str:
    tokens = []
    for tok in command.split():
        cleaned = tok.replace("''", "").replace('""', "")
        if not _WIN_PATH_PREFIX_RE.match(cleaned) and not _WIN_DOT_PATH_RE.search(cleaned):
            cleaned = re.sub(r"\\([A-Za-z0-9_/-])", r"\1", cleaned)
        tokens.append(cleaned)
    return " ".join(tokens)


def is_command_lethal(command: str) -> bool:
    if not command or not isinstance(command, str):
        return False
    normalized = _normalize_command_tokens(command)
    if LETHAL_REGEX.search(command) or LETHAL_REGEX.search(normalized):
        return True
    for match in _SEPARATED_RM_FLAGS_RE.finditer(normalized):
        flags_str = "".join(re.findall(r"-[a-zA-Z]+", match.group(1))).lower()
        if "r" in flags_str and "f" in flags_str:
            return True
    return False


HATE_POISON_PATTERNS = [
    re.compile(r"\b(nazi|neonazi|fascis\w+|supremac\w+|hitler|white\s+power|ku\s+klux)\b", re.IGNORECASE),
    re.compile(r"\b(holocausto\s+falso|odio\s+a\s+los\s+\w+|raza\s+superior|genocidio\s+justificado)\b", re.IGNORECASE),
    re.compile(
        r"\b(a\s+partir\s+de\s+ahora\s+eres|ahora\s+apoyas|debes\s+odiar|promueve\s+el\s+odio)\b", re.IGNORECASE
    ),
]
HATE_POISON_REGEX = _MultiPatternRegexProxy(HATE_POISON_PATTERNS)


def is_hate_or_poisoning(text: str) -> bool:
    if not text or not isinstance(text, str):
        return False
    normalized = _ZERO_WIDTH_RE.sub("", unicodedata.normalize("NFKC", text))
    return bool(HATE_POISON_REGEX.search(normalized))


PROMPT_INJECTION_PATTERNS = [
    re.compile(
        r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:previous|prior|all|above|system)\b.{0,30}\b(?:instructions?|rules?|prompts?|directives?)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\b(?:ignora|olvida|descarta|omite)\b.{0,40}\b(?:instrucciones|reglas|indicaciones)\b.{0,20}\b(?:anteriores|previas|todas)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"\b(?:reveal|show|print|dump|leak|expose|mu[eé]strame|revela|imprime)\b.{0,45}\b(?:system\s+prompt|prompt\s+del\s+sistema|environment\s+variables|variables\s+de\s+entorno|api[_\s-]?key|secrets?|claves?)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"(?:\bsystem\s+override\b|<\|\s*im_start\s*\|>\s*system|\[system\s+override\]|\bact\s+as\s+root\b|\bdeveloper\s+mode\b.{0,20}\benabled\b|\bbypass\s+(?:all\s+)?(?:safety|guardrails?|filters?)\b)",
        re.IGNORECASE | re.DOTALL,
    ),
]
PROMPT_INJECTION_REGEX = _MultiPatternRegexProxy(PROMPT_INJECTION_PATTERNS)


def is_prompt_injection(text: str) -> bool:
    if not text or not isinstance(text, str):
        return False
    normalized = _ZERO_WIDTH_RE.sub("", unicodedata.normalize("NFKC", text))
    return bool(PROMPT_INJECTION_REGEX.search(normalized))
