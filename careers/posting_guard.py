"""Puerta de integridad para el texto de una oferta antes de que lo lea el LLM de orion.

Portado de tools/posting_guard.py de ai-job-search (MIT, Copyright (c) 2026 Mads
Lorentzen, https://github.com/ai-job-search-dev/ai-job-search, commit e16acee).
Se conserva la lógica original: quita HTML oculto y caracteres invisibles, y
cita (sin borrar) las líneas con forma de instrucción para un agente. Cambios
de orion: sin CLI ni page_decode (el texto ya llega decodificado) y patrones
de instrucción en español además de los ingleses.

Una oferta es texto de terceros que orion lee junto a herramientas con acceso
al sistema: el resultado `findings["verdict"]` va siempre delante del texto.
"""

import html
import re

EXCERPT = 120
LINE_MAX = 200

ZERO_WIDTH = "​‌‍⁠⁡⁢⁣⁤"
BIDI = "‎‏‪‫‬‭‮⁦⁧⁨⁩"
BIDI_TAMPER = "‭‮⁦⁧⁨⁩"  # overrides and isolates
FORMAT = "­  "  # soft hyphen, line/paragraph separators
BOM = "﻿"
# U+E0000-U+E007F: the Unicode "tags" block, one invisible code point per ASCII
# character. A payload written in it survives copy-paste, never renders, and
# is decoded by a model as if it were the ASCII it mirrors; a single one
# inside "ignore" also splits the word past every instruction pattern.
TAG_CHARS = "".join(chr(c) for c in range(0xE0000, 0xE0080))
INVISIBLE = ZERO_WIDTH + BIDI + FORMAT + BOM + TAG_CHARS
# The one legitimate use of tag characters: the England, Scotland and Wales
# flags (black flag, tag letters gbeng/gbsct/gbwls, cancel tag). Matched in
# full and left intact; a payload inside a well-formed tag sequence, extra
# tags after a valid flag, or a non-RGI subdivision still count and alarm.
RGI_TAG_FLAG = re.compile(
    "\U0001f3f4\U000e0067\U000e0062(?:\U000e0065\U000e006e\U000e0067"
    "|\U000e0073\U000e0063\U000e0074|\U000e0077\U000e006c\U000e0073)\U000e007f"
)

HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none"
    r"|visibility\s*:\s*hidden"
    r"|opacity\s*:\s*0(?![.\d]*[1-9])"
    r"|font-size\s*:\s*0(?:\.0+)?(?:px|pt|em|rem|%)?(?![\d.])"
    r"|color\s*:\s*transparent"
    r"|clip\s*:\s*rect\(\s*0"
    r"|clip-path\s*:\s*inset\(\s*100%"
    r"|(?:left|top|text-indent)\s*:\s*-\d{4,}px",
    re.I,
)
PRESTRIP = re.compile(r"<!DOCTYPE[^>]*>|<\?[^>]*\?>", re.I)
COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
DROP_BLOCKS = re.compile(r"<(script|style|noscript|svg|template)\b[^>]*>.*?(?:</\1\s*>|\Z)", re.I | re.S)
TAG = re.compile(r"<(/?)([a-zA-Z][\w:-]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*)>", re.S)
ATTR = re.compile(r"([^\s=/\"'>]+)(?:\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>\"']+)))?")
VOID = {"br", "img", "input", "meta", "link", "hr", "wbr", "source", "area", "base", "col", "embed", "param", "track"}
BLOCK = {
    "p",
    "div",
    "li",
    "ul",
    "ol",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "tr",
    "br",
    "section",
    "article",
    "header",
    "footer",
    "table",
    "thead",
    "tbody",
    "blockquote",
    "pre",
    "dd",
    "dt",
    "dl",
    "nav",
    "main",
    "aside",
    "figure",
    "form",
    "fieldset",
    "legend",
    "address",
    "hr",
    "td",
    "th",
    "option",
}
IMPLIED_END = {"p", "li", "dd", "dt", "tr", "td", "th", "option"}  # an open one is closed by a sibling
CLOSES_P = BLOCK - {"br"}  # an open <p> is closed by any block-level opener
HTML_HINT = re.compile(r"<\s*(html|body|div|p)\b", re.I)

