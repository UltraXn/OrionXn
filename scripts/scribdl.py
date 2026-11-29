#!/usr/bin/env python3
"""
📄 Scribd, iLIDE & Web Document Downloader CLI (scribdl)
Módulo robusto para Termux y OCI: Descarga, extrae y compila documentos PDF
desde Scribd, iLIDE.INFO, visores PDF.js y páginas web dinámicas.
Implementa rotación de User-Agents, evasión de 403/429, cookies persistentes
y compilación nativa en ReportLab/img2pdf sin dependencia de Playwright/Chromium.
"""

import argparse
import json
import re
import sys
import tempfile
import time
import urllib.parse
import xml.sax.saxutils
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional

# Forzar codificación UTF-8 en terminal de Windows
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import img2pdf
import requests
from bs4 import BeautifulSoup

try:
    import io

    from PIL import Image as PILImage
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer
    from reportlab.platypus import Image as RLImage

    REPORTLAB_AVAILABLE = True
except ImportError:
    REPORTLAB_AVAILABLE = False


# =========================================================================
# CONFIGURACIÓN Y PERFILES DE NAVEGACIÓN
# =========================================================================

DEFAULT_DOWNLOAD_DIR = Path("/downloads/veterinaria")

USER_AGENTS = {
    "desktop": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "mobile": (
        "Mozilla/5.0 (Linux; Android 14; Pixel 8 Pro) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Mobile Safari/537.36"
    ),
    "scribd_app": "Scribd/13.15 (Linux; U; Android 14; es_ES)",
    "simple": "python-requests/2.31.0",
}

