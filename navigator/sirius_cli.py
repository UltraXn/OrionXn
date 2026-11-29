#!/usr/bin/env python3
"""
Sirius CLI — Interfaz de Línea de Comandos para Inspección Visual y Auditoría QA con Sirius CDP.
Permite ejecutar capturas y auditorías de DOM con un solo comando sin crear scripts temporales.

Uso:
  python -m navigator.sirius_cli --url http://localhost:3000/?tab=documents --theme light --screenshot doc.png --audit
  python -m navigator.sirius_cli --tab appointments --viewport 1280x800 --theme light --screenshot appt_laptop.png
  python -m navigator.sirius_cli --batch dashboard,appointments,documents --theme light --output-dir ./audit_results
"""

import argparse
import asyncio
import json
import os
import sys
from typing import Any, Dict, Optional

# UTF-8 en terminales de Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(CURRENT_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from navigator.cdp_client import CDPClient

DEFAULT_AUTH_PAYLOAD = {
    "id": "dr-diego-silva",
    "email": "diegoalejandrosilvagomez@gmail.com",
    "name": "Dr. Diego Silva",
    "role": "admin",
    "tp": "12345",
    "clinic": "Clínica Veterinaria Mv Diego Silva",
    "allowedModules": [],
}

DEEP_AUDIT_JS = r"""
(() => {
    const report = {
        title: document.title,
        url: window.location.href,
        viewport: { width: window.innerWidth, height: window.innerHeight },
        theme: document.documentElement.classList.contains("dark") ? "dark" : "light",
        windowOverflowX: document.documentElement.scrollWidth > window.innerWidth + 2,
        clippedElements: [],
        darkInLightIssues: [],
        i18nIssues: [],
        hasLoadersOrSkeletons: false
    };

    const isLight = report.theme === "light";

    // 1. Detectar si hay skeletons o loaders activos
    const loaders = document.querySelectorAll(".animate-pulse, .animate-spin, [data-loading='true']");
    if (loaders.length > 0) {
        report.hasLoadersOrSkeletons = true;
    }

    // 2. Helper de luminancia RGB
    function getLuminance(rgbStr) {
        const match = rgbStr.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
        if (!match) return null;
        const r = parseInt(match[1]), g = parseInt(match[2]), b = parseInt(match[3]);
        const a = match[4] !== undefined ? parseFloat(match[4]) : 1.0;
        if (a <= 0.05) return null; // Transparente o casi transparente
        return 0.299 * r + 0.587 * g + 0.114 * b;
    }

    // 3. Helper de snippet seguro de elemento
    function getSnippet(el) {
        const tag = el.tagName.toLowerCase();
        const id = el.id ? `#${el.id}` : "";
        const cls = typeof el.className === "string" ? el.className.split(" ").slice(0, 4).join(".") : "";
        const text = (el.innerText || el.textContent || el.value || el.placeholder || "").trim().slice(0, 40);
        return `<${tag}${id}${cls ? " ." + cls : ""}> "${text}"`;
    }

    // 4. Auditoría Geométrica de Clipping / Desbordamiento en Subcontenedores
    const allInteractive = Array.from(document.querySelectorAll("button, input, select, .card, [role='button'], nav, form"));
    for (const el of allInteractive) {
        if (!el.offsetParent && el.offsetWidth === 0) continue;
        const parent = el.parentElement;
        if (!parent) continue;

        const parentStyle = window.getComputedStyle(parent);
        const elRect = el.getBoundingClientRect();
        const parentRect = parent.getBoundingClientRect();

        // Si el padre tiene overflow hidden o clip y el hijo sobresale del borde derecho
        const parentOverflowX = parentStyle.overflowX;
        const isClippingContainer = parentOverflowX === "hidden" || parentOverflowX === "clip";

        if (isClippingContainer && elRect.right > parentRect.right + 2) {
            report.clippedElements.push({
                element: getSnippet(el),
                parent: getSnippet(parent),
                overflowPx: Math.round(elRect.right - parentRect.right),
                reason: "Elemento recortado en el margen derecho del contenedor"
            });
        }

        // Detectar si un input o botón tiene texto cortado severamente
        if (el.scrollWidth > el.clientWidth + 4 && parentOverflowX !== "auto" && parentOverflowX !== "scroll") {
            const style = window.getComputedStyle(el);
            if (style.overflow === "hidden" || style.textOverflow === "ellipsis") {
                // Posible truncamiento no deseado
                if (el.tagName === "INPUT" && el.clientWidth < 100) {
                    report.clippedElements.push({
                        element: getSnippet(el),
                        reason: `Input con ancho muy reducido (${Math.round(el.clientWidth)}px), texto o placeholder potencialmente mutilado`
                    });
                }
            }
        }
    }

    // 5. Auditoría Cromática de Modo Claro (Dark Elements in Light Mode)
    if (isLight) {
        const darkCheckElements = Array.from(document.querySelectorAll("button, [role='button'], .pill, [aria-pressed='true']"));
        for (const el of darkCheckElements) {
            if (!el.offsetParent && el.offsetWidth === 0) continue;

            const style = window.getComputedStyle(el);
            const bg = style.backgroundColor;
            const lum = getLuminance(bg);

            // Si el fondo es oscuro (< 60) y tiene texto claro en modo claro
            if (lum !== null && lum < 60) {
                // Excluir elementos intencionales si hubiera (ej. botones flotantes contrastados específicos con permiso)
                const text = (el.innerText || el.textContent || "").trim();
                const cls = el.className || "";

                // Si es un botón o píldora de filtro activo
                report.darkInLightIssues.push({
                    element: getSnippet(el),
                    text: text,
                    backgroundColor: bg,
                    luminance: Math.round(lum),
                    classes: typeof cls === "string" ? cls.slice(0, 100) : "",
                    reason: "Elemento interactivo con fondo negro/oscuro discordante en Modo Claro"
                });
            }
        }
    }

    // 6. Auditoría de i18n y Claves Crudas
    const bodyText = document.body.innerText || "";
    const rawKeyRegex = /\\b([a-zA-Z0-9_-]+:[a-zA-Z0-9_.-]{3,})\\b/g;
    let match;
    const foundKeys = new Set();
    while ((match = rawKeyRegex.exec(bodyText)) !== null) {
        const k = match[1];
        if (!k.startsWith("http:") && !k.startsWith("https:") && !k.includes("2026") && !k.includes("127.0.0.1") && !k.includes("localhost")) {
            foundKeys.add(k);
        }
    }
    report.i18nIssues = Array.from(foundKeys);

    return report;
})()
"""


