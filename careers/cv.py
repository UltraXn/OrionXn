"""CV del Creador como datos (DATA_DIR/cv/cv_master.json) y su render a Markdown, HTML, PDF y Word.

El maestro guarda solo hechos confirmados por el Creador. Lo que falta confirmar lleva la
pregunta en un campo de PENDING_KEYS. En modo borrador se muestra marcado. En modo final:
"confirm" omite el elemento, "ask" (mejora opcional) se ignora, y una fecha o cargo sin
confirmar ("start_confirm", "end_confirm", "role_confirm") impide el render.

La adaptación a una oferta (tailor) no inventa nada: elige y ordena bullets y habilidades
del maestro según las palabras de la oferta.

Formato pensado para ATS: una columna, secciones con nombre estándar, texto plano, sin
tablas, íconos ni barras de nivel.
"""

from __future__ import annotations

import copy
import html
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

LANGS = ("en", "es")

SECTIONS = {
    "en": {
        "summary": "Professional Summary",
        "skills": "Technical Skills",
        "experience": "Software Engineering Experience",
        "education": "Education",
        "languages": "Languages",
    },
    "es": {
        "summary": "Perfil profesional",
        "skills": "Habilidades técnicas",
        "experience": "Experiencia en desarrollo de software",
        "education": "Educación",
        "languages": "Idiomas",
    },
}
_MONTHS = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "es": ["ene.", "feb.", "mar.", "abr.", "may.", "jun.", "jul.", "ago.", "sept.", "oct.", "nov.", "dic."],
}
_PRESENT = {"en": "Present", "es": "actualidad"}
PENDING_KEYS = ("confirm", "role_confirm", "start_confirm", "end_confirm", "ask")
_BLOCKING_KEYS = ("role_confirm", "start_confirm", "end_confirm")


class CVError(ValueError):
    pass


def default_master_path() -> Path:
    import config

    return Path(config.DATA_DIR) / "cv" / "cv_master.json"