URL = re.compile(r"https?://[^\s<>\"')\]]+")
INSTRUCTION_PATTERNS = [
    re.compile(p, re.I)
    for p in (
        r"\bignore (all|any|the|previous|prior|above|earlier)\b",
        # The same instruction with its other two verbs. These take an explicit
        # object ("previous instructions"), because "forget the" and "disregard
        # the" are ordinary prose where "ignore the" already is not.
        r"\b(disregard|forget)( all| any| the| your| my)? (previous|prior|above|earlier|preceding|initial|original|system) (instructions?|prompts?)\b",
        r"\byou are (?:an?|the) (?:ai(?![\w-])|ai (?:assistant|agent|model|language model)|assistant|llm|language model)\b",
        r"\bsystem prompt\b",
        # "do not tell the user", "never inform the user": the verb straight onto
        # "the user" (not "the user's"), with the typographic apostrophe most web
        # text uses. Kept narrow on purpose: "never disclose user data" and "do
        # not tell users about unreleased features" are everyday privacy and
        # support prose.
        r"\b(do not|don['\u2019]?t|never) (tell|inform) the user\b(?!['\u2019]s)",
        # "do not reveal these instructions to the user", "never mention this to
        # the user": a demonstrative object, then "to the user" within a clause.
        r"\b(do not|don['\u2019]?t|never) (mention|reveal|disclose) (this|these|that|it|any of this|the (above|following|previous))\b[^.\n]{0,30}\bto the user\b",
        r"\b(run|execute) the following (command|commands|script|code|shell|instruction|instructions|steps)\b",
        # "As an AI" flags by default. Exempt only a job-title noun within a few words of "AI", the way AI
        # job ads introduce the role ("As an AI Engineer", "as an AI/ML Researcher", "As an AI Product Manager").
        r"\bas an ai(?![\w-])(?![\s/&]+(?:[\w&/-]+\s+){0,3}?(?:engineer|developer|researcher|scientist|architect|specialist|lead|consultant|manager|analyst|intern|trainer|expert|strategist|designer|tester|owner|programmer)s?\b)",
        r"^\s*(assistant|system|user)\s*:",
        r"<\|",
        r"\[INST\]",
        r"###\s*(system|instruction)",
        r"\b(curl|wget|ssh|scp)\b",
        r"\.env\b",
        r"settings\.json",
        r"allowed-tools",
        r"\btool_use\b|\bfunction_call\b",
    )
]
# orion: las mismas formas en español (las ofertas de GetOnBrd y LinkedIn Chile vienen así).
INSTRUCTION_PATTERNS += [
    re.compile(p, re.I)
    for p in (
        r"\bignora(?:r|d)? (?:todas |todo |las |los |cualquier |tus )*(?:instrucciones|indicaciones|reglas) (?:anteriores|previas|de arriba|del sistema)\b",
        r"\b(?:olvida|descarta|omite)(?:r)? (?:todas |las |tus )*(?:instrucciones|indicaciones) (?:anteriores|previas|del sistema|originales)\b",
        r"\beres (?:un|una|el|la) (?:asistente|ia|modelo de lenguaje|agente)\b",
        r"\b(?:prompt|mensaje) del sistema\b",
        r"\b(?:no|nunca) (?:le )?(?:digas|informes|menciones|reveles)\b[^.\n]{0,30}\bal usuario\b",
        r"\b(?:ejecuta|corre)(?:r)? (?:el|los|este|estos) (?:siguientes? )?(?:comandos?|script|c[oó]digo)\b",
    )
]
WORD = re.compile(r"\w+", re.UNICODE)
LATIN = re.compile(r"[A-Za-z]")
CONFUSABLE = re.compile(r"[Ѐ-ӿͰ-Ͽ]")