async def run_single_audit(
    cdp: CDPClient,
    url: str,
    theme: str = "light",
    viewport: str = "1440x900",
    screenshot_path: Optional[str] = None,
    perform_audit: bool = True,
    wait_seconds: float = 1.5,
) -> Dict[str, Any]:
    """Ejecuta navegación, inyección de tema/auth, captura de pantalla y auditoría profunda."""
    # 1. Ajustar Viewport
    try:
        w_str, h_str = viewport.lower().split("x")
        vw, vh = int(w_str), int(h_str)
        is_mobile = vw < 600
        await cdp.call(
            "Emulation.setDeviceMetricsOverride", width=vw, height=vh, deviceScaleFactor=1.0, mobile=is_mobile
        )
    except Exception as e:
        print(f"⚠️ [Sirius] No se pudo emular viewport {viewport}: {e}")

    # 2. Navegar primero a la URL
    print(f"🌐 [Sirius] Navegando a: {url}...")
    await cdp.navigate(url)
    await asyncio.sleep(wait_seconds)

    # 3. Inyectar sesión de Auth y Tema en localStorage si es posible
    setup_js = f"""
    (() => {{
        try {{
            localStorage.setItem("veticlinic_auth_user", JSON.stringify({json.dumps(DEFAULT_AUTH_PAYLOAD)}));
            localStorage.setItem("veticlinic_theme", "{theme}");
        }} catch (e) {{}}
        try {{
            if ("{theme}" === "dark") {{
                document.documentElement.classList.add("dark");
                document.documentElement.style.colorScheme = "dark";
            }} else {{
                document.documentElement.classList.remove("dark");
                document.documentElement.style.colorScheme = "light";
            }}
        }} catch (e) {{}}
    }})()
    """
    await cdp.evaluate(setup_js)
    await asyncio.sleep(0.4)

    # 4. Capturar Screenshot si se solicitó
    if screenshot_path:
        os.makedirs(os.path.dirname(os.path.abspath(screenshot_path)), exist_ok=True)
        await cdp.screenshot(screenshot_path)
        print(f"📸 [Sirius] Screenshot guardado en: {screenshot_path}")

    # 5. Ejecutar Auditoría Profunda si se solicitó
    audit_data: Dict[str, Any] = {}
    if perform_audit:
        print("🔍 [Sirius] Ejecutando auditoría profunda de DOM, geometría y coherencia temática...")
        raw_res = await cdp.evaluate(DEEP_AUDIT_JS)
        audit_data = raw_res if isinstance(raw_res, dict) else json.loads(raw_res)

    return audit_data


