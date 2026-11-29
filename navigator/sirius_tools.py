"""
Herramientas de Sirius: cada una se define aquí una sola vez (ver sirius_registry.py).

Las siete originales con mcp=True son las que usa Orion Rigel por MCP: su nombre, firma y docstring
forman el esquema que publica el servidor, así que no se cambian sin avisar a Rigel. Las del piloto
automático (fase 4) solo se agregan.
El bot de Orion solo ve las que tienen bot=True, filtradas por max_perm.
"""

import json
import logging
import os
from typing import Optional

from navigator import autopilot, sirius_core
from navigator.dom_extractor import extract_design_spec
from navigator.policy import NavDecision
from navigator.sirius_registry import autopilot_options, capability, current_tab, dump

logger = logging.getLogger("orionXn.sirius.tools")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_URL_DOC = "URL pública de la página."


def _is_http(value: str) -> bool:
    return value.startswith(("http://", "https://"))


# --- Herramientas MCP (Rigel); check_stock y extract_page también las usa el bot -----------


@capability(timeout_s=45.0, bot=False)  # el bot usa sirius_audit (Markdown)
async def sirius_audit_cart(url: str, wait_seconds: float = 3.0) -> str:
    """
    Navega a un checkout de hosting o tienda online, espera a que los cálculos AJAX de precios
    se estabilicen, y extrae el desglose completo: precio base, RAM, disco, add-ons,
    descuentos promocionales y costo mensual recurrente real.
    """
    logger.info(f"Auditando carrito en: {url}")
    async with current_tab(url) as cdp:
        res = await sirius_core.audit_cart(cdp, url, wait_seconds)
    return dump(res)


@capability(
    timeout_s=30.0,
    triggers=("stock", "disponibilidad", "disponible", "agotado", "sin stock", "hay stock"),
    params_doc={
        "url": "URL del producto, servidor dedicado o VPS.",
        "keywords": "Palabras clave opcionales que deben aparecer en la página.",
    },
)
async def sirius_check_stock(url: str, keywords: Optional[str] = None) -> str:
    """
    Verifica atómicamente si un servidor dedicado, VPS o producto en la URL dada está
    'In Stock', 'Out of Stock' o requiere cotización personalizada.
    """
    logger.info(f"Verificando stock en: {url}")
    async with current_tab(url) as cdp:
        res = await sirius_core.check_stock(cdp, url, keywords)
    return dump(res)


@capability(
    timeout_s=30.0,
    triggers=("selector css", "extrae la página", "extrae la pagina", "extrae el contenido", "extrae los enlaces"),
    params_doc={
        "url": _URL_DOC,
        "selector": "Selector CSS opcional para extraer solo esos elementos.",
    },
)
async def sirius_extract_page(url: str, selector: Optional[str] = None) -> str:
    """
    Extrae el contenido de texto limpio, metadatos y enlaces de una página web renderizada con JavaScript.
    Si se proporciona un selector CSS, extrae solo los elementos que coincidan.
    """
    logger.info(f"Extrayendo página: {url}")
    async with current_tab(url) as cdp:
        res = await sirius_core.extract_page(cdp, url, selector)
    return dump(res)


# --- Herramientas solo MCP (Rigel): ejecutan JS, escriben en disco o dependen de la pestaña ---


@capability(max_perm=0, bot=False)
async def sirius_evaluate_js(url: str, expression: str) -> str:
    """
    Navega a una URL y evalúa una expresión o función JavaScript arbitraria en el contexto de la página,
    retornando el valor serializado en JSON.
    """
    logger.info(f"Evaluando JS en: {url}")
    async with current_tab(url) as cdp:
        await cdp.navigate(url)
        await sirius_core.settle(cdp, 1.5)
        res = await cdp.evaluate(expression)
    return dump(res)


@capability(max_perm=0, bot=False)
async def sirius_screenshot(url: str, output_path: Optional[str] = None) -> str:
    """
    Navega a la URL dada y captura un screenshot completo de la página, guardándolo en la ruta especificada.
    """
    logger.info(f"Capturando screenshot de: {url}")
    final_path = output_path or os.path.join(PROJECT_ROOT, "sirius_capture.png")
    async with current_tab(url) as cdp:
        await cdp.navigate(url)
        await sirius_core.settle(cdp, 2.0)
        await cdp.screenshot(final_path)
    return json.dumps({"status": "SUCCESS", "saved_path": final_path})