DEFAULT_HEADERS = {
    "User-Agent": USER_AGENTS["desktop"],
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
    "Sec-Ch-Ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}

SCRIBD_HEADERS = {
    "User-Agent": USER_AGENTS["scribd_app"],
    "Accept": "*/*",
    "Referer": "https://www.scribd.com/",
}


def sanitize_filename(name: str) -> str:
    """Limpia caracteres inválidos para crear nombres de archivo seguros en cualquier FS."""
    clean = re.sub(r'[\\/*?:"<>|]', "", name)
    clean = re.sub(r"\s+", "_", clean).strip("._ ")
    return clean[:120] if clean else f"documento_{int(time.time())}"


def create_session(ua_key: str = "desktop") -> requests.Session:
    """Crea una sesión requests con cookies persistentes y cabeceras de navegador reales."""
    session = requests.Session()
    headers = dict(DEFAULT_HEADERS)
    headers["User-Agent"] = USER_AGENTS.get(ua_key, USER_AGENTS["desktop"])
    session.headers.update(headers)
    return session


def request_with_retry(
    session: requests.Session,
    url: str,
    method: str = "GET",
    max_retries: int = 3,
    backoff_factor: float = 2.0,
    **kwargs,
) -> requests.Response:
    """
    Ejecuta peticiones HTTP con reintentos automáticos ante códigos 429 (Rate Limit),
    503 (Unavailable) y rotación de User-Agent ante código 403 (Forbidden).
    """
    attempt = 0
    last_response = None
    ua_keys = ["desktop", "mobile", "scribd_app", "simple"]

    while attempt < max_retries:
        attempt += 1
        try:
            res = session.request(method, url, **kwargs)
            last_response = res

            if res.status_code == 200:
                return res

            if res.status_code in (429, 503):
                # Rate limited o sobrecarga de servidor: aplicar backoff
                retry_after = res.headers.get("Retry-After")
                wait_time = float(retry_after) if retry_after and retry_after.isdigit() else (backoff_factor**attempt)
                time.sleep(min(wait_time, 10.0))
                continue

            if res.status_code == 403:
                # Evasión de bloqueo WAF/Cloudflare: rotar User-Agent y cabeceras
                next_ua = ua_keys[attempt % len(ua_keys)]
                session.headers["User-Agent"] = USER_AGENTS[next_ua]
                time.sleep(1.0)
                continue

            return res

        except (requests.ConnectionError, requests.Timeout) as e:
            if attempt >= max_retries:
                raise e
            time.sleep(backoff_factor**attempt)

    return last_response if last_response is not None else requests.Response()


# =========================================================================
# MOTOR SCRIBD (EMBEDS, IMÁGENES CDN Y CAPAS DE TEXTO)
# =========================================================================


def extract_scribd_id(url: str) -> str:
    """Extrae el ID numérico de cualquier enlace de Scribd."""
    match = re.search(r"scribd\.com/(?:doc|document|embeds|presentation)/(\d+)", url)
    return match.group(1) if match else ""


def build_text_pdf(
    soup: BeautifulSoup, pages_map: dict, output_path: Path, doc_title: str, session: requests.Session
) -> dict:
    """Compila un documento Scribd estructurado en texto/HTML con ReportLab."""
    if not REPORTLAB_AVAILABLE:
        return {"success": False, "error": "ReportLab no está disponible para renderizar capa de texto"}

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=letter,
        rightMargin=54,
        leftMargin=54,
        topMargin=40,
        bottomMargin=40,
    )
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "DocTitle",
        parent=styles["Heading1"],
        fontSize=16,
        leading=20,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=8,
    )
    subtitle_style = ParagraphStyle(
        "DocSubtitle",
        parent=styles["Heading2"],
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#1E3A8A"),
        spaceAfter=12,
    )
    body_style = ParagraphStyle(
        "DocBody",
        parent=styles["Normal"],
        fontSize=10,
        leading=14.5,
        textColor=colors.HexColor("#1F2937"),
        spaceAfter=10,
    )

    story = []

    # 1. Banners/imágenes si existen
    for pnum in sorted(pages_map.keys()):
        img_url = pages_map[pnum]
        try:
            img_res = session.get(img_url, headers=SCRIBD_HEADERS, timeout=20)
            if img_res.status_code == 200:
                im_pil = PILImage.open(io.BytesIO(img_res.content))
                w, h = im_pil.size
                aspect = h / w if w else 0.2
                target_w = min(480, w)
                target_h = target_w * aspect
                story.append(RLImage(io.BytesIO(img_res.content), width=target_w, height=target_h))
                story.append(Spacer(1, 14))
        except Exception:
            pass

    # 2. Extraer líneas de texto ordenadas por coordenada top
    lines = []
    text_divs = soup.find_all("div", class_="text_layer")
    for td in text_divs:
        for span in td.find_all("span", class_="a"):
            st = span.get("style", "")
            m = re.search(r"top:(\d+)px", st)
            top = int(m.group(1)) if m else 0
            txt = span.get_text().strip()
            if txt and txt not in ["\xa0", "Page 1 of 1"]:
                lines.append((top, txt))

    paras = []
    curr = []
    last_top = None
    for top, txt in lines:
        if last_top is not None and (top - last_top) > 180:
            if curr:
                paras.append(" ".join(curr))
            curr = [txt]
        else:
            curr.append(txt)
        last_top = top
    if curr:
        paras.append(" ".join(curr))

    for idx, p in enumerate(paras):
        esc_p = xml.sax.saxutils.escape(p)
        if idx == 0:
            story.append(Paragraph(esc_p, title_style))
        elif idx == 1 and len(p) < 80:
            story.append(Paragraph(esc_p, subtitle_style))
        else:
            story.append(Paragraph(esc_p, body_style))

    doc.build(story)
    return {
        "success": True,
        "title": doc_title,
        "pages": max(1, len(text_divs)),
        "pdf_path": str(output_path),
        "size_bytes": output_path.stat().st_size,
    }


