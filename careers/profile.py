"""Perfil de búsqueda laboral del Creador y puntaje de ofertas contra ese perfil.

El perfil vive en DATA_DIR/job_profile.json (no viaja en sync_oci: se edita desde
Discord con la herramienta job_profile o con !perfil_laboral). Si no existe, se usan
los valores de la nota Vault/10-Proyectos/Career_Copilot_Empleabilidad.md.

El puntaje sigue la rúbrica de ai-job-search (04-job-evaluation.md): primero los
filtros duros (ubicación/remoto, exclusiones), después el puntaje. Aquí es una
heurística determinista y barata; la evaluación fina la hace el LLM con job_detail.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from careers.models import JobPosting

logger = logging.getLogger("orionXn.careers.profile")

SPAM_URL_TOKENS = (
    "whatjobs",
    "free resume",
    "bairesdev",
    "jooble",
    "bebee",
    "jobrapido",
    "learn4good",
    "neuvoo",
    "pub_api__cpl",
)

DEFAULT_EXCLUDE_COMPANIES = [
    "bairesdev",
    "whatjobs",
    "free resume",
    "jooble",
    "bebee",
    "jobrapido",
    "learn4good",
    "neuvoo",
]


@dataclass
class JobProfile:
    # Términos que se mandan a los portales (uno por consulta)
    # Alineado con el CV maestro (data/cv/cv_master.json): Full Stack & AI Systems Engineer
    queries: List[str] = field(default_factory=lambda: ["full stack", "ai engineer", "python", "next.js", "devops"])
    # Habilidades que suman puntaje si aparecen en título/tags/descripción (solo las que el CV respalda)
    skills: List[str] = field(
        default_factory=lambda: [
            "python",
            "typescript",
            "javascript",
            "fullstack",
            "full stack",
            "backend",
            "frontend",
            "ai",
            "ia",
            "llm",
            "agents",
            "mcp",
            "rag",
            "next.js",
            "react",
            "node.js",
            "fastapi",
            "postgresql",
            "supabase",
            "websockets",
            "docker",
            "linux",
            "devops",
            "sre",
            "cloudflare",
            "oracle cloud",
            "playwright",
            "automation",
            "automatización",
            "bash",
        ]
    )
    # Palabras que descartan la oferta si están en el título
    exclude: List[str] = field(default_factory=lambda: ["ventas", "sales", "call center", "telemarketing"])
    remote_only: bool = True
    # Zonas de remoto aceptables (texto libre que aparece en las restricciones del aviso)
    remote_ok: List[str] = field(
        default_factory=lambda: [
            "worldwide",
            "anywhere",
            "global",
            "latam",
            "latin america",
            "americas",
            "south america",
            "chile",
            "cl",
        ]
    )
    country: str = "Chile"  # para LinkedIn/freehire; nunca se muestra en canales públicos
    country_code: str = "cl"
    freehire_regions: List[str] = field(default_factory=lambda: ["latam", "global"])
    # Títulos o cargos hiper-senior que descartan la oferta
    exclude_titles: List[str] = field(
        default_factory=lambda: [
            "lead",
            "principal",
            "staff",
            "architect",
            "director",
            "head of",
            "vp",
            "manager",
            "chief",
        ]
    )
    exclude_companies: List[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_COMPANIES))
    # Límite superior de años de experiencia requeridos (ofertas que exijan más se descartan)
    max_years_experience: int = 4
    min_salary_usd_month: float = 0  # 0 = sin mínimo
    seniority: List[str] = field(default_factory=list)  # vacío = cualquiera
    languages: List[str] = field(default_factory=lambda: ["es", "en"])
    alert_min_score: int = 60
    max_age_days: int = 21

    def summary(self) -> str:
        sal = f"≥ USD {self.min_salary_usd_month:,.0f}/mes" if self.min_salary_usd_month else "sin mínimo"
        return (
            f"• Búsquedas: {', '.join(self.queries)}\n"
            f"• Habilidades que puntúan: {', '.join(self.skills)}\n"
            f"• Excluir títulos con: {', '.join(self.exclude) or '—'}\n"
            f"• Excluir empresas: {', '.join(self.exclude_companies) or '—'}\n"
            f"• Solo remoto: {'sí' if self.remote_only else 'no'} (zonas OK: {', '.join(self.remote_ok)})\n"
            f"• Excluir cargos hiper-senior: {', '.join(self.exclude_titles) or '—'}\n"
            f"• Años exp. máx: {self.max_years_experience} • Sueldo: {sal} • Seniority: {', '.join(self.seniority) or 'cualquiera'}\n"
            f"• Alertas desde puntaje {self.alert_min_score} • Antigüedad máx. {self.max_age_days} días"
        )


def _profile_path(path: Optional[Path] = None) -> Path:
    if path is not None:
        return Path(path)
    import config

    return Path(config.DATA_DIR) / "job_profile.json"


def load_profile(path: Optional[Path] = None) -> JobProfile:
    p = _profile_path(path)
    if not p.exists():
        return JobProfile()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.warning("Perfil laboral ilegible (%s), uso valores por defecto: %s", p, e)
        return JobProfile()
    known = {f.name for f in fields(JobProfile)}
    data = {k: v for k, v in raw.items() if k in known}
    if not data.get("exclude_companies"):
        data["exclude_companies"] = list(DEFAULT_EXCLUDE_COMPANIES)
    return JobProfile(**data)


def save_profile(profile: JobProfile, path: Optional[Path] = None) -> Path:
    p = _profile_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(asdict(profile), ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def update_profile(changes: Dict[str, Any], path: Optional[Path] = None) -> JobProfile:
    """Aplica cambios validados por tipo. Listas aceptan 'a, b, c'; prefijo '+'/'-' agrega/quita."""
    prof = load_profile(path)
    by_name = {f.name: f for f in fields(JobProfile)}
    for key, value in (changes or {}).items():
        if key not in by_name or value is None or value == "":
            continue
        current = getattr(prof, key)
        if isinstance(current, list):
            items = value if isinstance(value, list) else [x.strip() for x in str(value).split(",")]
            items = [str(x).strip() for x in items if str(x).strip()]
            if items and all(x[0] in "+-" for x in items):
                merged = list(current)
                for x in items:
                    term = x[1:].strip().lower()
                    if x[0] == "+" and term and term not in merged:
                        merged.append(term)
                    elif x[0] == "-" and term in merged:
                        merged.remove(term)
                setattr(prof, key, merged)
            else:
                setattr(prof, key, [x.lower() for x in items])
        elif isinstance(current, bool):
            setattr(prof, key, str(value).strip().lower() in ("1", "true", "sí", "si", "yes", "y"))
        elif isinstance(current, int | float):
            try:
                setattr(prof, key, type(current)(float(value)))
            except (TypeError, ValueError):
                continue
        else:
            setattr(prof, key, str(value).strip())
    save_profile(prof, path)
    return prof


# ---------------------------------------------------------------------------
# Puntaje
# ---------------------------------------------------------------------------
def _has_term(text: str, term: str) -> bool:
    term = term.lower().strip()
    if not term:
        return False
    if len(term) <= 3:  # "ai", "ia", "sre": palabra completa
        return re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text) is not None
    return term in text


_EXP_RANGE_PAT = re.compile(
    r"\b(\d{1,2})\s*(?:-|to|a)\s*(\d{1,2})\s*(?:years?|yrs?|años?)(?:\s*(?:of\s+(?:relevant\s+|professional\s+|work\s+)?experience|de\s+experiencia))?",
    re.I,
)
_EXP_PLUS_PAT = re.compile(
    r"\b(\d{1,2})\s*(?:\+|plus)\s*(?:years?|yrs?|años?)(?:\s*(?:of\s+(?:relevant\s+|professional\s+|work\s+)?experience|de\s+experiencia))?",
    re.I,
)
_EXP_PREFIX_PAT = re.compile(
    r"\b(?:minimum|at least|mínimo|al menos|experiencia (?:mínima )?de)\s*:?\s*(\d{1,2})\s*(?:\+|plus)?\s*(?:years?|yrs?|años?)",
    re.I,
)
_EXP_EXACT_PAT = re.compile(
    r"\b(\d{1,2})\s*(?:years?|yrs?|años?)\s*(?:of\s+(?:relevant\s+|professional\s+|work\s+)?experience|de\s+experiencia)\b",
    re.I,
)
_COMPANY_AGE_PAT = re.compile(
    r"(?:empresa con|company with|en el mercado|in the market|fundada hace)[^.,\n]*\d+\s*(?:years?|yrs?|años?)",
    re.I,
)


def extract_min_years_experience(text: str) -> Optional[int]:
    """Extrae el requisito mínimo de años de experiencia expresado en el texto (o None)."""
    if not text:
        return None
    cleaned = _COMPANY_AGE_PAT.sub(" ", text)
    found = []
    # Rangos primero (ej. 3-5 años): toma el límite inferior (3) y enmascara para evitar capturar el 5
    for m in _EXP_RANGE_PAT.finditer(cleaned):
        val = int(m.group(1))
        if 1 <= val <= 25:
            found.append(val)
    cleaned = _EXP_RANGE_PAT.sub(" ", cleaned)

    for pat in (_EXP_PLUS_PAT, _EXP_PREFIX_PAT, _EXP_EXACT_PAT):
        for m in pat.finditer(cleaned):
            val = int(m.group(1))
            if 1 <= val <= 25:
                found.append(val)

    return max(found) if found else None


_RESTRICTED_SCOPE = re.compile(
    r"\b(us|usa|u\.s\.|united states|canada|uk|united kingdom|europe|eu|emea|germany|india|apac|"
    r"north america|estados unidos)\b(?:[^,;]*\bonly\b)?",
    re.I,
)

_RESTRICTED_POST_SCOPE = re.compile(
    r"\b(?:only\s+(?:in\s+)?(?:us|usa|u\.s\.|united states|canada|uk|europe|eu)|"
    r"(?:us|usa|u\.s\.|united states|canada|uk|europe|eu)\s+only|"
    r"must\s+reside\s+in\s+(?:the\s+)?(?:us|usa|u\.s\.|united states|canada|uk|europe|eu)|"
    r"based\s+in\s+(?:the\s+)?(?:us|usa|u\.s\.|united states|canada|uk|europe|eu)\s+only|"
    r"residentes\s+en\s+(?:ee\.?uu\.?|estados unidos)|"
    r"solo\s+(?:para\s+)?(?:ee\.?uu\.?|estados unidos|us|usa))\b",
    re.I,
)


def _remote_scope_ok(job: JobPosting, profile: JobProfile) -> Optional[bool]:
    """True = zona aceptable, False = restringida a otra zona, None = no se sabe."""
    is_li_post = job.source in ("linkedin_post", "linkedin_posts")
    scope = f"{job.remote_scope} {job.location if job.source in ('remotive', 'linkedin') else ''}".lower().strip()
    if is_li_post and job.remote is True:
        if scope and _RESTRICTED_SCOPE.search(scope):
            return False
        return not _RESTRICTED_POST_SCOPE.search(f"{job.title}\n{job.description}")
    if not scope:
        return None
    if any(_has_term(scope, z) for z in profile.remote_ok):
        return True
    if _RESTRICTED_SCOPE.search(scope):
        return False
    return None


CHILE_TERMS = (
    "chile",
    "santiago",
    "providencia",
    "las condes",
    "vitacura",
    "ñuñoa",
    "huechuraba",
    "ciudad empresarial",
    "valparaíso",
    "valparaiso",
    "viña del mar",
    "concepción",
    "concepcion",
    "región metropolitana",
    "region metropolitana",
    "r.metropolitana",
    ".cl/",
    ".cl",
)


def _is_in_chile(job: JobPosting) -> bool:
    if job.source in ("chiletrabajos", "computrabajo", "chile_startups"):
        return True
    hay = f"{job.location} {job.remote_scope} {job.url}".lower()
    return any(t in hay for t in CHILE_TERMS)


def _age_days(job: JobPosting, now: Optional[datetime] = None) -> Optional[float]:
    if not job.posted_at:
        return None
    try:
        dt = datetime.fromisoformat(job.posted_at)
    except ValueError:
        return None
    ref = now if now is not None else datetime.now(timezone.utc)
    return (ref - dt).total_seconds() / 86400.0


def score_job(
    job: JobPosting,
    profile: Optional[JobProfile] = None,
    query: str = "",
    now: Optional[datetime] = None,
) -> JobPosting:
    """Rellena job.gate (PASS/FLAG/FAIL), job.score (0-100) y job.reasons."""
    reasons: List[str] = []
    gate = "PASS"
    in_chile = _is_in_chile(job)
    title = job.title.lower()
    tags = " ".join(job.tags).lower()
    desc = job.description.lower()
    url_low = (job.url or "").lower()
    comp_low = (job.company or "").lower()

    # Bloqueo inmediato de agregador spam / afiliados
    for token in SPAM_URL_TOKENS:
        if token in url_low or token in comp_low or token in title:
            job.gate, job.score, job.reasons = "FAIL", 0, ["agregador spam / afiliado"]
            return job

    # Sin perfil (usuario que no es el Creador): solo relevancia con la consulta
    skills = profile.skills if profile else [t for t in re.split(r"[\s,]+", query.lower()) if len(t) > 1]

    if profile:
        # Empresas excluidas contra company, url y title
        for bad_comp in profile.exclude_companies or []:
            bad_comp = bad_comp.lower().strip()
            if not bad_comp:
                continue
            if bad_comp in comp_low or bad_comp in url_low or bad_comp in title:
                job.gate, job.score, job.reasons = "FAIL", 0, [f"empresa excluida ('{bad_comp}')"]
                return job

        for bad in profile.exclude:
            if _has_term(title, bad):
                job.gate, job.score, job.reasons = "FAIL", 0, [f"título excluido ('{bad}')"]
                return job
        for bad in profile.exclude_titles:
            if _has_term(title, bad):
                job.gate, job.score, job.reasons = "FAIL", 0, [f"cargo excluido por seniority ('{bad}')"]
                return job
        if profile.max_years_experience:
            req_years = extract_min_years_experience(f"{job.title}\n{job.description}")
            if req_years is not None and req_years > profile.max_years_experience:
                job.gate, job.score, job.reasons = (
                    "FAIL",
                    0,
                    [f"exige {req_years}+ años de experiencia (máximo: {profile.max_years_experience})"],
                )
                return job
        if profile.remote_only:
            scope_ok = _remote_scope_ok(job, profile)
            if job.remote is False or job.remote is None or scope_ok is False:
                if in_chile:
                    gate = "PASS"
                    if job.remote is True:
                        if "remoto Chile" not in reasons:
                            reasons.append("remoto Chile")
                    else:
                        if "en Chile (híbrido/presencial)" not in reasons:
                            reasons.append("en Chile (híbrido/presencial)")
                else:
                    if job.remote is False:
                        job.gate, job.score, job.reasons = "FAIL", 0, ["no es remoto"]
                        return job
                    if scope_ok is False:
                        job.gate, job.score, job.reasons = (
                            "FAIL",
                            0,
                            [f"remoto restringido a otra zona ({job.remote_scope or job.location})"],
                        )
                        return job
                    if job.remote is None or scope_ok is None:
                        gate = "FLAG"
                        reasons.append("confirmar remoto/zona")
            else:
                if in_chile and "remoto Chile" not in reasons:
                    reasons.append("remoto Chile")
        if job.lang and profile.languages and job.lang not in profile.languages:
            gate = "FLAG"
            reasons.append(f"aviso en '{job.lang}'")

    score = 0.0
    title_hits = [s for s in skills if _has_term(title, s)]
    body_hits = [s for s in skills if s not in title_hits and (_has_term(tags, s) or _has_term(desc, s))]
    score += min(45, 25 * len(title_hits))
    score += min(25, 5 * len(body_hits))
    if title_hits:
        reasons.append("título: " + ", ".join(title_hits[:4]))
    if body_hits:
        reasons.append("pide: " + ", ".join(body_hits[:5]))

    usd = job.salary_usd_month()
    if profile and profile.min_salary_usd_month and usd is not None:
        if usd < profile.min_salary_usd_month:
            score -= 20
            reasons.append(f"sueldo bajo ({job.salary_label()})")
        else:
            score += 15
            reasons.append(f"sueldo {job.salary_label()}")
    elif usd is not None:
        score += 8  # transparencia salarial
        reasons.append(f"sueldo {job.salary_label()}")

    if profile and profile.seniority and job.seniority:
        if any(s.lower() in job.seniority.lower() for s in profile.seniority):
            score += 10
        else:
            score -= 10
            reasons.append(f"seniority {job.seniority}")

    if job.remote or in_chile:
        score += 10
    if job.source in ("linkedin_post", "linkedin_posts"):
        score += 15
        reasons.append("publicación directa en LinkedIn")
    age = _age_days(job, now=now)
    if age is not None:
        max_age = profile.max_age_days if profile else 30
        if age > max_age:
            score -= 25
            reasons.append(f"publicada hace {int(age)} días")
        elif age <= 3:
            score += 10
            reasons.append("nueva")
        elif age <= 7:
            score += 5

    if not title_hits and not body_hits:
        # Remoto, sueldo publicado o reciente no bastan si no pide nada de lo que sabes hacer
        score = min(score, 5)
        reasons.insert(0, "no calza con tus habilidades")

    job.gate = gate
    job.score = int(max(0, min(100, round(score))))
    job.reasons = reasons
    return job
