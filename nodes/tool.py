"""Herramienta node_status y bloque de contexto de la constelación para el prompt."""

from __future__ import annotations

import os
import platform
import sqlite3
import sys
import time
from typing import List, Optional

from nodes import catalog
from nodes.presence import Presence, get_presence, humanize, iso


def self_node_id() -> Optional[str]:
    """Nodo donde corre este proceso (misma regla que sync_oci.get_current_node_id, con ORION_NODE primero)."""
    env = os.environ.get("ORION_NODE", "")
    node = catalog.resolve(env) if env else None
    if node and node.kind == "nodo":
        return node.node_id
    if os.path.exists("/data/data/com.termux") or "TERMUX_VERSION" in os.environ:
        return "AGY-Termux"
    if sys.platform.startswith("linux"):
        release = platform.uname().release.lower()
        if os.path.exists("/etc/wsl.conf") or "microsoft" in release or "wsl" in release:
            return "AGY-Kali"
        return "OCI"
    return "AGY-IDE"


def _last_span(kind: str) -> Optional[float]:
    """Último uso de un servicio según la telemetría (spans de ese kind), en epoch."""
    try:
        import telemetry

        path = telemetry.db_path()
        if not path.exists():
            return None
        with sqlite3.connect(str(path), timeout=3) as conn:
            row = conn.execute("SELECT MAX(ts) FROM spans WHERE kind = ?", (kind,)).fetchone()
        if not row or not row[0]:
            return None
        from datetime import datetime

        return datetime.fromisoformat(str(row[0]).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


_SERVICE_SPAN_KIND = {"Navigator/Deals": "sirius"}


def _status_line(node: catalog.Node, presence: Presence, here: Optional[str], now: float) -> str:
    if node.kind == "nodo":
        if node.node_id == here:
            return "🟢 aquí corre este proceso"
        st = presence.status(node.node_id, now=now)
        return f"{st['icon']} {st['text']}"
    kind = _SERVICE_SPAN_KIND.get(node.node_id)
    if kind:
        last = _last_span(kind)
        if last:
            return f"último uso hace {humanize(now - last)}"
        return "sin uso registrado en la telemetría"
    return ""


def prompt_block(permission_level: int = 0, presence: Optional[Presence] = None) -> str:
    """Bloque corto para el contexto dinámico: quién es quién y cómo está cada nodo."""
    if permission_level > 1:
        return ""
    presence = presence or get_presence()
    here = self_node_id()
    now = time.time()
    lines = [
        "[🌌 TU CONSTELACIÓN (tus nodos y servicios: habla de ellos por su nombre estelar; en herramientas usa el id técnico)]"
    ]
    lines.extend(
        f"- {node.star} = `{node.node_id}`: {node.role.split(':')[0]} · {node.env} · {_status_line(node, presence, here, now)}"
        for node in catalog.nodes("nodo")
    )
    for svc in catalog.nodes("servicio"):
        parts = []
        for child in catalog.children(svc):
            grand = catalog.children(child)
            sub = f" (incluye {', '.join(g.star.replace('Sirius ', '') for g in grand)})" if grand else ""
            parts.append(f"{child.star.replace('Sirius ', '')}{sub}")
        extra = f"; partes: {', '.join(parts)}" if parts else ""
        lines.append(f"- {svc.star}: {svc.role.split(':')[0]}{extra}")
    lines.append(
        "Para delegar a un nodo usa dispatch_task_to_agy con su id técnico. Para estado o detalle de uno usa node_status."
    )
    return "\n".join(lines)


def _detail(node: catalog.Node, presence: Presence, here: Optional[str], now: float) -> str:
    title = f"🌟 **{node.star}**" + (f" (`{node.node_id}`)" if node.kind == "nodo" else "")
    out = [title, f"- **Tipo:** {node.kind}"]
    if node.parent:
        parent = catalog.by_id(node.parent)
        out.append(f"- **Parte de:** {parent.star if parent else node.parent}")
    out.append(f"- **Rol:** {node.role}")
    out.append(f"- **Dónde vive:** {node.env}")
    if node.channel:
        out.append(f"- **Cómo hablarle:** {node.channel}")
    if node.tools:
        out.append(f"- **Herramientas:** {', '.join(f'`{t}`' for t in node.tools)}")
    kids = catalog.children(node)
    if kids:
        out.append(f"- **Partes:** {', '.join(k.star for k in kids)}")
    if node.aliases:
        out.append(f"- **También le dicen:** {', '.join(node.aliases)}")
    status = _status_line(node, presence, here, now)
    if status:
        out.append(f"- **Estado:** {status}")
    if node.kind == "nodo" and node.node_id != here:
        row = presence.snapshot().get(node.node_id) or {}
        if row.get("first_seen"):
            out.append(
                f"- **Visto por primera vez:** {iso(row['first_seen'])} · **última señal:** {iso(row.get('last_seen'))}"
            )
        if row.get("detail"):
            out.append(f"- **Último evento:** {row.get('via', '')} {row['detail']}".rstrip())
    return "\n".join(out)


def tool_node_status(node: str = "", permission_level: int = 0, presence: Optional[Presence] = None) -> str:
    """Estado de la constelación completa, o detalle de un nodo/servicio por nombre estelar o id."""
    if permission_level > 1:
        return "❌ El estado de los nodos de Nero es solo para el Creador y su círculo de confianza."
    presence = presence or get_presence()
    here = self_node_id()
    now = time.time()
    if node and node.strip().lower() not in ("all", "todos", "*"):
        found = catalog.resolve(node)
        if not found:
            names = ", ".join(n.star for n in catalog.CATALOG)
            return f"❓ No conozco el nodo '{node}'. Conozco: {names}."
        return _detail(found, presence, here, now)

    lines: List[str] = ["🌌 **Constelación de Orion**", "", "**Nodos**"]
    lines.extend(
        f"- **{n.star}** (`{n.node_id}`) · {n.env} · {_status_line(n, presence, here, now)}"
        for n in catalog.nodes("nodo")
    )
    lines += ["", "**Servicios**"]
    for svc in catalog.nodes("servicio"):
        status = _status_line(svc, presence, here, now)
        lines.append(f"- **{svc.star}**: {svc.role}" + (f" · {status}" if status else ""))
        for child in catalog.children(svc):
            lines.append(f"  - **{child.star}**: {child.role}")
            for grand in catalog.children(child):
                lines.append(f"    - **{grand.star}**: {grand.role}")
    return "\n".join(lines)