def download_scribd_embed(doc_id: str, output_path: Path) -> dict:
    """Descarga un documento de Scribd a través de su endpoint embed sin restricciones."""
    embed_url = f"https://www.scribd.com/embeds/{doc_id}/content?start_page=1&view_mode=scroll"
    session = create_session(ua_key="scribd_app")
    session.headers.update(SCRIBD_HEADERS)

    res = request_with_retry(session, embed_url, max_retries=3, timeout=30)
    if res.status_code != 200:
        return {"success": False, "error": f"HTTP {res.status_code} al consultar embed de Scribd ({doc_id})"}

    soup = BeautifulSoup(res.text, "html.parser")
    raw_title = ""
    meta_page_count = None

    meta_m = re.search(r'"document"\s*:\s*(\{.*?\})', res.text)
    if meta_m:
        try:
            meta = json.loads(meta_m.group(1))
            raw_title = meta.get("title", "")
            meta_page_count = meta.get("page_count")
        except Exception:
            pass

    if not raw_title:
        title_el = soup.find("title") or soup.find("h1")
        raw_title = title_el.get_text().strip() if title_el else f"scribd_{doc_id}"
        raw_title = re.sub(r"\s*\|\s*Scribd.*$", "", raw_title, flags=re.IGNORECASE)

    doc_title = sanitize_filename(raw_title)
    pages_map = {}

    # Estrategia 1: Divs de páginas iniciales (outer_page_N) con atributos orig o src
    for div in soup.find_all("div", id=re.compile(r"outer_page_(\d+)")):
        m = re.search(r"outer_page_(\d+)", div["id"])
        if m:
            pnum = int(m.group(1))
            img = div.find("img", attrs={"orig": True}) or div.find("img", attrs={"src": True})
            if img:
                u = img.get("orig") or img.get("src")
                if u and not u.endswith((".gif", ".svg")):
                    u = u.replace("http://", "https://").replace("html.scribd.com", "html.scribdassets.com").strip()
                    pages_map[pnum] = u

    # Estrategia 2: Extracción de docManager.addPage en scripts
    for s in soup.find_all("script"):
        txt = s.string or s.text or ""
        matches = re.finditer(r'pageNum:\s*(\d+).*?(?:contentUrl:\s*"([^"]+)"|innerPageElem)', txt, re.DOTALL)
        for match in matches:
            pnum = int(match.group(1))
            content_url = match.group(2)
            if content_url and pnum not in pages_map:
                img_url = content_url.replace("/pages/", "/images/").replace(".jsonp", ".jpg")
                pages_map[pnum] = img_url

    # Estrategia 3: Extracción regex de URLs jsonp si faltan páginas
    if not pages_map:
        for s in soup.find_all("script"):
            txt = s.string or s.text or ""
            for jsonp_url in re.findall(r"https://[^\s\"']+\.jsonp", txt):
                pm = re.search(r"/pages/(\d+)-", jsonp_url)
                pnum = int(pm.group(1)) if pm else len(pages_map) + 1
                if pnum not in pages_map:
                    pages_map[pnum] = jsonp_url.replace("/pages/", "/images/").replace(".jsonp", ".jpg")

    # Estrategia 4: Enlaces directos a scribdassets en el DOM
    if not pages_map:
        for idx, m in enumerate(
            re.findall(r"https://html\.scribdassets\.com/[^\"'/\s]+/images/[^\"'\s]+", res.text), start=1
        ):
            if not m.endswith((".gif", ".svg")):
                pages_map[idx] = m

    # Verificar capa de texto vs imágenes completas
    text_layers = soup.find_all("div", class_="text_layer")
    total_text_len = sum(len(t.get_text(strip=True)) for t in text_layers)
    if total_text_len > 100 and len(pages_map) <= 1:
        res_text = build_text_pdf(soup, pages_map, output_path, doc_title, session)
        if meta_page_count == 1:
            res_text["warning"] = "El documento subido a Scribd consta únicamente de 1 página (muestra/teaser)."
        return res_text

    if not pages_map:
        return {"success": False, "error": f"No se detectaron páginas de imagen para el documento Scribd {doc_id}"}

    total_pages = len(pages_map)
    sorted_pnums = sorted(pages_map.keys())

    warning = None
    if meta_page_count and meta_page_count == 1:
        warning = "Aviso: El uploader de Scribd solo subió 1 página (vista previa/portada)."
    elif meta_page_count and total_pages < meta_page_count:
        warning = f"Aviso: Se descargaron {total_pages} páginas de {meta_page_count} totales declaradas."

    with tempfile.TemporaryDirectory(prefix="scribdl_") as tmpdir:
        tmp_path = Path(tmpdir)
        downloaded_pages = {}

        def _download_page_candidate(cand_url: str, pnum: int) -> Optional[Path]:
            try:
                img_res = request_with_retry(session, cand_url, max_retries=2, timeout=25, stream=True)
                if img_res.status_code == 200:
                    content_type = img_res.headers.get("Content-Type", "").lower()
                    ext = ".png" if "png" in content_type or cand_url.endswith(".png") else ".jpg"
                    out_file = tmp_path / f"page_{pnum:05d}{ext}"
                    with open(out_file, "wb") as f:
                        for chunk in img_res.iter_content(chunk_size=32768):
                            if chunk:
                                f.write(chunk)
                    if out_file.stat().st_size > 500:
                        return out_file
            except Exception:
                pass
            return None

        def fetch_page(pnum: int, img_url: str):
            candidates = [img_url, img_url.replace(".jpg", ".png") if img_url.endswith(".jpg") else img_url]
            for cand_url in candidates:
                out_file = _download_page_candidate(cand_url, pnum)
                if out_file:
                    return pnum, out_file
            return pnum, None

        with ThreadPoolExecutor(max_workers=8) as executor:
            future_to_page = {executor.submit(fetch_page, pn, pages_map[pn]): pn for pn in sorted_pnums}
            for future in as_completed(future_to_page):
                pn, result_file = future.result()
                if result_file:
                    downloaded_pages[pn] = result_file

        if not downloaded_pages:
            return {"success": False, "error": "No se pudieron descargar las imágenes de las páginas"}

        output_path.parent.mkdir(parents=True, exist_ok=True)
        image_files = [downloaded_pages[pn] for pn in sorted(downloaded_pages.keys())]

        with open(output_path, "wb") as pdf_out:
            pdf_out.write(img2pdf.convert([str(p) for p in image_files]))

        result = {
            "success": True,
            "title": doc_title,
            "pages": len(image_files),
            "total_detected": total_pages,
            "pdf_path": str(output_path),
            "size_bytes": output_path.stat().st_size,
        }
        if warning:
            result["warning"] = warning
        return result


