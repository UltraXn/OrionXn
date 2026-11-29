"""Modelo común de oferta laboral: cada fuente normaliza a JobPosting."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from careers.job_key import make_key


@dataclass
class JobPosting:
    source: str  # getonbrd | remotive | freehire | chiletrabajos | computrabajo | chile_startups | linkedin
    ext_id: str  # id de la oferta en su portal
    title: str
    company: str
    url: str
    location: str = ""
    remote: Optional[bool] = None  # None = no se sabe
    remote_scope: str = ""  # restricción de zona del remoto ("Worldwide", "USA only", "latam"...)
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    salary_currency: str = ""
    salary_period: str = ""  # hour | month | year | ""
    seniority: str = ""
    lang: str = ""  # idioma del aviso si el portal lo dice (es/en)
    posted_at: str = ""  # ISO 8601 (UTC) o ""
    tags: List[str] = field(default_factory=list)
    description: str = ""  # texto ya pasado por posting_guard
    guard_verdict: str = ""
    # Calculados por matcher
    score: int = 0
    reasons: List[str] = field(default_factory=list)
    gate: str = "PASS"  # PASS | FLAG | FAIL

    @property
    def key(self) -> str:
        return make_key(self.company, self.title, self.url)

    def salary_usd_month(self) -> Optional[float]:
        """Techo del rango en USD/mes, si se puede saber sin tipo de cambio o convirtiendo CLP."""
        top = self.salary_max or self.salary_min
        if not top:
            return None
        cur = (self.salary_currency or "USD").upper()
        if cur == "USD":
            if self.salary_period == "hour":
                return float(top) * 160.0
            if self.salary_period == "year" or (not self.salary_period and top > 20000):
                return top / 12.0
            return float(top)
        if cur == "CLP":
            val = float(top)
            if self.salary_period == "hour":
                val = val * 160.0
            elif self.salary_period == "year":
                val = val / 12.0
            return val / 950.0
        return None

    def salary_label(self) -> str:
        if not (self.salary_min or self.salary_max):
            return ""
        cur = (self.salary_currency or "USD").upper()
        per = {"month": "/mes", "year": "/año", "hour": "/h"}.get(self.salary_period, "")
        lo, hi = self.salary_min, self.salary_max
        if lo and hi and lo != hi:
            return f"{cur} {lo:,.0f}-{hi:,.0f}{per}"
        return f"{cur} {(hi or lo):,.0f}{per}"