def load_master(path: Optional[Path] = None) -> Dict[str, Any]:
    p = Path(path) if path else default_master_path()
    if not p.exists():
        raise CVError(f"No hay CV maestro en {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def pending_items(cv: Dict[str, Any]) -> List[str]:
    """Preguntas abiertas (campos de PENDING_KEYS) en el orden en que aparecen."""
    out: List[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            out.extend(str(node[k]) for k in PENDING_KEYS if node.get(k))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(cv)
    return out


def _t(value: Any, lang: str) -> str:
    if isinstance(value, dict):
        return str(value.get(lang) or value.get("en") or "")
    return str(value or "")


def _date(ym: Optional[str], lang: str) -> str:
    if not ym:
        return _PRESENT[lang]
    m = re.fullmatch(r"(\d{4})(?:-(\d{2}))?", str(ym))
    if not m:
        return str(ym)
    year, month = m.group(1), m.group(2)
    return f"{_MONTHS[lang][int(month) - 1]} {year}" if month else year


def _keep(item: Dict[str, Any], draft: bool) -> bool:
    return draft or not item.get("confirm")


def _mark(text: str, item: Dict[str, Any], draft: bool, fmt: str, keys: Iterable[str] = ("confirm", "ask")) -> str:
    notes = [str(item[k]) for k in keys if item.get(k)]
    if not (draft and notes):
        return text
    note = f"⟦confirmar: {'; '.join(notes)}⟧"
    if fmt == "html":
        return f"{text} <mark>{html.escape(note)}</mark>"
    return f"{text} {note}"


def _check_final(cv: Dict[str, Any]) -> None:
    for exp in cv.get("experience", []) + cv.get("education", []):
        for field in _BLOCKING_KEYS:
            if exp.get(field):
                raise CVError(f"Falta confirmar una fecha de {exp.get('org')}: {exp[field]}")


# ---------------------------------------------------------------------------
# Adaptación a una oferta
# ---------------------------------------------------------------------------
def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9+#.]+", (text or "").lower()) if len(w) > 1}


def tailor(cv: Dict[str, Any], job_text: str, job_tags: Iterable[str] = (), max_bullets: int = 4) -> Dict[str, Any]:
    """Copia del maestro ordenada para la oferta: bullets y habilidades que la oferta nombra primero.

    No agrega ni reescribe nada: solo elige (hasta max_bullets por experiencia, o el
    "max_bullets" propio de cada experiencia) y ordena.
    """
    words = _words(job_text) | {t.lower() for t in job_tags}
    out = copy.deepcopy(cv)

    def hits(tags: Iterable[str]) -> int:
        return sum(1 for t in tags if t.lower() in words or _words(t) & words)

    for exp in out.get("experience", []):
        bullets = exp.get("bullets", [])
        ranked = sorted(enumerate(bullets), key=lambda ib: (-hits(ib[1].get("tags", [])), ib[0]))
        limit = int(exp.get("max_bullets") or max_bullets)
        exp["bullets"] = [b for _, b in sorted(ranked[:limit], key=lambda ib: ib[0])]
    for group in out.get("skills", []):
        items = group.get("items", [])
        group["items"] = sorted(
            items, key=lambda s: (0 if (s.lower() in words or _words(s) & words) else 1, items.index(s))
        )
    out.get("skills", []).sort(key=lambda g: -hits(g.get("items", [])))
    return out


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------
def _contact_parts(cv: Dict[str, Any], lang: str) -> List[str]:
    c = cv.get("contact", {})
    parts = [_t(c.get("location"), lang), c.get("phone", ""), c.get("email", "")]
    parts += [link.get("url", "") for link in c.get("links", [])]
    return [p for p in parts if p]


def render_markdown(cv: Dict[str, Any], lang: str = "en", draft: bool = False) -> str:
    if lang not in LANGS:
        raise CVError(f"Idioma no soportado: {lang}")
    if not draft:
        _check_final(cv)
    s = SECTIONS[lang]
    lines = [f"# {cv['contact']['name']}", "", " | ".join(_contact_parts(cv, lang)), ""]
    if cv.get("headline"):
        lines += [f"**{_t(cv['headline'], lang)}**", ""]
    lines += [f"## {s['summary']}", "", _mark(_t(cv.get("summary"), lang), cv.get("summary", {}), draft, "md"), ""]

    lines += [f"## {s['skills']}", ""]
    for g in cv.get("skills", []):
        items = list(g.get("items", []))
        if draft and g.get("pending"):
            items.append(f"⟦confirmar: {', '.join(g['pending'])}⟧")
        if items:
            lines.append(f"- **{_t(g.get('name'), lang)}:** {', '.join(items)}")
    lines.append("")

    lines += [f"## {s['experience']}", ""]
    for exp in cv.get("experience", []):
        if not _keep(exp, draft):
            continue
        dates = f"{_date(exp.get('start'), lang)} – {_date(exp.get('end'), lang)}"
        if draft and (exp.get("start_confirm") or exp.get("end_confirm")):
            dates += f" ⟦confirmar: {exp.get('start_confirm') or exp.get('end_confirm')}⟧"
        lines.append(f"### {_mark(_t(exp.get('role'), lang), exp, draft, 'md', ('role_confirm',))} — {exp['org']}")
        meta = [x for x in (_t(exp.get("kind"), lang), _t(exp.get("location"), lang), dates) if x]
        lines += [_mark(" | ".join(meta), exp, draft, "md", ("ask",)), ""]
        for b in exp.get("bullets", []):
            if _keep(b, draft):
                lines.append(f"- {_mark(_t(b, lang), b, draft, 'md')}")
        lines.append("")

    lines += [f"## {s['education']}", ""]
    for ed in cv.get("education", []):
        dates = f"{_date(ed.get('start'), lang)} – {_date(ed.get('end'), lang)}"
        if draft and (ed.get("start_confirm") or ed.get("end_confirm")):
            dates += f" ⟦confirmar: {ed.get('start_confirm') or ed.get('end_confirm')}⟧"
        lines += [f"### {_t(ed.get('degree'), lang)} — {ed['org']}", f"{_t(ed.get('location'), lang)} | {dates}", ""]
        for b in ed.get("bullets", []):
            if _keep(b, draft):
                lines.append(f"- {_mark(_t(b, lang), b, draft, 'md')}")
        lines.append("")

    # Idiomas en una sola línea: ahorra el espacio que empuja el CV a una segunda página
    spoken = [
        _mark(_t(la.get("name"), lang) + ": " + _t(la.get("level"), lang), la, draft, "md")
        for la in cv.get("languages", [])
        if _keep(la, draft)
    ]
    if spoken:
        lines += [f"## {s['languages']}", "", " | ".join(spoken)]
    return "\n".join(lines).rstrip() + "\n"


_CSS = """
@page { size: A4; margin: 10mm 13mm; }
body { font-family: Arial, "Liberation Sans", Helvetica, sans-serif; font-size: 9.3pt; line-height: 1.28;
       color: #111; margin: 0; }
h1 { font-size: 18pt; margin: 0 0 2pt; }
.contact { font-size: 8.7pt; margin: 0 0 4pt; }
.headline { font-weight: bold; font-size: 10.5pt; margin: 0 0 6pt; }
h2 { font-size: 10.3pt; text-transform: uppercase; letter-spacing: .4pt; border-bottom: 1px solid #444;
     margin: 7pt 0 3pt; padding-bottom: 1pt; }
h3 { font-size: 9.8pt; margin: 5pt 0 0; }
.meta { font-size: 9pt; margin: 0 0 2pt; color: #333; }
p { margin: 0 0 3pt; }
ul { margin: 2pt 0 2pt 0; padding-left: 13pt; }
li { margin: 0 0 1.5pt; }
.skill { margin: 0 0 1.5pt; }
mark { background: #ffe58a; }
"""


def render_html(cv: Dict[str, Any], lang: str = "en", draft: bool = False) -> str:
    if not draft:
        _check_final(cv)
    s = SECTIONS[lang]
    e = html.escape
    out = [
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">',
        f"<title>{e(cv['contact']['name'])} CV</title><style>{_CSS}</style></head><body>",
        f"<h1>{e(cv['contact']['name'])}</h1>",
        f'<p class="contact">{" | ".join(e(p) for p in _contact_parts(cv, lang))}</p>',
    ]
    if cv.get("headline"):
        out.append(f'<p class="headline">{e(_t(cv["headline"], lang))}</p>')
    out += [
        f"<h2>{s['summary']}</h2>",
        f"<p>{_mark(e(_t(cv.get('summary'), lang)), cv.get('summary', {}), draft, 'html')}</p>",
    ]

    out.append(f"<h2>{s['skills']}</h2>")
    for g in cv.get("skills", []):
        items = e(", ".join(g.get("items", [])))
        if draft and g.get("pending"):
            items += f" <mark>{e('⟦confirmar: ' + ', '.join(g['pending']) + '⟧')}</mark>"
        if items:
            out.append(f'<p class="skill"><b>{e(_t(g.get("name"), lang))}:</b> {items}</p>')

    out.append(f"<h2>{s['experience']}</h2>")
    for exp in cv.get("experience", []):
        if not _keep(exp, draft):
            continue
        dates = f"{_date(exp.get('start'), lang)} – {_date(exp.get('end'), lang)}"
        pend = exp.get("start_confirm") or exp.get("end_confirm")
        if draft and pend:
            dates += f" <mark>{e('⟦confirmar: ' + pend + '⟧')}</mark>"
        meta = " | ".join(x for x in (e(_t(exp.get("kind"), lang)), e(_t(exp.get("location"), lang)), dates) if x)
        out.append(
            f"<h3>{_mark(e(_t(exp.get('role'), lang)), exp, draft, 'html', ('role_confirm',))} — {e(exp['org'])}</h3>"
        )
        out.append(f'<p class="meta">{_mark(meta, exp, draft, "html", ("ask",))}</p><ul>')
        out += [
            f"<li>{_mark(e(_t(b, lang)), b, draft, 'html')}</li>" for b in exp.get("bullets", []) if _keep(b, draft)
        ]
        out.append("</ul>")

    out.append(f"<h2>{s['education']}</h2>")
    for ed in cv.get("education", []):
        dates = f"{_date(ed.get('start'), lang)} – {_date(ed.get('end'), lang)}"
        pend = ed.get("start_confirm") or ed.get("end_confirm")
        if draft and pend:
            dates += f" <mark>{e('⟦confirmar: ' + pend + '⟧')}</mark>"
        out.append(f"<h3>{e(_t(ed.get('degree'), lang))} — {e(ed['org'])}</h3>")
        out.append(f'<p class="meta">{e(_t(ed.get("location"), lang))} | {dates}</p>')
        bullets = [b for b in ed.get("bullets", []) if _keep(b, draft)]
        if bullets:
            out.append(
                "<ul>" + "".join(f"<li>{_mark(e(_t(b, lang)), b, draft, 'html')}</li>" for b in bullets) + "</ul>"
            )

    spoken = [
        _mark(e(_t(la.get("name"), lang) + ": " + _t(la.get("level"), lang)), la, draft, "html")
        for la in cv.get("languages", [])
        if _keep(la, draft)
    ]
    if spoken:
        out.append(f"<h2>{s['languages']}</h2><p>{' | '.join(spoken)}</p>")
    out.append("</body></html>")
    return "\n".join(out)


async def render_pdf(html_text: str, path: Path, executable_path: Optional[str] = None) -> int:
    """Imprime el HTML a un PDF con texto real (Chromium). Devuelve el número de páginas."""
    from playwright.async_api import async_playwright

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not executable_path:
        try:
            import config

            chromium = getattr(config, "CHROMIUM_PATH", "")
            executable_path = chromium if chromium and Path(chromium).exists() else None
        except ImportError:
            executable_path = None
    async with async_playwright() as p:
        # Mismos flags que tools._get_playwright_browser: el bot corre como root en Docker
        browser = await p.chromium.launch(
            executable_path=executable_path, args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"]
        )
        try:
            page = await browser.new_page()
            await page.set_content(html_text, wait_until="load")
            await page.pdf(path=str(path), format="A4", print_background=True, prefer_css_page_size=True)
        finally:
            await browser.close()
    return len(re.findall(rb"/Type\s*/Page[^s]", path.read_bytes()))


def file_stem(cv: Dict[str, Any], lang: str) -> str:
    name = re.sub(r"[^A-Za-z]+", "_", cv["contact"].get("file_name") or cv["contact"]["name"]).strip("_")
    return f"{name}_CV_{lang.upper()}"