# =========================================================================
# COMPILADOR WEB-A-PDF NATIVO REPORTLAB (SIN PLAYWRIGHT/CHROMIUM)
# =========================================================================


def compile_webpage_to_pdf(url: str, output_path: Path, session: Optional[requests.Session] = None) -> dict:
    """
    Compila cualquier página web dinámica o visor HTML a un documento PDF limpio y legible.
    Extrae jerarquía de contenido (título, subtítulos, párrafos, listas e imágenes),
    eliminando elementos superfluos (menús, pies de página, anuncios y scripts).
    Funciona de forma autónoma en Termux sin dependencias de Playwright, Chromium ni pdfkit.
    """
    if not REPORTLAB_AVAILABLE:
        return {"success": False, "error": "ReportLab no está instalado para la compilación nativa de PDFs"}

    s = session or create_session(ua_key="desktop")
    try:
        res = request_with_retry(s, url, max_retries=3, timeout=30)
        if res.status_code != 200:
            return {"success": False, "error": f"HTTP {res.status_code} al consultar la página web"}
    except Exception as e:
        return {"success": False, "error": f"Fallo al conectar con la URL: {e!s}"}

    soup = BeautifulSoup(res.text, "html.parser")

    # Limpiar elementos no deseados
    for tag in soup(["script", "style", "nav", "header", "footer", "ins", "aside", "form"]):
        tag.decompose()

    # Extraer título del documento
    title_el = soup.find("title") or soup.find("h1")
    raw_title = title_el.get_text().strip() if title_el else "Documento Web"
    doc_title = sanitize_filename(raw_title)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=letter,
        rightMargin=50,
        leftMargin=50,
        topMargin=40,
        bottomMargin=40,
    )
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "PageTitle",
        parent=styles["Heading1"],
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=12,
    )
    h2_style = ParagraphStyle(
        "PageH2",
        parent=styles["Heading2"],
        fontSize=13,
        leading=17,
        textColor=colors.HexColor("#1E3A8A"),
        spaceBefore=10,
        spaceAfter=6,
    )
    h3_style = ParagraphStyle(
        "PageH3",
        parent=styles["Heading3"],
        fontSize=11,
        leading=15,
        textColor=colors.HexColor("#334155"),
        spaceBefore=8,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "PageBody",
        parent=styles["Normal"],
        fontSize=9.5,
        leading=14,
        textColor=colors.HexColor("#1F2937"),
        spaceAfter=8,
    )
    meta_style = ParagraphStyle(
        "PageMeta",
        parent=styles["Normal"],
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#64748B"),
        spaceAfter=14,
    )

    story = [
        Paragraph(xml.sax.saxutils.escape(raw_title), title_style),
        Paragraph(
            f"<b>Fuente:</b> {xml.sax.saxutils.escape(url)} | <b>Fecha de extracción:</b> {time.strftime('%Y-%m-%d %H:%M')}",
            meta_style,
        ),
        HRFlowable(width="100%", thickness=1, color=colors.HexColor("#CBD5E1"), spaceAfter=14),
    ]

    elements_found = 0
    # Buscar el contenedor principal si existe
    main_container = (
        soup.find("article")
        or soup.find("main")
        or soup.find("div", class_=re.compile(r"content|post|article|body|document", re.I))
        or soup.body
        or soup
    )

    for el in main_container.find_all(["h1", "h2", "h3", "h4", "h5", "p", "li", "pre", "blockquote"]):
        txt = el.get_text().strip()
        if not txt or len(txt) < 3:
            continue

        esc_txt = xml.sax.saxutils.escape(txt)
        if el.name in ["h1", "h2"]:
            story.append(Paragraph(esc_txt, h2_style))
        elif el.name in ["h3", "h4"]:
            story.append(Paragraph(esc_txt, h3_style))
        elif el.name == "li":
            story.append(Paragraph(f"• {esc_txt}", body_style))
        else:
            story.append(Paragraph(esc_txt, body_style))
        elements_found += 1

    if elements_found == 0:
        # Extraer todo el texto en párrafos de reserva
        raw_text = soup.get_text(separator="\n").strip()
        for chunk in [c.strip() for c in raw_text.split("\n\n") if len(c.strip()) > 20]:
            story.append(Paragraph(xml.sax.saxutils.escape(chunk), body_style))
            elements_found += 1

    if elements_found == 0:
        return {"success": False, "error": "No se pudo extraer contenido textual significativo de la página"}

    doc.build(story)
    return {
        "success": True,
        "title": doc_title,
        "mode": "reportlab_native_web_compiler",
        "pdf_path": str(output_path),
        "size_bytes": output_path.stat().st_size,
    }