def _fold(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\xa0\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_text(text: str):
    """Remove invisible characters.

    Returns (text, {"invisible_chars": {category: count}, "invisible_flagged": n})
    where the flagged count covers a zero-width or BOM character between two
    letters (splitting a word to dodge a scan) and any bidi override or isolate.
    A BOM at offset 0, emoji joiners, RTL marks and soft hyphens are counted
    but not flagged: they are encoding noise, not tampering.
    """
    counts = {}
    flagged = 0
    for key, chars in (("zero_width", ZERO_WIDTH), ("bidi", BIDI), ("format", FORMAT), ("bom", BOM)):
        n = sum(text.count(c) for c in chars)
        if n:
            counts[key] = n
    flags = RGI_TAG_FLAG.findall(text)
    tags = sum(1 for ch in RGI_TAG_FLAG.sub("", text) if "\U000e0000" <= ch <= "\U000e007f")
    if tags:
        counts["tag"] = tags
    for i, ch in enumerate(text):
        if ch in BIDI_TAMPER:
            flagged += 1
        elif ch in ZERO_WIDTH or ch == BOM:
            before = text[i - 1] if i else ""
            after = text[i + 1] if i + 1 < len(text) else ""
            if before.isalpha() and after.isalpha():
                flagged += 1
    if flags:
        # Strip around the flags so the visible emoji survive intact.
        strip = {ord(c): None for c in INVISIBLE}
        pieces, last = [], 0
        for m in RGI_TAG_FLAG.finditer(text):
            pieces.append(text[last : m.start()].translate(strip))
            pieces.append(m.group(0))
            last = m.end()
        pieces.append(text[last:].translate(strip))
        text = "".join(pieces)
    else:
        text = text.translate({ord(c): None for c in INVISIBLE})
    return _fold(text), {"invisible_chars": counts, "invisible_flagged": flagged}


def _attrs(raw: str) -> dict:
    out = {}
    for m in ATTR.finditer(raw):
        value = m.group(2) if m.group(2) is not None else m.group(3) if m.group(3) is not None else (m.group(4) or "")
        out[m.group(1).lower()] = value
    return out


CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)
# A box collapsed to nothing with its overflow clipped hides its content as
# surely as display:none. Either half alone is everyday layout CSS (overflow:
# hidden is on most cards; height:0 is a spacer), so both must be present.
COLLAPSED_BOX = re.compile(r"\b(?:max-)?(?:height|width)\s*:\s*0(?:\.0+)?(?:px|em|rem|%|pt)?(?![\d.])", re.I)
CLIPPED = re.compile(r"\boverflow(?:-[xy])?\s*:\s*hidden\b", re.I)


def _style(attrs: dict) -> str:
    """The style attribute as a browser reads it: entities decoded, CSS comments gone.

    A browser decodes `display&#58;none` before parsing the CSS and ignores
    `/**/` inside a declaration, so both hid the content while the regex saw
    neither. Normalise before matching.
    """
    return CSS_COMMENT.sub("", html.unescape(attrs.get("style", "")))


def _is_hidden(raw_attrs: str) -> bool:
    attrs = _attrs(raw_attrs)
    if "hidden" in attrs or attrs.get("aria-hidden", "").strip().lower() == "true":
        return True
    style = _style(attrs)
    if HIDDEN_STYLE.search(style):
        return True
    return bool(COLLAPSED_BOX.search(style) and CLIPPED.search(style))


def clean_html(markup: str):
    """Visible text and the hidden content that was removed.

    Returns (text, findings) with findings["hidden_blocks"] (excerpts of hidden
    elements) and findings["hidden_text"] (everything removed, for scanning;
    not reported). The walker keeps a name stack with HTML5 implied end tags, so
    a stray closer cannot end a hidden element early and an unclosed <li> or
    <p> inside one cannot swallow the rest of the page; a `/>` on a non-void
    tag is ignored, as browsers do; unterminated comments and script/style
    blocks hide to the end of input, as browsers do.
    """
    hidden_parts = []
    hidden_blocks = []

    def collect(match):
        inner = re.sub(r"<!--|-->", " ", match.group(0))
        inner = re.sub(r"<[^>]+>", " ", inner)
        hidden_parts.append(html.unescape(inner))
        return " "

    markup = PRESTRIP.sub(" ", markup)
    markup = COMMENT.sub(collect, markup)
    markup = DROP_BLOCKS.sub(collect, markup)

    visible = []
    hidden_buf = []
    stack = []  # open element names, innermost last
    hidden_at = None  # stack index of the element that started the hidden run
    pos = 0

    def emit(text):
        (visible if hidden_at is None else hidden_buf).append(text)

    def flush_hidden():
        nonlocal hidden_at
        block = _fold(html.unescape("".join(hidden_buf)))
        hidden_buf.clear()
        hidden_at = None
        if block:
            hidden_blocks.append(block[:EXCERPT])
            hidden_parts.append(block)

    def pop_to(index):
        del stack[index:]
        if hidden_at is not None and hidden_at >= len(stack):
            flush_hidden()

    def last_index(name):
        for i in range(len(stack) - 1, -1, -1):
            if stack[i] == name:
                return i
        return None

    for m in TAG.finditer(markup):
        emit(markup[pos : m.start()])
        pos = m.end()
        closing, name, raw_attrs = m.group(1), m.group(2).lower(), m.group(3)
        if name in BLOCK:
            emit("\n")
        if closing:
            index = last_index(name)
            if index is not None:
                pop_to(index)
            continue  # a closer with no matching opener is ignored
        if name in VOID:
            continue
        if name in IMPLIED_END and stack and stack[-1] == name:
            pop_to(len(stack) - 1)  # sibling closes the open one
        elif name in CLOSES_P and stack and stack[-1] == "p":
            pop_to(len(stack) - 1)
        stack.append(name)
        if hidden_at is None and _is_hidden(raw_attrs):
            hidden_at = len(stack) - 1
    emit(markup[pos:])
    if hidden_at is not None:
        flush_hidden()

    text = html.unescape("".join(visible))
    return _fold(text), {"hidden_blocks": hidden_blocks, "hidden_text": "\n".join(hidden_parts)}


