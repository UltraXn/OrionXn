"""Encender el PC de Nero (Rigel) por Wake-on-LAN.

OCI no está en la red de la casa, así que el paquete mágico lo manda Bellatrix
(AGY-Termux) cuando está en el mismo WiFi: orion le envía la acción de hardware
"wake_on_lan" por el WebSocket y el cliente de Termux la ejecuta
(ver scripts/termux/wake_on_lan.py).

Variables de entorno:
    WAKE_PC_MAC        MAC de la tarjeta de red del PC (por defecto la de "Ethernet 2").
    WAKE_PC_BROADCAST  Dirección de broadcast de la LAN (por defecto 192.0.2.255).
    WAKE_PC_PORT       Puerto UDP (por defecto 9).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from typing import Any, Awaitable, Callable, Dict, Optional

from nodes import catalog
from nodes.presence import Presence, get_presence

logger = logging.getLogger("orionXn.nodes")

DEFAULT_MAC = "00:11:22:33:44:55"
DEFAULT_BROADCAST = "192.0.2.255"
DEFAULT_PORT = 9
WATCH_S = 5 * 60
WATCH_EVERY_S = 15

_MAC_RE = re.compile(r"^[0-9A-F]{12}$")


def normalize_mac(mac: str) -> str:
    """'00-11-22-33-44-55' -> '00:11:22:33:44:55'. Lanza ValueError si no es una MAC."""
    raw = re.sub(r"[^0-9A-Fa-f]", "", str(mac or "")).upper()
    if not _MAC_RE.match(raw):
        raise ValueError(f"MAC no válida: '{mac}'")
    return ":".join(raw[i:i + 2] for i in range(0, 12, 2))


def magic_packet(mac: str) -> bytes:
    """6 bytes 0xFF seguidos de la MAC repetida 16 veces."""
    mac_bytes = bytes.fromhex(normalize_mac(mac).replace(":", ""))
    return b"\xff" * 6 + mac_bytes * 16


def target_config() -> Dict[str, Any]:
    port = os.environ.get("WAKE_PC_PORT", "")
    return {
        "mac": normalize_mac(os.environ.get("WAKE_PC_MAC") or DEFAULT_MAC),
        "broadcast": os.environ.get("WAKE_PC_BROADCAST") or DEFAULT_BROADCAST,
        "port": int(port) if port.isdigit() else DEFAULT_PORT,
    }


def _rigel_online(presence: Presence, since: Optional[float] = None) -> bool:
    """Rigel conectado por WebSocket o con señal reciente (posterior a `since` si se da)."""
    rigel = catalog.resolve("Rigel")
    row = presence.snapshot().get(rigel.node_id) if rigel else None
    if not row:
        return False
    if since is None:
        return bool(row.get("ws")) or presence.status(rigel.node_id)["icon"] == "🟢"
    return bool(row.get("last_seen")) and float(row["last_seen"]) > since


def _explain_error(error: str) -> str:
    low = error.lower()
    if "no está conectado" in low or "no esta conectado" in low:
        return "⚠️ Bellatrix no está conectada a orion ahora, así que no hay quien mande la señal desde la casa."
    if "tiempo de espera" in low or "timeout" in low:
        return ("⚠️ Bellatrix no respondió. Puede que su cliente de Termux todavía no tenga la acción "
                "`wake_on_lan` (falta agregar scripts/termux/wake_on_lan.py) o que esté fuera del WiFi de la casa.")
    if "desconocid" in low or "unknown" in low or "no soportad" in low:
        return "⚠️ El cliente de Termux de Bellatrix no conoce la acción `wake_on_lan`: falta agregar scripts/termux/wake_on_lan.py."
    return f"⚠️ Bellatrix no pudo mandar la señal: {error}"


async def watch_rigel(sent_at: float, notify: Callable[[str], Awaitable[Any]],
                      presence: Optional[Presence] = None,
                      timeout_s: float = WATCH_S, every_s: float = WATCH_EVERY_S) -> bool:
    """Espera a que Rigel dé señal después de `sent_at` y avisa por `notify` en ambos casos."""
    presence = presence or get_presence()
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        await asyncio.sleep(every_s)
        if _rigel_online(presence, since=sent_at):
            await notify("🟢 Rigel (tu PC) ya está prendido y conectado a orion.")
            return True
    minutes = int(timeout_s // 60)
    await notify(
        f"🔴 Pasaron {minutes} minutos y Rigel no dio señal. Puede que el PC sí haya prendido pero Antigravity "
        "no esté abierto, o que Wake-on-LAN no esté activo en la BIOS o en Windows."
    )
    return False


async def tool_wake_pc(permission_level: int = 0, api_cog: Any = None,
                       presence: Optional[Presence] = None,
                       notify: Optional[Callable[[str], Awaitable[Any]]] = None) -> str:
    """Pide a Bellatrix que mande el paquete mágico al PC. Solo el Creador."""
    if permission_level != 0:
        return "⛔ Solo Nero puede prender su PC."
    presence = presence or get_presence()
    if _rigel_online(presence):
        return "🟢 Rigel ya está conectado: el PC está prendido."
    if not (api_cog and hasattr(api_cog, "dispatch_hardware_action")):
        return "⚠️ La API de orion no está disponible para hablar con Bellatrix."
    try:
        params = target_config()
    except ValueError as e:
        return f"⚠️ Revisa WAKE_PC_MAC: {e}"

    sent_at = time.time()
    res = await api_cog.dispatch_hardware_action("wake_on_lan", params, timeout=15.0, node_hint="termux")
    if not isinstance(res, dict) or res.get("status") == "error":
        error = res.get("error", "sin detalle") if isinstance(res, dict) else str(res)
        return _explain_error(str(error))

    msg = (f"📡 Bellatrix mandó la señal de encendido a {params['mac']}. "
           "El PC suele tardar uno o dos minutos en arrancar")
    if notify:
        asyncio.create_task(watch_rigel(sent_at, notify, presence))
        msg += "; te aviso cuando Rigel se conecte."
    else:
        msg += "."
    return msg