# =========================================================================
# MOTOR GENÉRICO / ILIDE.INFO / VISORES PDF.JS / PDFCOFFEE
# =========================================================================


def extract_pdf_urls_from_viewer(soup: BeautifulSoup, html_text: str, base_url: str) -> List[str]:
    """Extrae enlaces a documentos PDF embebidos en visores web (PDF.js, iLIDE, etc.)."""
    candidates = []

    # 1. Parámetros en URLs internas (?file=, ?fileurl=, ?pdf=, ?url=)
    for a in soup.find_all("a", href=True):
        href = a["href"]
        parsed = urllib.parse.urlparse(href)
        qs = urllib.parse.parse_qs(parsed.query)
        for key in ["file", "fileurl", "pdf", "url", "doc"]:
            if key in qs:
                cand = qs[key][0]
                if cand.startswith("http") and ".pdf" in cand.lower():
                    candidates.append(cand)
                elif cand.startswith("/"):
                    candidates.append(urllib.parse.urljoin(base_url, cand))

    # 2. Scripts con referencias a PDF.js / endpoints de descarga
    for s in soup.find_all("script"):
        txt = s.string or s.text or ""
        # PDFViewerApplication o variables de archivo
        m_urls = re.findall(r'(?:file|pdf|url|src)\s*:\s*["\'](https?://[^"\']+\.pdf[^"\']*)["\']', txt, re.IGNORECASE)
        for u in m_urls:
            if u not in candidates:
                candidates.append(u)

        m_dlapi = re.findall(r'["\'](https?://(?:dl\w*|api)\.[^"\']+/dlapi/[^"\']+)["\']', txt)
        for u in m_dlapi:
            if u not in candidates:
                candidates.append(u)

    # 3. Iframes embebidos
    for iframe in soup.find_all("iframe", src=True):
        src = iframe["src"]
        if ".pdf" in src.lower():
            candidates.append(urllib.parse.urljoin(base_url, src))
        elif "viewer.html" in src:
            parsed = urllib.parse.urlparse(src)
            qs = urllib.parse.parse_qs(parsed.query)
            if "file" in qs:
                candidates.append(urllib.parse.urljoin(base_url, qs["file"][0]))

    return candidates