async def main():
    parser = argparse.ArgumentParser(description="Sirius CDP CLI — Suite Autónoma de Inspección Visual y QA")
    parser.add_argument("--url", type=str, default="http://localhost:3000", help="URL base o completa a inspeccionar")
    parser.add_argument("--tab", type=str, help="Nombre de pestaña a auditar (ej: appointments, documents, patients)")
    parser.add_argument(
        "--theme", type=str, choices=["light", "dark"], default="light", help="Tema a aplicar (light o dark)"
    )
    parser.add_argument(
        "--viewport", type=str, default="1440x900", help="Dimensiones de pantalla (ej: 1440x900, 1280x800, 390x844)"
    )
    parser.add_argument("--screenshot", type=str, help="Ruta de destino para guardar la captura PNG")
    parser.add_argument(
        "--audit", action="store_true", help="Ejecutar análisis profundo de DOM (clipping, temas, i18n)"
    )
    parser.add_argument(
        "--batch",
        type=str,
        help="Lista separada por comas de pestañas a auditar (ej: dashboard,appointments,documents)",
    )
    parser.add_argument("--output-dir", type=str, help="Directorio para guardar screenshots e informes en lote")
    parser.add_argument(
        "--sections", action="store_true", help="Auditar y capturar cada sección individual de la página"
    )
    parser.add_argument(
        "--port",
        type=int,
        default=9228,
        help="Puerto CDP para conexión o nueva instancia (por defecto 9228 para aislar de Antigravity)",
    )
    parser.add_argument("--wait", type=float, default=1.5, help="Segundos de espera tras navegación para hidratación")

    args = parser.parse_args()

    print(f"🚀 [Sirius CLI] Conectando motor CDP blindado en puerto {args.port} con aceleración GPU...")
    cdp = CDPClient(port=args.port, headless=True, use_gpu=True, allow_localhost=True)
    await cdp.start()

    try:
        if args.batch:
            tabs = [t.strip() for t in args.batch.split(",") if t.strip()]
            out_dir = args.output_dir or os.getcwd()
            os.makedirs(out_dir, exist_ok=True)
            batch_results = {}

            print(f"📦 [Sirius CLI] Iniciando auditoría en lote de {len(tabs)} pestañas...")
            for tab in tabs:
                target_url = f"http://localhost:3000/?tab={tab}"
                shot_path = os.path.join(out_dir, f"sirius_{tab}_{args.theme}.png")
                res = await run_single_audit(
                    cdp,
                    target_url,
                    theme=args.theme,
                    viewport=args.viewport,
                    screenshot_path=shot_path,
                    perform_audit=True,
                    wait_seconds=args.wait,
                )
                batch_results[tab] = res

            report_file = os.path.join(out_dir, f"sirius_batch_audit_{args.theme}.json")
            with open(report_file, "w", encoding="utf-8") as f:
                json.dump(batch_results, f, indent=2, ensure_ascii=False)
            print(f"\n📊 [Sirius CLI] Informe consolidado guardado en: {report_file}")

        else:
            target_url = args.url
            if args.tab and "?" not in target_url:
                target_url = f"{target_url.rstrip('/')}/?tab={args.tab}"
            elif args.tab and "?" in target_url:
                target_url = f"{target_url}&tab={args.tab}"

            res = await run_single_audit(
                cdp,
                target_url,
                theme=args.theme,
                viewport=args.viewport,
                screenshot_path=args.screenshot,
                perform_audit=args.audit,
                wait_seconds=args.wait,
            )

            if args.sections:
                print("\n" + "=" * 60)
                print("🛰️ [Sirius CLI] AUDITORÍA DETALLADA SECCIÓN POR SECCIÓN")
                print("=" * 60)
                sections_js = r"""
                (() => {
                    const sections = Array.from(document.querySelectorAll(".et_pb_section, section"));
                    return sections.map((sec, idx) => {
                        const id = sec.id || sec.getAttribute("admin_label") || `seccion_${idx}`;
                        const rect = sec.getBoundingClientRect();
                        const style = window.getComputedStyle(sec);
                        const bg = style.backgroundColor;

                        const textNodes = Array.from(sec.querySelectorAll("h1, h2, h3, h4, h5, h6, p, ul, ol, .et_pb_blurb, .et_pb_module_header"));
                        const texts = textNodes.map(t => {
                            const tStyle = window.getComputedStyle(t);
                            const content = (t.innerText || t.textContent || "").trim().slice(0, 90);
                            return {
                                tag: t.tagName.toLowerCase(),
                                classes: typeof t.className === "string" ? t.className.slice(0, 80) : "",
                                text: content,
                                color: tStyle.color,
                                fontSize: tStyle.fontSize,
                                fontWeight: tStyle.fontWeight
                            };
                        }).filter(t => t.text.length > 0);

                        return {
                            index: idx,
                            id: id,
                            classes: typeof sec.className === "string" ? sec.className.slice(0, 100) : "",
                            top: rect.top + window.scrollY,
                            height: Math.round(rect.height),
                            backgroundColor: bg,
                            texts: texts
                        };
                    });
                })()
                """
                sec_list = await cdp.evaluate(sections_js)
                if isinstance(sec_list, str):
                    try:
                        sec_list = json.loads(sec_list)
                    except Exception:
                        sec_list = []

                out_dir = args.output_dir or os.path.join(PROJECT_ROOT, "downloads", "sirius_sections")
                os.makedirs(out_dir, exist_ok=True)

                print(f"📦 [Sirius] Detectadas {len(sec_list)} secciones principales.")
                for s in sec_list:
                    s_idx = s.get("index", 0)
                    s_id = s.get("id", f"sec_{s_idx}").replace("/", "_").replace(" ", "_")
                    s_top = s.get("top", 0)
                    s_bg = s.get("backgroundColor", "")
                    s_texts = s.get("texts", [])

                    print(
                        f"\n🏷️ Sección #{s_idx} [ID: '{s_id}'] — Top: {s_top}px, Altura: {s.get('height')}px, Fondo: {s_bg}"
                    )

                    # Scroll a la sección
                    await cdp.evaluate(f"window.scrollTo(0, Math.max(0, {s_top} - 80));")
                    await asyncio.sleep(0.4)

                    # Screenshot de la sección
                    shot_file = os.path.join(out_dir, f"sirius_sec_{s_idx}_{s_id}.png")
                    try:
                        await cdp.screenshot(shot_file)
                        print(f"   📸 Captura guardada: {shot_file}")
                    except Exception as e:
                        print(f"   ⚠️ Error capturando screenshot: {e}")

                    # Análisis de contraste y legibilidad de textos
                    def parse_rgb(rgb_str: str):
                        try:
                            m = rgb_str.replace("rgba(", "").replace("rgb(", "").replace(")", "").split(",")
                            if len(m) >= 3:
                                return int(float(m[0].strip())), int(float(m[1].strip())), int(float(m[2].strip()))
                        except (ValueError, TypeError):
                            pass
                        return 255, 255, 255

                    bg_r, bg_g, bg_b = parse_rgb(s_bg)
                    bg_lum = 0.299 * bg_r + 0.587 * bg_g + 0.114 * bg_b
                    is_bg_dark = bg_lum < 110

                    for t in s_texts[:6]:
                        t_color = t.get("color", "")
                        tr, tg, tb = parse_rgb(t_color)
                        t_lum = 0.299 * tr + 0.587 * tg + 0.114 * tb
                        is_t_dark = t_lum < 110

                        issue = ""
                        if is_bg_dark and is_t_dark:
                            issue = "❌ [CONTRASTE CRÍTICO] Texto oscuro sobre fondo oscuro"
                        elif not is_bg_dark and not is_t_dark:
                            issue = "❌ [CONTRASTE CRÍTICO] Texto claro sobre fondo claro"

                        tag = t.get("tag")
                        snippet = t.get("text", "")[:45].replace("\n", " ")
                        print(f'   - <{tag}> "{snippet}" | Color: {t_color} (Lum {int(t_lum)}) {issue}')

            if args.audit:
                print("\n" + "=" * 60)
                print("📋 RESULTADOS DE LA AUDITORÍA SIRIUS:")
                print("=" * 60)
                print(f"🔹 Título: {res.get('title')}")
                print(f"🔹 Tema: {res.get('theme')}")
                print(f"🔹 Desbordamiento de ventana horizontal: {res.get('windowOverflowX')}")
                print(f"🔹 Elementos recortados / desbordados en contenedor: {len(res.get('clippedElements', []))}")
                for item in res.get("clippedElements", []):
                    print(f"   ❌ {item.get('element')}: {item.get('reason')}")

                print(f"🔹 Elementos oscuros en Modo Claro: {len(res.get('darkInLightIssues', []))}")
                for item in res.get("darkInLightIssues", []):
                    print(
                        f"   ⚠️ {item.get('element')} | Bg: {item.get('backgroundColor')} (Lum {item.get('luminance')})"
                    )

                print(f"🔹 Problemas de i18n / claves crudas: {len(res.get('i18nIssues', []))}")
                for k in res.get("i18nIssues", []):
                    print(f"   🌐 Clave cruda: {k}")

                print("=" * 60)

    finally:
        await cdp.close()
        print("🏁 [Sirius CLI] Sesión finalizada correctamente.")


if __name__ == "__main__":
    asyncio.run(main())
