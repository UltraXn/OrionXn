"""
Sirius Core — capacidades de Sirius independientes del transporte.

Las usan el bot de Orion (en proceso, perfil de seguridad "public") y el servidor MCP
`sirius_mcp.py` (Rigel / Antigravity, perfil "dev"). No importa el paquete `mcp`,
así que el contenedor de OCI no lo necesita.
"""

import asyncio
import json
import logging
from typing import Any, Dict, Optional

import telemetry
from navigator.cdp_client import CDPClient
from navigator.guard import ensure_url_allowed

logger = logging.getLogger("orionXn.sirius.core")


async def settle(cdp: CDPClient, max_wait: float) -> None:
    """Espera a que la página se estabilice (como mucho `max_wait` s), medida como span `cdp settle`."""
    async with telemetry.span("cdp", "settle", wait_s=max_wait):
        await cdp.wait_until_stable(max_wait=max_wait)


async def audit_cart(cdp: CDPClient, url: str, wait_seconds: float = 3.0) -> Dict[str, Any]:
    """Navega a un checkout y extrae título, resumen y muestra de precios tras estabilizar el AJAX."""
    await cdp.navigate(url)

    # Esperar margen para estabilización AJAX
    await settle(cdp, wait_seconds)
    for _ in range(10):
        has_dots = await cdp.evaluate("document.body.innerText.includes('Monthly Price: ...') || document.body.innerText.includes('Calculating...')")
        if not has_dots:
            break
        await asyncio.sleep(0.5)

    js_extract = """
    (() => {
        const getText = (el) => (el ? (el.innerText || el.textContent || "").trim() : "");

        // Resumen del pedido
        const summaryEl = document.querySelector("#order-summary, .order-summary, .sidebar-summary, .cart-total, [class*='summary'], .checkout-summary");
        const orderSummary = getText(summaryEl);

        // Precios detectados
        const allNodes = Array.from(document.querySelectorAll("span, div, p, b, strong, td, th, h1, h2, h3, h4, h5, li"));
        const priceMatches = [];
        for (const el of allNodes) {
            if (el.children.length === 0) {
                const txt = getText(el);
                if (txt.includes("$") || /\\b\\d+\\.\\d{2}\\b/.test(txt)) {
                    priceMatches.push(txt);
                }
            }
        }

        // Título del plan
        const title = getText(document.querySelector("h1, h2, .plan-title, .product-title, .title"));

        return {
            title: title,
            summary: orderSummary,
            pricesSample: priceMatches.slice(0, 20)
        };
    })()
    """
    return await cdp.evaluate(js_extract)


async def check_stock(cdp: CDPClient, url: str, keywords: Optional[str] = None) -> Dict[str, Any]:
    """Clasifica la página como IN_STOCK, OUT_OF_STOCK o UNKNOWN."""
    await cdp.navigate(url)
    await settle(cdp, 2.0)

    js_stock = """
    (() => {
        const bodyText = document.body.innerText.toLowerCase();
        const outOfStock = bodyText.includes("out of stock") || bodyText.includes("agotado") || bodyText.includes("sold out") || bodyText.includes("currently unavailable");
        const inStock = bodyText.includes("in stock") || bodyText.includes("en stock") || bodyText.includes("available now") || document.querySelector("button[type='submit'], .order-button, .checkout-button") !== null;

        return {
            title: document.title,
            isOutOfStock: outOfStock,
            isInStock: inStock && !outOfStock,
            status: outOfStock ? "OUT_OF_STOCK" : (inStock ? "IN_STOCK" : "UNKNOWN")
        };
    })()
    """
    return await cdp.evaluate(js_stock)


async def extract_page(cdp: CDPClient, url: str, selector: Optional[str] = None) -> Dict[str, Any]:
    """Texto limpio de la página (o de los nodos que coinciden con `selector`)."""
    await cdp.navigate(url)
    await settle(cdp, 2.0)

    escaped_selector = json.dumps(selector)
    js = f"""
    (() => {{
        const sel = {escaped_selector};
        if (sel) {{
            const nodes = Array.from(document.querySelectorAll(sel));
            return {{
                title: document.title,
                count: nodes.length,
                text: nodes.map(n => (n.innerText || n.textContent || '').trim()).filter(t => t.length > 0)
            }};
        }}
        return {{
            title: document.title,
            text: (document.body.innerText || '').slice(0, 15000)
        }};
    }})()
    """
    return await cdp.evaluate(js)


@telemetry.traced("sirius", "audit_cart_public")
async def audit_cart_public(url: str, wait_seconds: float = 3.0) -> Dict[str, Any]:
    """Auditoría de carrito para el bot: guard "public" y pestaña propia sin loopback."""
    await ensure_url_allowed(url, "public")
    async with CDPClient(headless=True, allow_localhost=False) as cdp:
        return await audit_cart(cdp, url, wait_seconds)