def download_generic_document(url: str, output_path: Path) -> dict:
    """
    Descarga documentos binarios directos, visores embebidos (iLIDE, PDF.js, PDFCoffee)
    o compila la página web en un PDF legible si no hay descarga binaria disponible.
    """
    session = create_session(ua_key="desktop")

    # 1. Petición inicial con retries y persistencia de cookies
    try:
        res = request_with_retry(session, url, max_retries=3, timeout=30, stream=True)
    except Exception as e:
        return {"success": False, "error": f"Fallo en conexión: {e!s}"}

    content_type = res.headers.get("Content-Type", "").lower()

    # Si es directamente un archivo PDF binario
    if "application/pdf" in content_type or url.lower().split("?")[0].endswith(".pdf"):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        total_bytes = 0
        with open(output_path, "wb") as f:
            for chunk in res.iter_content(chunk_size=32768):
                if chunk:
                    f.write(chunk)
                    total_bytes += len(chunk)
        return {
            "success": True,
            "title": output_path.stem,
            "pdf_path": str(output_path),
            "size_bytes": total_bytes,
        }

    # Si es una página web / visor
    html_text = res.text
    soup = BeautifulSoup(html_text, "html.parser")
    title_el = soup.find("title") or soup.find("h1")
    raw_title = title_el.get_text().strip() if title_el else "documento_descargado"
    doc_title = sanitize_filename(raw_title)

    # Buscar iframes de Scribd embebidos
    for iframe in soup.find_all("iframe", src=True):
        src = iframe["src"]
        if "scribd.com" in src:
            doc_id = extract_scribd_id(src)
            if doc_id:
                return download_scribd_embed(doc_id, output_path)

    # Buscar enlaces a visor PDF.js o directos
    pdf_candidates = extract_pdf_urls_from_viewer(soup, html_text, url)
    if not pdf_candidates:
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if ".pdf" in href.lower() or "download" in href.lower():
                full_u = urllib.parse.urljoin(url, href)
                if full_u not in pdf_candidates:
                    pdf_candidates.append(full_u)

    def _try_download_candidate_pdf(cand_url: str) -> Optional[Dict[str, Any]]:
        try:
            pdf_res = request_with_retry(
                session, cand_url, max_retries=2, stream=True, timeout=35, headers={"Referer": url}
            )
            cand_type = pdf_res.headers.get("Content-Type", "").lower()
            if pdf_res.status_code == 200 and ("application/pdf" in cand_type or cand_url.lower().endswith(".pdf")):
                output_path.parent.mkdir(parents=True, exist_ok=True)
                total_bytes = 0
                with open(output_path, "wb") as f:
                    for chunk in pdf_res.iter_content(chunk_size=32768):
                        if chunk:
                            f.write(chunk)
                            total_bytes += len(chunk)
                if total_bytes > 1024:
                    return {
                        "success": True,
                        "title": doc_title,
                        "pdf_path": str(output_path),
                        "size_bytes": total_bytes,
                    }
        except Exception:
            pass
        return None

    for cand_url in pdf_candidates[:3]:
        cand_result = _try_download_candidate_pdf(cand_url)
        if cand_result:
            return cand_result

    # Fallback robusto: Compilar el contenido de la página web a PDF con ReportLab
    print(f"📑 Compilando página web en PDF estructurado con ReportLab: '{raw_title}'...")
    return compile_webpage_to_pdf(url, output_path, session)