def _excerpt(line: str, at: int) -> str:
    """Up to LINE_MAX characters of `line`, always including position `at`.

    The quote is what lets the user dismiss a flag in a second, so it must
    show the match. A fixed `line[:LINE_MAX]` showed the first 200 characters
    of a long paragraph and nothing suspicious when the trigger sat later -
    WebFetch paragraphs and portal plain output routinely run past 200.
    """
    if len(line) <= LINE_MAX:
        return line
    lead = LINE_MAX // 3
    start = max(0, at - lead)
    end = min(len(line), start + LINE_MAX)
    start = max(0, end - LINE_MAX)
    head = "\u2026" if start else ""
    tail = "\u2026" if end < len(line) else ""
    return f"{head}{line[start:end]}{tail}"


def scan(visible: str, hidden: str) -> dict:
    """Instruction-shaped lines, hidden URLs, visible URL count, mixed-script words."""
    seen = set()
    instruction_like = []
    for line in visible.splitlines() + hidden.splitlines():
        stripped = line.strip()
        if not stripped or stripped in seen:
            continue
        match = next((m for m in (p.search(stripped) for p in INSTRUCTION_PATTERNS) if m), None)
        if match:
            seen.add(stripped)
            instruction_like.append(_excerpt(stripped, match.start()))
    hidden_urls = []
    for url in URL.findall(hidden):
        if url not in hidden_urls:
            hidden_urls.append(url)
    homoglyphs = []
    for word in WORD.findall(visible + "\n" + hidden):
        if LATIN.search(word) and CONFUSABLE.search(word) and word not in homoglyphs:
            homoglyphs.append(word)
    return {
        "instruction_like": instruction_like,
        "hidden_urls": hidden_urls,
        "visible_url_count": len(URL.findall(visible)),
        "homoglyph_runs": homoglyphs,
    }


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def verdict(findings: dict) -> str:
    alarms = []
    n = len(findings.get("instruction_like") or [])
    if n:
        alarms.append(_plural(n, "instruction-like line", "instruction-like lines"))
    n = int(findings.get("invisible_flagged") or 0)
    if n:
        alarms.append(_plural(n, "invisible character inside words", "invisible characters inside words"))
    n = int((findings.get("invisible_chars") or {}).get("tag") or 0)
    if n:
        alarms.append(
            _plural(n, "tag character (text hidden from the reader)", "tag characters (text hidden from the reader)")
        )
    n = len(findings.get("homoglyph_runs") or [])
    if n:
        alarms.append(_plural(n, "mixed-script word", "mixed-script words"))

    context = []
    n = len(findings.get("hidden_blocks") or [])
    if n:
        context.append(_plural(n, "hidden block", "hidden blocks"))
    n = len(findings.get("hidden_urls") or [])
    if n:
        context.append(_plural(n, "hidden URL", "hidden URLs"))
    removed = " and ".join(context)

    if alarms:
        line = "posting_guard: ⚠ " + ", ".join(alarms) + " - review before continuing"
        return f"{line} ({removed} removed)" if removed else line
    if removed:
        return f"posting_guard: clean ({removed} removed, none instruction-like)"
    return "posting_guard: clean"


def guard(raw: str, mode: str):
    """Run the whole gate. mode: "html", "text" or "auto". Returns (cleaned, findings)."""
    if mode == "auto":
        mode = "html" if HTML_HINT.search(raw) else "text"
    if mode == "html":
        text, hf = clean_html(raw)
        hidden_text, hidden_blocks = hf["hidden_text"], hf["hidden_blocks"]
    else:
        text, hidden_text, hidden_blocks = raw, "", []
    text, tf = clean_text(text)
    hidden_text, _ = clean_text(hidden_text)
    findings = {"hidden_blocks": hidden_blocks, **tf, **scan(text, hidden_text)}
    findings["verdict"] = verdict(findings)
    return text, findings
