"""
Registro único de herramientas de Sirius.

Cada herramienta se define una sola vez (firma + docstring + metadatos con @capability) en
`navigator/sirius_tools.py`. De ese registro salen:
- los esquemas OpenAI y los handlers que `tools.py` expone al bot (RBAC, timeouts, scoring);
- las herramientas del servidor MCP de Rigel (`sirius_mcp.py`), cuyo esquema genera el SDK
  a partir de la misma firma y docstring, así que no cambia mientras estas no cambien.

El entorno de ejecución (perfil del guard y de dónde sale la pestaña) lo fija quien registra:
por defecto es el del bot ("public", pestaña propia sin loopback); el MCP instala el suyo ("dev").
"""

import inspect
import json
import logging
import typing
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Tuple

import telemetry
from navigator.cdp_client import CDPClient
from navigator.guard import BlockedURLError, ensure_url_allowed

logger = logging.getLogger("orionXn.sirius.registry")

ToolFn = Callable[..., Awaitable[str]]

_JSON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean"}


@dataclass
class Capability:
    name: str
    fn: ToolFn
    description: str
    max_perm: int
    timeout_s: float
    bot: bool
    mcp: bool
    triggers: Tuple[str, ...] = ()
    params_doc: Dict[str, str] = field(default_factory=dict)

    def bot_schema(self) -> Dict[str, Any]:
        """Esquema OpenAI function-calling derivado de la firma."""
        props: Dict[str, Any] = {}
        required: List[str] = []
        hints = typing.get_type_hints(self.fn)
        for pname, param in inspect.signature(self.fn).parameters.items():
            ann = hints.get(pname, str)
            args = [a for a in typing.get_args(ann) if a is not type(None)]
            base = args[0] if typing.get_origin(ann) is typing.Union and len(args) == 1 else ann
            prop: Dict[str, Any] = {"type": _JSON_TYPES.get(base, "string")}
            if pname in self.params_doc:
                prop["description"] = self.params_doc[pname]
            props[pname] = prop
            if param.default is inspect.Parameter.empty:
                required.append(pname)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {"type": "object", "properties": props, "required": required},
            },
        }

    def coerce_args(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        """Filtra argumentos desconocidos y convierte tipos simples (el LLM a veces manda '3' por 3)."""
        hints = typing.get_type_hints(self.fn)
        out: Dict[str, Any] = {}
        for pname in inspect.signature(self.fn).parameters:
            if pname not in raw or raw[pname] is None:
                continue
            val = raw[pname]
            ann = hints.get(pname, str)
            args = [a for a in typing.get_args(ann) if a is not type(None)]
            base = args[0] if typing.get_origin(ann) is typing.Union and len(args) == 1 else ann
            try:
                if base is bool and isinstance(val, str):
                    val = val.strip().lower() in ("1", "true", "si", "sí", "yes")
                elif base in (int, float, str):
                    val = base(val)
            except (TypeError, ValueError):
                pass
            out[pname] = val
        return out


REGISTRY: Dict[str, Capability] = {}


def capability(
    *,
    max_perm: int = 1,
    timeout_s: float = 30.0,
    bot: bool = True,
    mcp: bool = True,
    triggers: Tuple[str, ...] = (),
    params_doc: Optional[Dict[str, str]] = None,
    description: Optional[str] = None,
) -> Callable[[ToolFn], ToolFn]:
    """
    Registra una herramienta de Sirius.
    max_perm: nivel RBAC más alto que puede usarla (0 Creador, 1 Confianza, 2 Comunidad).
    description: texto para el bot; si falta se usa el docstring (el MCP siempre usa el docstring).
    """

    def decorator(fn: ToolFn) -> ToolFn:
        name = fn.__name__
        if name in REGISTRY:
            raise ValueError(f"Herramienta Sirius duplicada: {name}")
        REGISTRY[name] = Capability(
            name=name,
            fn=fn,
            description=description or inspect.cleandoc(fn.__doc__ or name),
            max_perm=max_perm,
            timeout_s=timeout_s,
            bot=bot,
            mcp=mcp,
            triggers=tuple(t.lower() for t in triggers),
            params_doc=dict(params_doc or {}),
        )
        return fn

    return decorator


# --- Entorno de ejecución -------------------------------------------------------


class PublicRuntime:
    """Bot de Orion: guard "public" y una pestaña nueva del pool por llamada, sin loopback."""

    profile = "public"
    sampler = None  # el bot decide con su propio motor de inferencia (S2)
    handoff = False  # nunca devuelve el control a mitad de una meta

    @asynccontextmanager
    async def tab(self) -> AsyncIterator[CDPClient]:
        async with CDPClient(headless=True, allow_localhost=False) as cdp:
            yield cdp


_RUNTIME: Any = PublicRuntime()


def set_runtime(runtime: Any) -> None:
    """Lo llama el servidor MCP al arrancar para usar su perfil y su pestaña persistente."""
    global _RUNTIME
    _RUNTIME = runtime


def autopilot_options() -> Dict[str, Any]:
    """Cómo resuelve el piloto automático los pasos dudosos en este entorno (ver autopilot.decide)."""
    return {"sampler": getattr(_RUNTIME, "sampler", None), "handoff": bool(getattr(_RUNTIME, "handoff", False))}


@asynccontextmanager
async def current_tab(*urls: Optional[str]) -> AsyncIterator[CDPClient]:
    """Valida las URLs con el perfil activo y entrega la pestaña del entorno."""
    for url in urls:
        if url:
            await ensure_url_allowed(url, _RUNTIME.profile)
    async with _RUNTIME.tab() as cdp:
        yield cdp


def dump(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)


# --- Integración con el bot (tools.py) -----------------------------------------------


def load() -> None:
    import navigator.sirius_tools  # noqa: F401  (registra las herramientas al importarse)


def mcp_capabilities() -> List[Capability]:
    load()
    return [c for c in REGISTRY.values() if c.mcp]


def bot_capabilities() -> List[Capability]:
    load()
    return [c for c in REGISTRY.values() if c.bot]


def bot_tool_definitions() -> List[Dict[str, Any]]:
    return [c.bot_schema() for c in bot_capabilities()]


def bot_timeouts() -> Dict[str, float]:
    return {c.name: c.timeout_s for c in bot_capabilities()}


def is_allowed(name: str, perm_level: int) -> bool:
    """True si la herramienta no es de Sirius o si el nivel RBAC la permite."""
    cap = REGISTRY.get(name)
    return cap is None or perm_level <= cap.max_perm


def names_for_level(perm_level: int) -> List[str]:
    return [c.name for c in bot_capabilities() if perm_level <= c.max_perm]


def intent_score(name: str, check_intent: Callable[[list], bool]) -> int:
    """Puntos extra para retrieve_relevant_tools cuando la consulta contiene un trigger de la herramienta."""
    cap = REGISTRY.get(name)
    if cap is None or not cap.triggers:
        return 0
    return 90 if check_intent(list(cap.triggers)) else 0


def _make_handler(cap: Capability) -> Callable[..., Awaitable[str]]:
    async def handler(args: Dict[str, Any], perm: int, uid: int, cid: int) -> str:
        if perm > cap.max_perm:
            return f"⛔ Permiso denegado: '{cap.name}' requiere nivel {cap.max_perm} o superior."
        try:
            async with telemetry.span("sirius", cap.name):
                return await cap.fn(**cap.coerce_args(args or {}))
        except BlockedURLError as blocked:
            return f"⛔ RECHAZADO POR GUARDRAILS ANTI-SSRF: {blocked}"
        except Exception as e:  # el bot espera texto, no excepciones (el MCP sí las propaga)
            logger.exception("Error en %s: %s", cap.name, e)
            return f"❌ Error ejecutando {cap.name}: {e}"

    handler.__name__ = f"_disp_{cap.name}"
    return handler


def bot_dispatch() -> Dict[str, Callable[..., Awaitable[str]]]:
    return {c.name: _make_handler(c) for c in bot_capabilities()}
