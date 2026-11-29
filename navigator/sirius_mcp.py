"""
Sirius MCP Server — Autonomous Browser Inspection & Deal Verification Engine
Exposes Sirius CDP capabilities as standard Model Context Protocol (MCP) tools.
"""

import asyncio
import functools
import inspect
import logging
import os
import sys
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any, AsyncIterator, Dict, List, Optional

# Asegurar encoding UTF-8 en canales de stdio de Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Asegurar path para importar CDPClient
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(CURRENT_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from mcp import types as mcp_types
from mcp.server.mcpserver import Context, MCPServer

import telemetry
from navigator import sirius_registry
from navigator.cdp_client import CDPClient
from navigator.policy import NavDecision, build_messages, parse_decision

# Logs a stderr para no corromper el canal JSON-RPC de stdout (una línea JSON por registro;
# ORION_LOG_FORMAT=text para texto). Si ya hay logging configurado (bot en proceso), no lo toca.
telemetry.setup_logging(level=logging.INFO, stream=sys.stderr)
logger = logging.getLogger("orionXn.sirius.mcp")


def _mcp_caller() -> str:
    """Caller de las trazas que abre este servidor MCP (Rigel / Antigravity). ORION_MCP_CLIENT lo afina."""
    client = os.environ.get("ORION_MCP_CLIENT", "").strip().lower()
    return f"mcp:{client}" if client else "mcp"


# Puerto CDP propio del MCP (Rigel): separado del bot (9222) y de sirius_cli (9228)
# para que ningún proceso cierre el navegador de otro.
MCP_CDP_PORT = int(os.environ.get("SIRIUS_MCP_CDP_PORT", "9230"))
# Perfil "dev": Rigel hace QA de apps en localhost; metadatos cloud y redes privadas siguen bloqueados.
GUARD_PROFILE = "dev"

# Instanciar el servidor MCPServer (MCP 2.x)
mcp = MCPServer(
    "sirius",
    instructions="Sirius Autonomous Browser & Deal Extraction Engine for deep web inspection, cart auditing, and live stock verification.",
)

_cdp_instance: Optional[CDPClient] = None
_cdp_lock = asyncio.Lock()
# La sesión es una sola pestaña con estado (design_spec/download sin URL usan la página actual):
# las herramientas se serializan para que dos llamadas no naveguen la misma pestaña a la vez.
_tab_lock = asyncio.Lock()


async def get_cdp() -> CDPClient:
    """Singleton seguro para reutilizar la sesión de CDP."""
    global _cdp_instance
    async with _cdp_lock:
        if _cdp_instance is None or _cdp_instance.ws is None or _cdp_instance.ws.closed:
            logger.info(
                f"Iniciando CDPClient del MCP en puerto {MCP_CDP_PORT} (GPU D3D11 solo en Windows, allow_localhost=True)..."
            )
            _cdp_instance = CDPClient(port=MCP_CDP_PORT, headless=True, use_gpu=True, allow_localhost=True)
            await _cdp_instance.start()
        return _cdp_instance


# Contexto MCP de la petición en curso (para pedir sampling al cliente desde el piloto automático)
_request_ctx: ContextVar[Optional[Context]] = ContextVar("sirius_mcp_request_ctx", default=None)


async def _sample_decision(goal: str, state: Dict[str, Any], history: List[Dict[str, Any]]) -> Optional[NavDecision]:
    """S2 con el LLM del propio cliente (Rigel) vía MCP sampling. None si el cliente no lo soporta."""
    ctx = _request_ctx.get()
    if ctx is None:
        return None
    try:
        caps = ctx.client_capabilities
    except Exception:
        return None
    if caps is None or getattr(caps, "sampling", None) is None:
        return None
    system, user = build_messages(goal, state, history)
    res = await ctx.session.create_message(
        messages=[
            mcp_types.SamplingMessage(role="user", content=mcp_types.TextContent(type="text", text=user["content"]))
        ],
        system_prompt=system["content"],
        max_tokens=600,
        temperature=0.1,
    )
    content = res.content
    text = content.text if getattr(content, "type", None) == "text" else ""
    return parse_decision(text)


def _with_request_context(fn):
    """Añade un parámetro `ctx: Context` (el SDK lo inyecta y no aparece en el esquema) y lo publica en _request_ctx."""
    sig = inspect.signature(fn)

    @functools.wraps(fn)
    async def wrapper(*args, ctx: Optional[Context] = None, **kwargs):
        token = _request_ctx.set(ctx)
        try:
            return await fn(*args, **kwargs)
        finally:
            _request_ctx.reset(token)

    ctx_param = inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, default=None, annotation=Optional[Context])
    wrapper.__signature__ = sig.replace(parameters=[*sig.parameters.values(), ctx_param])
    wrapper.__annotations__ = {**getattr(fn, "__annotations__", {}), "ctx": Optional[Context]}
    return wrapper


# Herramientas que pueden pedir sampling al cliente (las 7 de Rigel no lo necesitan y no se tocan)
_NEEDS_REQUEST_CONTEXT = {"sirius_run_goal"}


class DevRuntime:
    """Entorno del MCP: guard "dev" y la pestaña persistente, una herramienta a la vez."""

    profile = GUARD_PROFILE
    sampler = staticmethod(_sample_decision)
    handoff = True  # sin LLM disponible, run_goal devuelve el control a Rigel con el snapshot

    @asynccontextmanager
    async def tab(self) -> AsyncIterator[CDPClient]:
        async with _tab_lock:
            yield await get_cdp()


sirius_registry.set_runtime(DevRuntime())
sirius_registry.load()

# Las herramientas se definen una sola vez en navigator/sirius_tools.py: el esquema MCP sale de su
# nombre, firma y docstring, igual que cuando estaban escritas aquí.
for _cap in sirius_registry.mcp_capabilities():
    _traced = telemetry.traced("sirius", caller=_mcp_caller)(_cap.fn)
    _fn = _with_request_context(_traced) if _cap.name in _NEEDS_REQUEST_CONTEXT else _traced
    mcp.tool()(_fn)


if __name__ == "__main__":
    logger.info("Iniciando Sirius FastMCP Server...")
    # Con ORION_TELEMETRY_INGEST_URL, los spans de Rigel viajan solos a OCI; si no, con `sync_oci.py telemetry`.
    telemetry.start_forwarder()
    mcp.run()
