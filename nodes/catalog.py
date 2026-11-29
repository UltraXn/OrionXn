"""Catálogo de la constelación: una sola fuente de verdad para nodos, servicios y sus partes.

Fuente: Vault/10-Proyectos/Protocolo_OmniMesh_AutoSync.md (sección 4) más las partes
de Sirius que existen en navigator/ (Pointer, Dogo) y Canis, que Nero describe como
la parte de Dogo que detecta.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

# kind: "nodo" = máquina que se conecta a la malla (tiene presencia);
#       "servicio" = componente de software de orion; "parte" = sub-módulo de un servicio.
KINDS = ("nodo", "servicio", "parte")


@dataclass(frozen=True)
class Node:
    node_id: str
    star: str
    kind: str
    role: str
    env: str
    channel: str = ""
    aliases: Tuple[str, ...] = ()
    parent: str = ""
    tools: Tuple[str, ...] = ()

    @property
    def label(self) -> str:
        return f"{self.star} ({self.node_id})" if self.kind == "nodo" else self.star


CATALOG: Tuple[Node, ...] = (
    Node(
        node_id="AGY-IDE", star="Rigel", kind="nodo",
        role="Forja central de código: Antigravity IDE, compilación Rust y trabajo pesado de GPU. Cliente MCP de Sirius.",
        env="PC de Nero, Windows 11, RTX 3080 Ti",
        channel="dispatch_task_to_agy(target_node='AGY-IDE'), WebSocket /ws/agy?node=AGY-IDE",
        aliases=("rigel", "orion rigel", "ide", "agy ide", "antigravity", "pc", "workstation"),
        tools=("dispatch_task_to_agy", "read_agy_task_reply", "pc_control"),
    ),
    Node(
        node_id="AGY-Termux", star="Bellatrix", kind="nodo",
        role="Centinela móvil: patrullaje de redes, cosecha continua y sensores del teléfono.",
        env="Android (Termux), Xiaomi POCO X7 Pro",
        channel="dispatch_task_to_agy(target_node='AGY-Termux'), herramientas termux_*",
        aliases=("bellatrix", "termux", "agy termux", "telefono", "celular", "movil", "android"),
        tools=("termux_battery_status", "termux_device_location", "termux_device_speak", "find_my_phone"),
    ),
    Node(
        node_id="AGY-Kali", star="Betelgeuse", kind="nodo",
        role="Red Team: pentesting, auditoría AST y payloads en sandbox.",
        env="WSL2 (Kali Linux) en el PC de Nero",
        channel="dispatch_to_agy_kali, manage_wsl_agy_kali",
        aliases=("betelgeuse", "kali", "agy kali", "wsl", "kali linux"),
        tools=("dispatch_to_agy_kali", "manage_wsl_agy_kali"),
    ),
    Node(
        node_id="OCI", star="Alnilam", kind="nodo",
        role="Hub central y producción: aquí corre el bot de Discord, la API y la memoria compartida.",
        env="Oracle Cloud VPS (Ubuntu, Docker)",
        channel="es el propio bot en producción; despliegue con scripts/oci_safe_push.py",
        aliases=("alnilam", "oci", "hub", "servidor", "nube", "agy server", "produccion"),
    ),
    Node(
        node_id="Navigator/Deals", star="Sirius", kind="servicio",
        role="El sabueso: navegador CDP propio, servidor MCP de 7 herramientas y caza de ofertas.",
        env="navigator/ (sirius_mcp.py, sirius_core.py, browser_pool.py)",
        channel="herramientas sirius_* del bot y MCP para Rigel",
        aliases=("sirius", "navigator", "navegador", "sabueso", "deals"),
        tools=("sirius_audit_cart", "sirius_check_stock", "sirius_extract_page", "sirius_evaluate_js",
               "sirius_screenshot", "sirius_download_file", "sirius_extract_design_spec", "fast_browser_navigate"),
    ),
    Node(
        node_id="sirius-pointer", star="Sirius Pointer", kind="parte", parent="Navigator/Deals",
        role="Reconocimiento de fuentes y caza de ofertas en marketplaces; puede soltar a Dogo sobre lo que encuentra.",
        env="navigator/pointer/, scripts/run_pointer.py",
        aliases=("pointer", "sirius pointer"),
        tools=("sirius_hunt",),
    ),
    Node(
        node_id="sirius-dogo", star="Sirius Dogo", kind="parte", parent="Navigator/Deals",
        role="Muerde y audita carritos y checkouts: precio real, tarifas ocultas, costos recurrentes y stock.",
        env="sirius_audit_cart (navigator/sirius_tools.py)",
        aliases=("dogo", "doggo", "sirius dogo", "sirius doggo"),
        tools=("sirius_audit_cart",),
    ),
    Node(
        node_id="sirius-canis", star="Sirius Canis", kind="parte", parent="sirius-dogo",
        role="La parte de Dogo que detecta: olfatea la página y señala qué morder. Aún no tiene módulo propio en el código.",
        env="dentro de Sirius Dogo",
        aliases=("canis", "sirius canis"),
    ),
    Node(
        node_id="Compactor/Context", star="Mintaka", kind="servicio",
        role="Ceñidor de tokens: poda y compacta el contexto de las conversaciones sin perder lo verbatim.",
        env="compactor/",
        aliases=("mintaka", "compactor", "compactador"),
    ),
)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(text.lower().replace("-", " ").replace("_", " ").replace("/", " ").split())


def _build_index() -> Dict[str, Node]:
    index: Dict[str, Node] = {}
    for node in CATALOG:
        for key in (node.node_id, node.star, *node.aliases):
            index.setdefault(_norm(key), node)
    return index


_INDEX = _build_index()


def resolve(name: str) -> Optional[Node]:
    """Devuelve el nodo para un id técnico, nombre estelar o alias ('Rigel', 'agy-ide', 'doggo')."""
    key = _norm(name)
    if not key:
        return None
    if key in _INDEX:
        return _INDEX[key]
    if key.startswith("orion "):
        return _INDEX.get(key[6:])
    return None


def by_id(node_id: str) -> Optional[Node]:
    for node in CATALOG:
        if node.node_id == node_id:
            return node
    return None


def nodes(kind: Optional[str] = None) -> List[Node]:
    return [n for n in CATALOG if kind is None or n.kind == kind]


def children(node: Node) -> List[Node]:
    return [n for n in CATALOG if n.parent == node.node_id]


def canonical_target(target: str) -> str:
    """Normaliza el destino de dispatch_task_to_agy: 'Rigel' -> 'AGY-IDE'. 'all' y lo desconocido pasan igual."""
    raw = str(target or "all").strip()
    if raw.lower() in ("all", "todos", "*"):
        return "all"
    node = resolve(raw)
    return node.node_id if node and node.kind == "nodo" else raw