@capability(max_perm=0, bot=False)
async def sirius_download_file(
    url_or_selector: str, page_url: Optional[str] = None, output_dir: Optional[str] = None
) -> str:
    """
    Descarga explícitamente un documento o archivo (PDF, ZIP, CSV, imagen, etc.) desde una página web o enlace
    únicamente cuando el usuario lo solicita (ej: 'descárgame esto'). Desbloquea temporalmente las descargas
    hacia un directorio seguro y las vuelve a bloquear inmediatamente tras completarse.
    """
    logger.info(f"Iniciando descarga explícita solicitada por usuario: {url_or_selector}")
    direct = _is_http(url_or_selector)
    async with current_tab(url_or_selector if direct else None, page_url) as cdp:
        if page_url and not direct:
            await cdp.navigate(page_url)
            await sirius_core.settle(cdp, 2.0)
        res = await cdp.download_file_or_document(url_or_selector, download_dir=output_dir)
    return dump(res)


@capability(max_perm=0, bot=False)
async def sirius_extract_design_spec(url: str, selector: str, wait_seconds: float = 1.5) -> str:
    """
    Navega a la URL dada y extrae la especificación profunda de diseño
    (Box Model, computed styles, bordes, radios concéntricos, SVG vectorial nativo, tipografía y assets)
    del selector CSS indicado para su replicación 1:1 en Figma.
    """
    logger.info(f"Extrayendo DOM Design Spec en: {url} con selector '{selector}'")
    async with current_tab(url) as cdp:
        if url:
            await cdp.navigate(url)
            await sirius_core.settle(cdp, wait_seconds)
        spec = await extract_design_spec(cdp, selector)
    return dump(spec)


# --- Piloto automático (estilo LAYA): solo MCP. Rigel puede decidir paso a paso con
# navigate/snapshot/act, o delegar la meta completa a run_goal (reglas → S1 local → S2). ---------


@capability(max_perm=0, bot=False, timeout_s=30.0)
async def sirius_navigate(url: str) -> str:
    """
    Navega la pestaña de Sirius a la URL, espera a que la página se estabilice y devuelve un snapshot
    compacto: título, texto visible y controles interactivos indexados (e1, e2…) para usar con sirius_act.
    """
    async with current_tab(url) as cdp:
        await cdp.navigate(url)
        await sirius_core.settle(cdp, 2.0)
        state = await autopilot.snapshot(cdp)
    return dump(autopilot.compact(state))


@capability(max_perm=0, bot=False, timeout_s=15.0)
async def sirius_snapshot() -> str:
    """
    Devuelve el snapshot compacto de la página abierta en la pestaña de Sirius (sin navegar):
    título, texto visible y controles interactivos indexados (e1, e2…) para usar con sirius_act.
    """
    async with current_tab() as cdp:
        state = await autopilot.snapshot(cdp)
    return dump(autopilot.compact(state))


@capability(max_perm=0, bot=False, timeout_s=30.0)
async def sirius_act(operation: str, target_id: Optional[str] = None, text_value: Optional[str] = None) -> str:
    """
    Ejecuta una acción sobre la página abierta usando los ids del último snapshot y devuelve el snapshot nuevo.
    operation: CLICK, TYPE_TEXT, PRESS_ENTER, SCROLL_DOWN, SCROLL_UP o WAIT.
    target_id: id del control (ej. e3) para CLICK y TYPE_TEXT. text_value: texto para TYPE_TEXT.
    """
    decision = NavDecision(
        thought="sirius_act", operation=operation.strip().upper(), target_id=target_id, text_value=text_value
    )
    if decision.operation not in autopilot.OPERATIONS or decision.operation in ("DONE", "BLOCKED", "SELECT"):
        raise ValueError(f"Operación no soportada: {operation}")
    async with current_tab() as cdp:
        await autopilot.act(cdp, decision)
        await cdp.wait_until_stable(max_wait=1.5)
        state = await autopilot.snapshot(cdp)
    return dump(autopilot.compact(state))


@capability(max_perm=0, bot=False, timeout_s=120.0)
async def sirius_run_goal(url: str, goal: str, max_steps: int = 12) -> str:
    """
    Piloto automático: navega a la URL y cumple la meta en lenguaje natural paso a paso
    (clics, escritura, scroll). Cada paso lo decide primero una regla o el modelo local S1
    y solo si no hay confianza suficiente se consulta a un LLM (el del cliente vía sampling si lo
    soporta, si no el de Orion). Si no hay LLM disponible devuelve status "needs_decision" con el
    snapshot para seguir con sirius_act. Con url vacía continúa en la página actual.
    """
    async with current_tab(url) as cdp:
        res = await autopilot.run_goal(cdp, url or None, goal, max_steps, **autopilot_options())
    res["history"] = [
        {k: h.get(k) for k in ("step", "operation", "target_id", "action", "decision_path", "status")}
        for h in res.get("history", [])
    ]
    return dump(res)


