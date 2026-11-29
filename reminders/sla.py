"""SLA de proyectos escritos en las notas del Vault.

Formatos que entiende (los que ya usan las notas de 10-Proyectos):
- "- [ ] **Fase 1 (...):** SLA 24h (Límite: 2026-09-03)"           -> fecha explícita
- "> * **SLA Módulo 1 (`getonbrd_radar`):** 48 Horas (Límite: 2026-09-02 04:20:00)."
- "* **SLA Fase 1 (Rastreo...):** 24 Horas."                         -> fecha = 'fecha:' de la nota + 24 h
- "SLA Módulo 2 (...): 72 Horas tras completar Módulo 1."           -> encadenado: sin fecha hasta que cierre el anterior
Una línea con ✅, "- [x]" o "Implementado" cuenta como cumplida.
No escribe en el Vault: lo cerrado o pospuesto desde Discord se guarda en reminders.db.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from reminders.timeparse import local_tz

SKIP_PARTS = ("Archivo", "Logs", ".obsidian", ".trash")
SKIP_FILES = ("Recordatorios_Pendientes.md",)  # tablero generado por el antiguo CEP-Daemon

CRITICAL_H = 6
SOON_H = 48

_SLA_LINE = re.compile(r"\bSLA\b", re.I)
_LIMIT = re.compile(r"L[íi]mite:\s*`?(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2})(?::\d{2})?)?", re.I)
_HOURS = re.compile(r"(?:SLA\s*)?(\d{1,4})\s*(?:h\b|horas?\b)", re.I)
_DONE = re.compile(r"✅|\[x\]|\bimplementad[oa]\b|\bcompletad[oa]\b|\bcumplid[oa]\b", re.I)
_CHAINED = re.compile(r"\btras\s+(?:completar|cerrar|terminar)\b", re.I)
_FECHA = re.compile(r"^fecha:\s*['\"]?(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}))?", re.I | re.M)


@dataclass
class SlaItem:
    item_id: str
    project: str
    phase: str
    note: str
    deadline: Optional[datetime]
    done: bool = False
    chained: bool = False
    hours: Optional[int] = None
    level: str = field(default="")

    def remaining_h(self, now: datetime) -> Optional[float]:
        if not self.deadline:
            return None
        return (self.deadline - now).total_seconds() / 3600


def _clean_phase(line: str) -> str:
    text = re.sub(r"^[\s>*\-]*(\[[ xX]\]\s*)?", "", line)
    text = text.replace("**", "").replace("`", "")
    head = text.split(":")[0].strip() if ":" in text else text.strip()
    head = re.sub(r"^SLA\s+", "", head, flags=re.I)
    if head.lower() in ("sla", "sla target", "target", ""):
        head = "Proyecto completo"
    return head[:120]


def _parse_date(day: str, hhmm: Optional[str], end_of_day: bool) -> datetime:
    tz = local_tz()
    if hhmm:
        return datetime.fromisoformat(f"{day} {hhmm}").replace(tzinfo=tz)
    base = datetime.fromisoformat(day).replace(tzinfo=tz)
    return base.replace(hour=23, minute=59) if end_of_day else base


def parse_note(path: Path, vault: Optional[Path] = None) -> List[SlaItem]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    if not _SLA_LINE.search(text):
        return []
    rel = str(path.relative_to(vault)) if vault else path.name
    project = path.stem
    m = _FECHA.search(text)
    base = _parse_date(m.group(1), m.group(2), end_of_day=False) if m else None
    if base is None:
        try:
            base = datetime.fromtimestamp(path.stat().st_mtime, tz=local_tz())
        except OSError:
            base = None

    items: List[SlaItem] = []
    in_front = False
    for i, line in enumerate(text.splitlines()):
        if i == 0 and line.strip() == "---":
            in_front = True
            continue
        if in_front:
            if line.strip() == "---":
                in_front = False
            continue
        if not _SLA_LINE.search(line) and not _LIMIT.search(line):
            continue
        if line.lstrip().startswith("#"):
            continue  # encabezado de sección ("## SLA & Control de Tiempos")
        limit = _LIMIT.search(line)
        hours = _HOURS.search(line)
        chained = bool(_CHAINED.search(line))
        if not limit and not hours:
            target = re.search(r"SLA Target:\*{0,2}\s*(\d{4}-\d{2}-\d{2})", line, re.I)
            if not target:
                continue
            limit_day, limit_time = target.group(1), None
        else:
            limit_day, limit_time = (limit.group(1), limit.group(2)) if limit else (None, None)
        deadline = None
        if limit_day:
            deadline = _parse_date(limit_day, limit_time, end_of_day=True)
        elif hours and not chained and base:
            deadline = base + timedelta(hours=int(hours.group(1)))
        phase = _clean_phase(line)
        item_id = hashlib.sha1(f"{rel}|{phase}".encode("utf-8")).hexdigest()[:12]
        items.append(SlaItem(
            item_id=item_id, project=project, phase=phase, note=rel, deadline=deadline,
            done=bool(_DONE.search(line)), chained=chained and not limit_day,
            hours=int(hours.group(1)) if hours else None,
        ))
    # "SLA Target" y una fase con la misma fecha: quedarse con las fases
    phases = [it for it in items if it.phase != "Proyecto completo"]
    if phases:
        items = phases
    # Mismo id repetido (el tablero y la nota): uno solo
    seen: Dict[str, SlaItem] = {}
    for it in items:
        seen.setdefault(it.item_id, it)
    return list(seen.values())


def vault_dir() -> Optional[Path]:
    try:
        import config
        return Path(config.VAULT_DIR)
    except Exception:
        return None


def iter_notes(vault: Path) -> Iterable[Path]:
    for path in vault.rglob("*.md"):
        if path.name in SKIP_FILES or any(part in SKIP_PARTS for part in path.parts):
            continue
        yield path


def classify(item: SlaItem, now: datetime) -> str:
    if item.done:
        return "cumplido"
    if item.chained:
        return "en espera"
    rem = item.remaining_h(now)
    if rem is None:
        return "sin fecha"
    if rem < 0:
        return "vencido"
    if rem <= CRITICAL_H:
        return "crítico"
    if rem <= SOON_H:
        return "próximo"
    return "en plazo"


LEVEL_ICON = {"vencido": "🔴", "crítico": "🟠", "próximo": "🟡", "en plazo": "🟢", "en espera": "⏸️", "sin fecha": "⚪", "cumplido": "✅", "cerrado": "✅", "pospuesto": "💤"}
LEVEL_ORDER = ["vencido", "crítico", "próximo", "en plazo", "en espera", "sin fecha", "pospuesto", "cumplido", "cerrado"]


def scan(vault: Optional[Path] = None, now: Optional[datetime] = None, states: Optional[Dict[str, Dict]] = None) -> List[SlaItem]:
    """Todos los SLA del Vault con su nivel; aplica lo cerrado o pospuesto desde Discord."""
    vault = vault or vault_dir()
    if not vault or not vault.exists():
        return []
    now = now or datetime.now(local_tz())
    states = states or {}
    out: List[SlaItem] = []
    for path in iter_notes(vault):
        for item in parse_note(path, vault):
            st = states.get(item.item_id) or {}
            if st.get("closed"):
                item.level = "cerrado"
            elif st.get("snoozed_until") and st["snoozed_until"] > now.timestamp():
                item.level = "pospuesto"
            else:
                item.level = classify(item, now)
            out.append(item)
    out.sort(key=lambda it: (LEVEL_ORDER.index(it.level), it.deadline or now.replace(year=now.year + 50)))
    return out


def format_item(item: SlaItem, now: datetime) -> str:
    icon = LEVEL_ICON.get(item.level, "•")
    rem = item.remaining_h(now)
    when = ""
    if item.deadline and item.level not in ("cumplido", "cerrado"):
        if rem is not None and rem < 0:
            ago = -rem
            when = f" · venció hace {ago / 24:.0f} d" if ago >= 48 else f" · venció hace {ago:.0f} h"
        elif rem is not None:
            when = f" · quedan {rem / 24:.0f} d" if rem >= 48 else f" · quedan {rem:.0f} h"
        when += f" ({item.deadline.strftime('%d/%m %H:%M')})"
    elif item.level == "en espera":
        when = f" · {item.hours} h después de la fase anterior" if item.hours else ""
    return f"{icon} **{item.project}** · {item.phase}{when} · `{item.item_id}`"