# =========================================================================
# DIAGNÓSTICO DE URLS Y RECURSOS
# =========================================================================


def diagnose_url(url: str) -> dict:
    """
    Audita exhaustivamente una URL web:
    - Código de respuesta HTTP y redirecciones.
    - Presencia de retos Cloudflare, Kasada o WAF.
    - Cookies de sesión recibidas (ci_session, cf_clearance, etc.).
    - Detección de visores (Scribd, iLIDE, PDF.js, PDF binario o HTML).
    - Estado de descarga y advertencias sobre documentos truncados.
    """
    diag = {
        "url": url,
        "scribd_id": extract_scribd_id(url),
        "status_code": None,
        "content_type": None,
        "is_pdf_direct": False,
        "is_scribd": bool(extract_scribd_id(url)),
        "is_doc_viewer": False,
        "has_cloudflare": False,
        "cookies_received": [],
        "findings": [],
        "recommended_engine": None,
    }

    session = create_session(ua_key="desktop")
    try:
        res = session.get(url, timeout=20, allow_redirects=True)
        diag["status_code"] = res.status_code
        diag["final_url"] = res.url
        diag["content_type"] = res.headers.get("Content-Type", "")

        server_header = res.headers.get("Server", "").lower()
        if "cloudflare" in server_header or "cf-ray" in res.headers:
            diag["has_cloudflare"] = True
            diag["findings"].append("Protegido por Cloudflare (CDN/WAF activo).")

        for c in session.cookies:
            diag["cookies_received"].append(f"{c.name}={c.value[:10]}...")

        if "application/pdf" in diag["content_type"].lower() or url.lower().endswith(".pdf"):
            diag["is_pdf_direct"] = True
            diag["recommended_engine"] = "stream_download"
            diag["findings"].append("Documento PDF binario disponible directamente.")
            return diag

        if diag["is_scribd"]:
            doc_id = diag["scribd_id"]
            embed_url = f"https://www.scribd.com/embeds/{doc_id}/content?start_page=1&view_mode=scroll"
            emb_res = session.get(embed_url, headers=SCRIBD_HEADERS, timeout=20)
            diag["scribd_embed_status"] = emb_res.status_code

            if emb_res.status_code == 200:
                meta_m = re.search(r'"document"\s*:\s*(\{.*?\})', emb_res.text)
                if meta_m:
                    try:
                        meta = json.loads(meta_m.group(1))
                        pcount = meta.get("page_count", 0)
                        diag["scribd_declared_pages"] = pcount
                        if pcount == 1:
                            diag["findings"].append(
                                "Alerta: El documento en Scribd es un preview o resumen de 1 página."
                            )
                    except Exception:
                        pass
                diag["recommended_engine"] = "scribd_embed_extractor"
                diag["findings"].append("Scribd embed accesible y listo para extracción de páginas CDN.")
            else:
                diag["findings"].append(f"Embed de Scribd bloqueado con HTTP {emb_res.status_code}.")

            return diag

        # Inspeccionar HTML para iLIDE / visores
        soup = BeautifulSoup(res.text, "html.parser")
        if "ilide.info" in url or "viewer" in url.lower() or soup.find("iframe"):
            diag["is_doc_viewer"] = True
            diag["recommended_engine"] = "pdfjs_viewer_extractor"
            diag["findings"].append("Visor web / PDF.js detectado.")
        else:
            diag["recommended_engine"] = "native_web_reportlab"
            diag["findings"].append("Página HTML estándar: apta para compilación nativa en ReportLab.")

    except Exception as e:
        diag["error"] = str(e)
        diag["findings"].append(f"Error de red: {e!s}")

    return diag