# --- Herramientas solo del bot (respuesta en Markdown para Discord) ---------------------------


@capability(
    timeout_s=90.0,  # recorre varias fuentes con Chromium; con 25s se cortaba a mitad de la cacería
    mcp=False,
    triggers=("sirius", "sabueso", "cacería", "caceria", "rastrea", "hunt"),
    description=(
        "Suelta al sabueso autónomo Sirius Pointer para rastrear la web abierta sin restricciones. "
        "Puede buscar cualquier cosa: ofertas de hardware, servidores baremetal, componentes, documentación, "
        "papers o noticias, descubriendo fuentes y extrayendo resultados estructurados."
    ),
    params_doc={
        "query": "Orden o consulta en lenguaje natural (ej: 'dedicados i7 baratos en chicago', 'rtx 3080 ti usada chile').",
        "sources": "Cantidad de fuentes o dominios a infiltrar (default 3).",
        "items": "Cantidad máxima de presas a retornar (default 15).",
        "verify_cart": "Si es True, pasa la presa a Sirius Dogo para morder y auditar el carrito de compra.",
    },
)
async def sirius_hunt(query: str, sources: int = 3, items: int = 15, verify_cart: bool = False) -> str:
    """Suelta a Sirius Pointer para rastrear cualquier objetivo en la web de forma autónoma."""
    from navigator.pointer import SiriusPointerEngine

    engine = SiriusPointerEngine(headless=True)  # valida cada URL con el guard "public"
    report = await engine.point(
        command_or_query=query,
        max_sources=sources,
        max_items=items,
        hand_off_to_dogo=verify_cart,
    )
    if report.get("status") != "success":
        return f"⚠️ Sirius Pointer no pudo completar la cacería: {report.get('message', 'Sin resultados')}"

    lines = [
        f"🐕🧭 **[Sirius Pointer] Cacería completada para: '{query}'**",
        f"📊 Fuentes visitadas: {len(report.get('sources_visited', []))} | Presas extraídas: {report.get('total_accepted')}",
        "",
    ]
    for i, it in enumerate(report.get("results", [])[:10], 1):
        price_str = f" • **${it['price']} {it['currency']}**" if it.get("price") is not None else ""
        lines.append(f"**{i}. {it['title']}**{price_str}")
        if it.get("url"):
            lines.append(f"   🔗 {it['url']}")
        snippet = it.get("snippet", "").replace("\n", " ")[:120]
        if snippet:
            lines.append(f"   📝 *{snippet}...*")

    if report.get("dogo_audits"):
        lines.append("\n🦷 **Auditorías de Carrito (Sirius Dogo):**")
        lines.extend(f"   - {d['url']} -> {d.get('dogo_audit', {}).get('title')}" for d in report["dogo_audits"])
    return "\n".join(lines)


@capability(
    timeout_s=45.0,
    mcp=False,
    triggers=("checkout", "carrito", "dogo", "precio real", "tarifas ocultas", "costo recurrente"),
    description=(
        "Suelta a Sirius Dogo para auditar a fondo un checkout, carrito o página con AJAX de precios. "
        "Extrae desglose de tarifas ocultas, RAM, discos, add-ons, descuentos y calcula el precio recurrente real."
    ),
    params_doc={
        "url": "URL del checkout, carrito o página de orden.",
        "wait_seconds": "Segundos de margen para estabilización de cálculos AJAX (default 3.0).",
    },
)
async def sirius_audit(url: str, wait_seconds: float = 3.0) -> str:
    """Versión del bot de sirius_audit_cart: mismo núcleo, respuesta en Markdown."""
    async with current_tab(url) as cdp:
        data = await sirius_core.audit_cart(cdp, url, wait_seconds) or {}

    output = [
        "🦷 **[Sirius Dogo] Auditoría de Carrito Completada**",
        f"📦 **Plan:** {data.get('title', 'Orden Detectada')}",
        f"🌐 **URL:** {url}\n",
        "📋 **Desglose Extraído:**",
    ]
    summary_text = (data.get("summary") or "").strip()
    output.append(summary_text[:1800] if summary_text else "*(No se detectó tabla de resumen explícita)*")
    if data.get("pricesSample"):
        output.append(f"\n💵 **Cifras de Precio Detectadas:** {', '.join(data['pricesSample'][:10])}")
    return "\n".join(output)
