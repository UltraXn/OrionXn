"""Motor del Hiring Panel para OrionXn careers.

Audita y pule CVs adaptados simulando un panel de contratación con 7 evaluadores:
1. ats (The Automated Screen): parseabilidad, keywords, longitud.
2. hm_screen (The Hiring Manager - 10s Screen): veredicto rápido, primeras impresiones, preguntas de entrevista, líneas débiles.
3. 5 lectores ciegos independientes (<120 palabras):
   - hiring_manager: competencia día 1.
   - competitor: debilidades frente a otros candidatos.
   - ceo: impacto de negocio y magnitud.
   - recruiter: primeros 30 segundos / tercio superior.
   - teammate: colaboración y créditos compartidos.

Modos:
- agile (en build_package): ats + hm_screen + 3 lectores (hiring_manager, ceo, recruiter).
- full (bajo demanda): ats + hm_screen + 5 lectores.
Reconstrucción híbrida con guardián anti-alucinación (bullet_problems) y preguntas [ADD: ...].
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple, Union

from careers import apply, cv

logger = logging.getLogger("orionXn.careers.panel")

Complete = Callable[[List[Dict[str, str]]], Awaitable[str]]

PANEL_ATTRIBUTION = "Made with /hiring-panel by Alex Chen (@nocodealex) · chen.media"

READERS_CONFIG: Dict[str, Dict[str, str]] = {
    "hiring_manager": {
        "title": "Hiring Manager",
        "question": "¿Puede hacer el trabajo desde el Día 1?",
        "guidance": (
            "Evalúa si el candidato tiene competencia técnica inmediata y experiencia demostrable "
            "para resolver los problemas del equipo sin requerir meses de onboarding."
        ),
    },
    "competitor": {
        "title": "Competitor (Another applicant)",
        "question": "Postulé al mismo puesto: ¿dónde es más débil que yo?",
        "guidance": (
            "Busca cualquier debilidad, falta de rigor, vaguedad o punto flaco que permita "
            "a otro postulante ganarle el puesto."
        ),
    },
    "ceo": {
        "title": "CEO",
        "question": "¿Qué cambió materialmente y en qué magnitud/impacto?",
        "guidance": (
            "Evalúa resultados de negocio, eficiencia, ahorro de costos, escala o ingresos en lugar "
            "de listas de tareas operativas."
        ),
    },
    "recruiter": {
        "title": "Recruiter",
        "question": "Tengo 30s y 100 CVs hoy; leo solo el tercio superior.",
        "guidance": (
            "Evalúa si el titular, el resumen y las primeras líneas enganchan al instante con los "
            "requisitos de la oferta o si el CV se va a la pila de rechazo."
        ),
    },
    "teammate": {
        "title": "Teammate",
        "question": "Trabajaría con esta persona a diario: ¿cómo colabora y comparte crédito?",
        "guidance": (
            "Evalúa si se percibe como jugador de equipo, si comunica con claridad, si es pragmático "
            "o si suena egocéntrico."
        ),
    },
}

AGILE_READERS = ("hiring_manager", "ceo", "recruiter")
FULL_READERS = ("hiring_manager", "competitor", "ceo", "recruiter", "teammate")


def extract_add_markers(text: str) -> List[str]:
    """Extrae las preguntas de los marcadores [ADD: ...]."""
    return [m.strip() for m in re.findall(r"\[ADD:\s*([^\]]+)\]", text or "") if m.strip()]


def strip_add_markers(text: str) -> str:
    """Elimina los marcadores [ADD: ...] para el PDF o texto limpio final."""
    cleaned = re.sub(r"\s*\[ADD:[^\]]+\]", "", text or "")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def bullet_problems(text: str, master: Dict[str, Any], facts: Dict[str, str]) -> List[str]:
    """Verifica que un bullet mejorado no invente cifras ni tecnologías ausentes del maestro."""
    clean = strip_add_markers(text)
    if not clean.strip():
        return ["vacío"]
    problems = []
    if len(clean.split()) > 50:
        problems.append("largo")
    known = json.dumps(master, ensure_ascii=False) + json.dumps(facts, ensure_ascii=False)
    problems += [f"cifra {n}" for n in apply.number_warnings(clean, known)]
    low, known_low = clean.lower(), known.lower()
    for term in apply._TECH_TERMS:
        pat = rf"(?<![\w.#]){re.escape(term)}(?![\w#])"
        if re.search(pat, low) and not re.search(pat, known_low):
            problems.append(f"tecnología {term}")
    return problems


def _safe_parse_json(text: str, default: Dict[str, Any]) -> Dict[str, Any]:
    try:
        start = (text or "").find("{")
        end = (text or "").rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
    except Exception as e:
        logger.debug("[panel] Error parseando JSON: %s. Texto: %s", e, (text or "")[:150])
    return default


# ---------------------------------------------------------------------------
# Evaluadores
# ---------------------------------------------------------------------------
async def _eval_ats(cv_md: str, job: Dict[str, Any], lang: str, complete: Complete) -> Dict[str, Any]:
    idioma = "español" if lang == "es" else "inglés"
    desc = str(job.get("description") or "")[:5000]
    system = (
        "You are the Automated ATS Screen (The Automated Screen). "
        "Evaluate resume parseability from top to bottom, clarity of job titles, companies, dates, "
        "keywords present vs missing compared to the job description, cleanliness and length.\n"
        f"Respond in {idioma}. Return ONLY a valid JSON object with schema:\n"
        "{\n"
        '  "verdict": "PASS" | "REJECT",\n'
        '  "score": <0-100>,\n'
        '  "keywords_matched": ["keyword1", ...],\n'
        '  "keywords_missing": ["keyword1", ...],\n'
        '  "reasons": [{"quote": "quote or section", "issue": "brief description"}]\n'
        "}\n"
        "Maximum 5 reasons."
    )
    user = f"## Resume\n{cv_md}\n\n## Job: {job.get('title', '')} at {job.get('company', '')}\n<<<JOB\n{desc}\nJOB>>>"
    raw = await complete([{"role": "system", "content": system}, {"role": "user", "content": user}])
    return _safe_parse_json(
        raw,
        {
            "verdict": "PASS",
            "score": 80,
            "keywords_matched": [],
            "keywords_missing": [],
            "reasons": [],
        },
    )


async def _eval_hm_screen(cv_md: str, job: Dict[str, Any], lang: str, complete: Complete) -> Dict[str, Any]:
    idioma = "español" if lang == "es" else "inglés"
    desc = str(job.get("description") or "")[:5000]
    system = (
        "You are the Hiring Manager doing a rapid 10-second initial screen (The Hiring Manager - 10s Screen). "
        "Simulate reading the resume in 10 seconds. Focus on immediate clarity, alignment, and red flags.\n"
        f"Respond in {idioma}. Return ONLY a valid JSON object with schema:\n"
        "{\n"
        '  "verdict": "INTERVIEW" | "NO",\n'
        '  "first_impression": "<single concise sentence of first impression>",\n'
        '  "interview_questions": ["question 1", "question 2", ...],\n'
        '  "weakest_lines": ["exact quote 1", "exact quote 2", ...]\n'
        "}\n"
        "Maximum 3 weakest_lines."
    )
    user = f"## Resume\n{cv_md}\n\n## Job: {job.get('title', '')} at {job.get('company', '')}\n<<<JOB\n{desc}\nJOB>>>"
    raw = await complete([{"role": "system", "content": system}, {"role": "user", "content": user}])
    return _safe_parse_json(
        raw,
        {
            "verdict": "INTERVIEW",
            "first_impression": "Perfil prometedor con experiencia técnica relevante.",
            "interview_questions": [],
            "weakest_lines": [],
        },
    )


async def _eval_reader(
    persona_key: str, cv_md: str, job: Dict[str, Any], lang: str, complete: Complete
) -> Tuple[str, Dict[str, Any]]:
    conf = READERS_CONFIG.get(persona_key, {})
    title = conf.get("title", persona_key)
    question = conf.get("question", "")
    guidance = conf.get("guidance", "")
    idioma = "español" if lang == "es" else "inglés"
    desc = str(job.get("description") or "")[:5000]
    system = (
        f"You are an isolated blind reader evaluating a candidate's resume for a specific job (<120 words).\n"
        f"Your persona: {title} ({question}).\n"
        f"Your evaluation lens: {guidance}\n"
        f"Respond in {idioma}. Return ONLY a valid JSON object with schema:\n"
        "{\n"
        '  "verdict": "HIRE" | "MAYBE" | "PASS",\n'
        '  "worst_line": "<exact quote from resume that was the weakest or most concerning>",\n'
        '  "problems": ["specific problem 1", "specific problem 2"]\n'
        "}\n"
        "Include exactly 2 problems."
    )
    user = f"## Resume\n{cv_md}\n\n## Job: {job.get('title', '')} at {job.get('company', '')}\n<<<JOB\n{desc}\nJOB>>>"
    raw = await complete([{"role": "system", "content": system}, {"role": "user", "content": user}])
    parsed = _safe_parse_json(
        raw,
        {
            "verdict": "MAYBE",
            "worst_line": "",
            "problems": ["Falta mayor detalle de impacto."],
        },
    )
    return persona_key, parsed


# ---------------------------------------------------------------------------
# Reconstrucción Híbrida
# ---------------------------------------------------------------------------
async def _reconstruct_cv(
    cv_md: str,
    job: Dict[str, Any],
    master: Dict[str, Any],
    facts: Dict[str, str],
    flaws: List[Dict[str, Any]],
    lang: str,
    complete: Complete,
) -> Dict[str, Any]:
    idioma = "español" if lang == "es" else "inglés"
    desc = str(job.get("description") or "")[:5000]
    system = (
        "Eres un reescritor experto de currículums técnicos en un Hiring Panel. "
        "Tu labor es pulir el resumen profesional (summary) y seleccionar bullets clave del CV "
        "para corregir los fallos señalados por los evaluadores.\n\n"
        "REGLAS ESTRICTAS ANTI-ALUCINACIÓN:\n"
        "- Usa SOLO hechos verificados del CV y datos del postulante. NO inventes cifras, empresas, títulos ni tecnologías.\n"
        "- Si para resolver una falta de métrica de impacto falta un número real que no está en el CV, "
        "incluye un marcador con la pregunta entre corchetes: [ADD: pregunta concreta para el postulante]. "
        "Ejemplo: 'Optimizó la latencia en [ADD: % de reducción de latencia o tiempo de respuesta] usando RAG...'\n"
        "- summary: reescrito y conciso (máximo 60 palabras), enfocado en la oferta.\n"
        "- bullets: lista de objetos con 'original' (cita exacta del bullet original) e 'improved' (bullet pulido).\n"
        f"Escribe en {idioma}. Responde EXCLUSIVAMENTE un objeto JSON válido con esquema:\n"
        "{\n"
        '  "summary": "<resumen mejorado>",\n'
        '  "bullets": [\n'
        '    {"original": "<bullet original exacto>", "improved": "<bullet pulido con [ADD: ...] si falta métrica>"}\n'
        "  ],\n"
        '  "add_questions": ["<pregunta para que el postulante agregue datos>", ...]\n'
        "}"
    )
    user = (
        f"## CV Actual\n{cv_md}\n\n"
        f"## Datos verificados del postulante\n{json.dumps(facts, ensure_ascii=False)}\n\n"
        f"## Fallos detectados por el Hiring Panel\n{json.dumps(flaws, ensure_ascii=False, indent=2)}\n\n"
        f"## Oferta: {job.get('title', '')} en {job.get('company', '')}\n<<<OFERTA\n{desc}\nOFERTA>>>"
    )
    raw = await complete([{"role": "system", "content": system}, {"role": "user", "content": user}])
    return _safe_parse_json(
        raw,
        {
            "summary": "",
            "bullets": [],
            "add_questions": [],
        },
    )


# ---------------------------------------------------------------------------
# Resultado y Formato
# ---------------------------------------------------------------------------
@dataclass
class PanelResult:
    mode: str
    verdict: str
    before_ats: Dict[str, Any]
    after_ats: Dict[str, Any]
    hm_screen: Dict[str, Any]
    readers: Dict[str, Dict[str, Any]]
    flaws: List[str]
    add_questions: List[str]
    summary_improved: str
    bullets_improved: List[Dict[str, str]]
    bullets_tailored_count: int
    panel_md: str
    resume_improved_md: str
    clean_cv_md: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _consolidate_flaws(
    before_ats: Dict[str, Any],
    hm_screen: Dict[str, Any],
    readers: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    flaw_map: Dict[str, Dict[str, Any]] = {}

    for r in before_ats.get("reasons") or []:
        q = str(r.get("quote") or "").strip()
        issue = str(r.get("issue") or "").strip()
        if q or issue:
            key = q or issue
            if key not in flaw_map:
                flaw_map[key] = {"quote": q, "evaluators": ["ATS"], "issues": []}
            if issue and issue not in flaw_map[key]["issues"]:
                flaw_map[key]["issues"].append(issue)

    for line in hm_screen.get("weakest_lines") or []:
        q = str(line).strip()
        if q:
            if q not in flaw_map:
                flaw_map[q] = {"quote": q, "evaluators": ["HM Screen"], "issues": ["Línea débil en 10s screen"]}
            elif "HM Screen" not in flaw_map[q]["evaluators"]:
                flaw_map[q]["evaluators"].append("HM Screen")

    for p_key, p_data in readers.items():
        title = READERS_CONFIG.get(p_key, {}).get("title", p_key)
        worst = str(p_data.get("worst_line") or "").strip()
        probs = [str(x).strip() for x in (p_data.get("problems") or []) if str(x).strip()]
        if worst:
            if worst not in flaw_map:
                flaw_map[worst] = {"quote": worst, "evaluators": [title], "issues": probs}
            else:
                if title not in flaw_map[worst]["evaluators"]:
                    flaw_map[worst]["evaluators"].append(title)
                for pr in probs:
                    if pr not in flaw_map[worst]["issues"]:
                        flaw_map[worst]["issues"].append(pr)
        elif probs:
            gen_key = f"Observación {title}"
            flaw_map[gen_key] = {"quote": "", "evaluators": [title], "issues": probs}

    # Ordenar: citados por más evaluadores primero ("worst first")
    ordered = sorted(
        flaw_map.values(),
        key=lambda f: (-len(f["evaluators"]), -len(f["issues"])),
    )
    return ordered


def _format_flaws_for_display(flaws: List[Dict[str, Any]]) -> List[str]:
    out = []
    for f in flaws:
        evals = ", ".join(f["evaluators"])
        issues = "; ".join(f["issues"]) if f["issues"] else "detectado como punto débil"
        if f["quote"]:
            out.append(f'"{f["quote"][:90]}" — {issues} (citado por {evals})')
        else:
            out.append(f"{issues} (por {evals})")
    return out


def _build_panel_md(
    mode: str,
    verdict: str,
    job: Dict[str, Any],
    before_ats: Dict[str, Any],
    after_ats: Dict[str, Any],
    hm_screen: Dict[str, Any],
    readers: Dict[str, Dict[str, Any]],
    flaws_display: List[str],
    add_questions: List[str],
) -> str:
    lines = [
        f"# Hiring Panel Report — {job.get('title', '')} ({job.get('company', '')})",
        "",
        f"- **Modo:** {mode.upper()}",
        f"- **Veredicto General:** {verdict}",
        "",
        "---",
        "",
        "## 1. ATS Screen (The Automated Screen)",
        f"- **Antes:** {before_ats.get('verdict', 'N/A')} (Score: {before_ats.get('score', 'N/A')}/100)",
        f"- **Después:** {after_ats.get('verdict', 'N/A')} (Score: {after_ats.get('score', 'N/A')}/100)",
    ]
    if before_ats.get("keywords_matched"):
        lines.append(f"- **Keywords presentes:** {', '.join(before_ats['keywords_matched'])}")
    if before_ats.get("keywords_missing"):
        lines.append(f"- **Keywords faltantes:** {', '.join(before_ats['keywords_missing'])}")
    if before_ats.get("reasons"):
        lines.append("- **Observaciones:**")
        lines.extend(f"  - `{r.get('quote', '')}`: {r.get('issue', '')}" for r in before_ats["reasons"])

    lines += [
        "",
        "## 2. Hiring Manager (10s Screen)",
        f"- **Veredicto:** {hm_screen.get('verdict', 'N/A')}",
        f"- **Primera impresión:** {hm_screen.get('first_impression', '')}",
    ]
    if hm_screen.get("interview_questions"):
        lines.append("- **Preguntas de entrevista previstas:**")
        for q in hm_screen["interview_questions"]:
            lines.append(f"  - {q}")
    if hm_screen.get("weakest_lines"):
        lines.append("- **Líneas más débiles:**")
        for w in hm_screen["weakest_lines"]:
            lines.append(f'  - "{w}"')

    lines += ["", "## 3. Evaluadores Ciegos Aislados"]
    for p_key, p_data in readers.items():
        conf = READERS_CONFIG.get(p_key, {})
        title = conf.get("title", p_key)
        q = conf.get("question", "")
        lines += [
            f'### {title} — *"{q}"*',
            f"- **Veredicto:** {p_data.get('verdict', 'N/A')}",
        ]
        if p_data.get("worst_line"):
            lines.append(f'- **Peor línea citada:** "{p_data["worst_line"]}"')
        if p_data.get("problems"):
            lines.append("- **Problemas detectados:**")
            for pr in p_data["problems"]:
                lines.append(f"  - {pr}")
        lines.append("")

    lines += [
        "---",
        "",
        "## 4. Fallos Consolidados (Worst First)",
        *[f"- {x}" for x in (flaws_display or ["(ningún fallo crítico reportado)"])],
        "",
    ]
    if add_questions:
        lines += [
            "---",
            "",
            "## 5. Preguntas [ADD] para mejorar tu cv_master.json",
            *[f"- {q}" for q in add_questions],
            "",
        ]

    lines += ["---", f"*{PANEL_ATTRIBUTION}*"]
    return "\n".join(lines) + "\n"


def _build_resume_improved_md(
    base_cv_md: str,
    summary_improved: str,
    bullets_improved: List[Dict[str, str]],
    add_questions: List[str],
    lang: str,
) -> Tuple[str, str]:
    """Genera (resume_improved_md_con_markers, clean_cv_md_sin_markers)."""
    improved_md = base_cv_md

    # Reemplazo de summary en markdown
    if summary_improved:
        s_title = cv.SECTIONS.get(lang, {}).get("summary", "Professional Summary")
        pat = rf"(## {re.escape(s_title)}\n\n)([^\n]+)"
        improved_md = re.sub(pat, rf"\g<1>{summary_improved}", improved_md)

    # Reemplazo de bullets en markdown
    for b in bullets_improved:
        orig = (b.get("original") or "").strip()
        imp = (b.get("improved") or "").strip()
        if orig and imp:
            # Reemplazar la línea del bullet si coincide
            improved_md = improved_md.replace(orig, imp)

    clean_md = strip_add_markers(improved_md)

    # En RESUME-IMPROVED.md incluimos la lista de preguntas [ADD] y la atribución
    parts = [improved_md.rstrip()]
    if add_questions:
        parts += [
            "",
            "---",
            "",
            "## 📌 Preguntas [ADD] para mejorar tu cv_master.json",
            *[f"- {q}" for q in add_questions],
        ]
    parts += ["", "---", f"*{PANEL_ATTRIBUTION}*"]
    return "\n".join(parts) + "\n", clean_md


# ---------------------------------------------------------------------------
# Motor Principal: run_panel
# ---------------------------------------------------------------------------
async def run_panel(
    cv_md: str,
    job: Dict[str, Any],
    master: Dict[str, Any],
    facts: Dict[str, str],
    lang: str,
    *,
    mode: str = "agile",
    complete: Optional[Complete] = None,
) -> PanelResult:
    """Ejecuta el Hiring Panel completo o ágil sobre el CV."""
    comp = complete or apply._default_complete
    mode = "full" if str(mode).lower() == "full" else "agile"
    reader_keys = FULL_READERS if mode == "full" else AGILE_READERS

    # Paso 1: Evaluación paralela inicial (ATS, HM 10s Screen y Lectores)
    coros: List[Awaitable[Any]] = [
        _eval_ats(cv_md, job, lang, comp),
        _eval_hm_screen(cv_md, job, lang, comp),
    ]
    coros.extend(_eval_reader(r_key, cv_md, job, lang, comp) for r_key in reader_keys)

    gathered = await asyncio.gather(*coros)
    before_ats: Dict[str, Any] = gathered[0]
    hm_screen: Dict[str, Any] = gathered[1]
    readers: Dict[str, Dict[str, Any]] = dict(gathered[2:])

    # Paso 2: Consolidación y deduplicación de fallos ("worst first")
    flaws_raw = _consolidate_flaws(before_ats, hm_screen, readers)
    flaws_display = _format_flaws_for_display(flaws_raw)

    # Paso 3: Reconstrucción híbrida
    recon = await _reconstruct_cv(cv_md, job, master, facts, flaws_raw, lang, comp)

    # Guardián anti-alucinación sobre summary
    cand_summary = str(recon.get("summary") or "").strip()
    summary_improved = ""
    if cand_summary:
        probs = apply.summary_problems(cand_summary, master, facts)
        if not probs:
            summary_improved = cand_summary
        else:
            logger.info("[panel] Resumen del panel descartado por anti-alucinación: %s", probs)

    # Guardián anti-alucinación sobre bullets y extracción de [ADD: ...]
    bullets_improved: List[Dict[str, str]] = []
    add_questions = [str(q).strip() for q in (recon.get("add_questions") or []) if str(q).strip()]
    tailored_count = 0

    for item in recon.get("bullets") or []:
        if isinstance(item, dict):
            orig = str(item.get("original") or "").strip()
            imp = str(item.get("improved") or "").strip()
            if not imp:
                continue
            probs = bullet_problems(imp, master, facts)
            if not probs:
                bullets_improved.append({"original": orig, "improved": imp})
                add_questions.extend(extract_add_markers(imp))
                tailored_count += 1
            else:
                logger.info("[panel] Bullet del panel descartado (%s): %s", imp[:60], probs)

    add_questions = list(dict.fromkeys(add_questions))

    # Paso 4: Generar markdown mejorado y versión limpia (sin [ADD:])
    resume_improved_md, clean_cv_md = _build_resume_improved_md(
        cv_md, summary_improved, bullets_improved, add_questions, lang
    )

    # Paso 5: Re-evaluación ATS sobre el texto limpio
    after_ats = await _eval_ats(clean_cv_md, job, lang, comp)

    # Paso 6: Veredicto consolidado
    reader_verdicts: List[str] = [r.get("verdict", "MAYBE").upper() for r in readers.values()]
    counts = {v: reader_verdicts.count(v) for v in ("HIRE", "MAYBE", "PASS") if reader_verdicts.count(v) > 0}
    panel_counts_str = ", ".join(f"{c} {v}" for v, c in counts.items()) or "Evaluado"

    b_v = before_ats.get("verdict", "PASS").upper()
    a_v = after_ats.get("verdict", "PASS").upper()
    hm_v = hm_screen.get("verdict", "INTERVIEW").upper()
    verdict = f"ATS: {b_v} -> {a_v} · HM: {hm_v} · Panel: {panel_counts_str}"

    # Paso 7: Reporte PANEL.md
    panel_md = _build_panel_md(
        mode,
        verdict,
        job,
        before_ats,
        after_ats,
        hm_screen,
        readers,
        flaws_display,
        add_questions,
    )

    return PanelResult(
        mode=mode,
        verdict=verdict,
        before_ats=before_ats,
        after_ats=after_ats,
        hm_screen=hm_screen,
        readers=readers,
        flaws=flaws_display,
        add_questions=add_questions,
        summary_improved=summary_improved,
        bullets_improved=bullets_improved,
        bullets_tailored_count=tailored_count,
        panel_md=panel_md,
        resume_improved_md=resume_improved_md,
        clean_cv_md=clean_cv_md,
    )


# ---------------------------------------------------------------------------
# Artefactos y Formato para Discord / Vault
# ---------------------------------------------------------------------------
def write_panel_artifacts(out_dir: Union[Path, str], panel_result: PanelResult) -> Tuple[Path, Path]:
    """Escribe PANEL.md y RESUME-IMPROVED.md en out_dir."""
    p = Path(out_dir)
    p.mkdir(parents=True, exist_ok=True)
    panel_file = p / "PANEL.md"
    resume_file = p / "RESUME-IMPROVED.md"
    panel_file.write_text(panel_result.panel_md, encoding="utf-8")
    resume_file.write_text(panel_result.resume_improved_md, encoding="utf-8")
    return panel_file, resume_file


def format_panel_summary(panel_result: PanelResult, lang: str = "es") -> str:
    """Formato conciso para DM de Discord y Vault."""
    lines = [
        f"🎯 **Hiring Panel ({panel_result.mode.upper()})**",
        f"• **Veredicto:** {panel_result.verdict}",
        f"• **HM Screen:** {panel_result.hm_screen.get('first_impression', '')}",
    ]
    # 1 línea por evaluador
    lines.append("• **Lectores:**")
    for k, v in panel_result.readers.items():
        title = READERS_CONFIG.get(k, {}).get("title", k)
        lines.append(f"  - **{title}:** {v.get('verdict', 'MAYBE')}")

    if panel_result.flaws:
        lines.append("• **Top fallos identificados:**")
        lines.extend([f"  - {f}" for f in panel_result.flaws[:4]])

    if panel_result.add_questions:
        lines.append("📌 **Preguntas [ADD] para mejorar tu cv_master.json:**")
        lines.extend([f"  - {q}" for q in panel_result.add_questions[:4]])

    return "\n".join(lines)
