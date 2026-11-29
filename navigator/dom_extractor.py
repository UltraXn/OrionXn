"""
DOM Design Spec Extractor — Sirius CDP
Extrae la geometría exacta, Box Model, computed CSS, SVG vectorial nativo
y assets de un elemento DOM para su replicación 1:1 en Figma.
"""

import json
from typing import Any, Dict

EXTRACTOR_JS = r"""
((targetSelector) => {
    const root = document.querySelector(targetSelector);
    if (!root) {
        return { error: `Element not found for selector: '${targetSelector}'` };
    }

    function parsePx(val) {
        if (!val) return 0;
        const n = parseFloat(val);
        return isNaN(n) ? 0 : Math.round(n * 100) / 100;
    }

    function parseColor(val) {
        if (!val || val === 'transparent' || val === 'rgba(0, 0, 0, 0)') return null;
        return val;
    }

    function getCleanFont(fontFamily) {
        if (!fontFamily) return 'Inter';
        const first = fontFamily.split(',')[0].replace(/['"]/g, '').trim();
        return first || 'Inter';
    }

    function inspectNode(el, depth = 0) {
        if (!el || depth > 10) return null;

        // Elementos invisibles
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden') return null;

        const rect = el.getBoundingClientRect();
        const tag = el.tagName.toLowerCase();

        // Si es SVG o elemento SVG raíz
        if (tag === 'svg') {
            return {
                type: 'SVG',
                tag: 'svg',
                name: el.getAttribute('aria-label') || el.id || 'Svg_Icon',
                width: parsePx(rect.width) || 24,
                height: parsePx(rect.height) || 24,
                svgString: el.outerHTML,
                color: parseColor(style.color) || parseColor(style.fill) || '#FFFFFF'
            };
        }

        // Si es imagen <img>
        if (tag === 'img') {
            const src = el.currentSrc || el.src || '';
            let mcUser = null;
            const alt = (el.alt || '').trim();
            const matchUrl = src.match(/(?:avatars|avatar|head|helm)\/([a-zA-Z0-9_]+)/i);
            if (matchUrl) {
                mcUser = matchUrl[1];
            } else if (alt && !alt.includes(' ') && alt.length >= 3 && alt.length <= 16) {
                mcUser = alt;
            }

            return {
                type: 'IMAGE',
                tag: 'img',
                name: mcUser ? `Minecraft_Avatar_${mcUser}` : (alt || 'Image'),
                width: parsePx(rect.width) || 32,
                height: parsePx(rect.height) || 32,
                src: src,
                minecraftUsername: mcUser,
                borderRadius: {
                    tl: parsePx(style.borderTopLeftRadius),
                    tr: parsePx(style.borderTopRightRadius),
                    br: parsePx(style.borderBottomRightRadius),
                    bl: parsePx(style.borderBottomLeftRadius)
                }
            };
        }

        // Si es nodo hoja de solo texto
        const hasNoChildren = el.children.length === 0;
        const textContent = (el.textContent || '').trim();
        if (hasNoChildren && textContent.length > 0) {
            return {
                type: 'TEXT',
                tag,
                name: `Text: ${textContent.slice(0, 20)}`,
                text: textContent,
                width: parsePx(rect.width),
                height: parsePx(rect.height),
                fontFamily: getCleanFont(style.fontFamily),
                fontSize: parsePx(style.fontSize) || 14,
                fontWeight: style.fontWeight || '400',
                lineHeight: style.lineHeight,
                letterSpacing: style.letterSpacing,
                color: parseColor(style.color) || '#FFFFFF',
                textAlign: style.textAlign || 'left',
                textTransform: style.textTransform
            };
        }

        // Contenedor / Frame
        const children = [];
        for (const child of Array.from(el.children)) {
            const childNode = inspectNode(child, depth + 1);
            if (childNode) {
                children.push(childNode);
            }
        }

        // Detección de texto directo en nodos mixtos (ej: <div>Icon Texto</div>)
        const directText = Array.from(el.childNodes)
            .filter(n => n.nodeType === Node.TEXT_NODE && n.textContent.trim().length > 0)
            .map(n => n.textContent.trim())
            .join(' ');

        if (directText && children.length > 0) {
            // Si el texto directo no está encapsulado, agregar nodo de texto hijo
            children.unshift({
                type: 'TEXT',
                tag: 'span',
                name: `Text: ${directText.slice(0, 20)}`,
                text: directText,
                width: parsePx(rect.width),
                height: parsePx(rect.height),
                fontFamily: getCleanFont(style.fontFamily),
                fontSize: parsePx(style.fontSize) || 14,
                fontWeight: style.fontWeight || '400',
                color: parseColor(style.color) || '#FFFFFF'
            });
        }

        const display = style.display;
        const isFlex = display === 'flex' || display === 'inline-flex';
        const isGrid = display === 'grid' || display === 'inline-grid';

        const borderTopW = parsePx(style.borderTopWidth);
        const borderRightW = parsePx(style.borderRightWidth);
        const borderBottomW = parsePx(style.borderBottomWidth);
        const borderLeftW = parsePx(style.borderLeftWidth);
        const maxBorderW = Math.max(borderTopW, borderRightW, borderBottomW, borderLeftW);

        // Detectar si representa avatar de Minecraft por dataset o clase
        let mcUserFromContainer = null;
        if (el.dataset.player || el.dataset.username) {
            mcUserFromContainer = el.dataset.player || el.dataset.username;
        } else if (el.classList.contains('minecraft-avatar') || el.classList.contains('player-avatar')) {
            mcUserFromContainer = el.getAttribute('data-player') || el.getAttribute('title') || null;
        }

        return {
            type: 'FRAME',
            tag,
            name: el.id ? `#${el.id}` : (el.className && typeof el.className === 'string' && el.className.trim() ? el.className.split(' ').slice(0, 2).join('.') : tag),
            minecraftUsername: mcUserFromContainer,
            width: parsePx(rect.width),
            height: parsePx(rect.height),
            layout: {
                isFlex,
                isGrid,
                direction: (style.flexDirection === 'column' || style.flexDirection === 'column-reverse') ? 'VERTICAL' : 'HORIZONTAL',
                gap: parsePx(style.gap) || parsePx(style.columnGap) || parsePx(style.rowGap) || 0,
                alignItems: style.alignItems,
                justifyContent: style.justifyContent,
                paddingTop: parsePx(style.paddingTop),
                paddingRight: parsePx(style.paddingRight),
                paddingBottom: parsePx(style.paddingBottom),
                paddingLeft: parsePx(style.paddingLeft)
            },
            style: {
                backgroundColor: parseColor(style.backgroundColor),
                backgroundImage: style.backgroundImage !== 'none' ? style.backgroundImage : null,
                opacity: parsePx(style.opacity) !== 1 ? parsePx(style.opacity) : 1,
                borderRadius: {
                    tl: parsePx(style.borderTopLeftRadius),
                    tr: parsePx(style.borderTopRightRadius),
                    br: parsePx(style.borderBottomRightRadius),
                    bl: parsePx(style.borderBottomLeftRadius)
                },
                border: maxBorderW > 0 ? {
                    width: maxBorderW,
                    color: parseColor(style.borderTopColor) || parseColor(style.borderColor) || '#333333',
                    style: style.borderTopStyle
                } : null,
                boxShadow: style.boxShadow !== 'none' ? style.boxShadow : null
            },
            children
        };
    }

    return inspectNode(root);
})
"""


async def extract_design_spec(cdp, selector: str) -> Dict[str, Any]:
    """
    Ejecuta la extracción profunda de DOM Design Spec en el contexto activo de CDP.
    """
    escaped_selector = json.dumps(selector)
    js_code = f"({EXTRACTOR_JS})({escaped_selector})"
    res = await cdp.evaluate(js_code)
    if isinstance(res, dict) and res.get("error"):
        raise ValueError(res["error"])
    return res