# =========================================================================
# PUNTO DE ENTRADA PRINCIPAL
# =========================================================================


def download_document(url: str, output_file: str = None) -> dict:
    """Punto de entrada principal para descargar y compilar documentos en PDF."""
    scribd_id = extract_scribd_id(url)
    if scribd_id:
        target_path = Path(output_file) if output_file else (DEFAULT_DOWNLOAD_DIR / f"scribd_{scribd_id}.pdf")
        return download_scribd_embed(scribd_id, target_path)

    parsed = urllib.parse.urlparse(url)
    filename = Path(parsed.path).name or f"doc_{int(time.time())}.pdf"
    if not filename.lower().endswith(".pdf"):
        filename += ".pdf"
    target_path = Path(output_file) if output_file else (DEFAULT_DOWNLOAD_DIR / sanitize_filename(filename))
    return download_generic_document(url, target_path)


def main():
    parser = argparse.ArgumentParser(
        description="📄 Scribd, iLIDE & Web Document Downloader CLI (scribdl)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("url", help="URL del documento en Scribd, iLIDE o enlace web")
    parser.add_argument("-o", "--output", help="Ruta de destino para el PDF compilado")
    parser.add_argument(
        "-d", "--diagnose", action="store_true", help="Audita y diagnostica la URL sin descargar el archivo completo"
    )
    parser.add_argument("--json", action="store_true", help="Salida estructurada en formato JSON")

    args = parser.parse_args()

    if args.diagnose:
        diag = diagnose_url(args.url)
        if args.json:
            print(json.dumps(diag, indent=2, ensure_ascii=False))
        else:
            print("\n🔍 [DIAGNÓSTICO DE URL]")
            print(f"• URL: {diag.get('url')}")
            print(f"• Código HTTP: {diag.get('status_code')}")
            print(f"• Content-Type: {diag.get('content_type')}")
            print(f"• Motor Recomendado: {diag.get('recommended_engine')}")
            if diag.get("findings"):
                print("• Hallazgos:")
                for f in diag.get("findings"):
                    print(f"  - {f}")
        return

    res = download_document(args.url, args.output)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if res.get("success"):
            print("\n✅ ¡Documento compilado y guardado exitosamente!")
            print(f"📄 Título: {res.get('title')}")
            print(f"📁 Ruta: {res.get('pdf_path')}")
            if "pages" in res:
                print(f"📑 Páginas: {res.get('pages')}")
            print(f"📦 Tamaño: {round(res.get('size_bytes', 0) / 1024 / 1024, 2)} MB")
            if res.get("warning"):
                print(f"⚠️ Advertencia: {res.get('warning')}")
        else:
            print(f"\n❌ Error: {res.get('error')}", file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
