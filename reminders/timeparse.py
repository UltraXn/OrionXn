"""Fechas en lenguaje natural (español) para recordatorios.

El modelo suele pasar ISO 8601; esto cubre lo que escribe Nero tal cual:
"en 20 min", "en 2 horas", "mañana a las 10", "hoy 18:30", "pasado mañana 9am",
"el viernes a las 9", "25/10 15:00", "2026-10-25 09:00".
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, tzinfo
from typing import Optional


def local_tz() -> tzinfo:
    try:
        from zoneinfo import ZoneInfo

        try:
            import config

            name = getattr(config, "TIMEZONE", "America/Santiago")
        except Exception:
            name = "America/Santiago"
        return ZoneInfo(name)
    except Exception:
        return datetime.now().astimezone().tzinfo


WEEKDAYS = {"lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6}
UNITS = {
    "s": 1,
    "seg": 1,
    "segundo": 1,
    "segundos": 1,
    "m": 60,
    "min": 60,
    "mins": 60,
    "minuto": 60,
    "minutos": 60,
    "h": 3600,
    "hr": 3600,
    "hrs": 3600,
    "hora": 3600,
    "horas": 3600,
    "d": 86400,
    "dia": 86400,
    "dias": 86400,
    "semana": 604800,
    "semanas": 604800,
}
WORD_NUMBERS = {
    "un": 1,
    "una": 1,
    "dos": 2,
    "tres": 3,
    "cuatro": 4,
    "cinco": 5,
    "diez": 10,
    "quince": 15,
    "veinte": 20,
    "media": 0.5,
}


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return " ".join(text.lower().strip().split())


def _time_of_day(text: str):
    """Hora del día en el texto: 'a las 10', '18:30', '9am', '7 pm', 'mediodia'. None si no hay."""
    if "mediodia" in text:
        return 12, 0
    if "medianoche" in text:
        return 0, 0
    suffix = r"\s*(am|pm|de la manana|de la tarde|de la noche)?"
    loose = False
    m = re.search(r"\b(\d{1,2}):(\d{2})" + suffix, text)
    if m:
        hh, mm, suf = int(m.group(1)), int(m.group(2)), m.group(3) or ""
    else:
        m = re.search(
            r"\b(?:a las|a la|las)\s+(\d{1,2})(?:\s+y\s+(\d{1,2}))?" + suffix + r"(?!\s*(?:min|hora|dia|seg))", text
        )
        if m:
            hh, mm, suf, loose = int(m.group(1)), int(m.group(2) or 0), m.group(3) or "", True
        else:
            m = re.search(r"\b(\d{1,2})\s*(am|pm)\b", text)
            if not m:
                return None
            hh, mm, suf = int(m.group(1)), 0, m.group(2)
    if suf in ("pm", "de la tarde", "de la noche") and hh < 12:
        hh += 12
    elif suf == "am" and hh == 12:
        hh = 0
    elif not suf and loose and 1 <= hh <= 7:
        hh += 12  # "a las 3" sin am/pm: casi siempre es de la tarde
    if hh > 23 or mm > 59:
        return None
    return hh, mm


def parse_when(text: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """Devuelve un datetime con zona horaria local, o None si no se entiende."""
    tz = local_tz()
    try:
        now = (now or datetime.now(tz)).astimezone(tz)
    except (ValueError, OverflowError):
        return None
    raw = str(text or "").strip()
    if not raw:
        return None

    # ISO 8601 (lo que suele mandar el modelo)
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        pass
    else:
        try:
            return dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)
        except (ValueError, OverflowError):
            return None

    t = _norm(raw)

    # Relativo: "en 20 min", "en dos horas", "dentro de media hora"
    m = re.search(r"\b(?:en|dentro de)\s+(\d+(?:[.,]\d+)?|[a-z]+)\s+([a-z]+)\b", t)
    if m and m.group(2) in UNITS:
        qty = m.group(1).replace(",", ".")
        n = float(qty) if re.match(r"^\d", qty) else WORD_NUMBERS.get(qty)
        if n is not None:
            try:
                return now + timedelta(seconds=n * UNITS[m.group(2)])
            except (ValueError, OverflowError):
                return None
    if re.search(r"\b(?:en|dentro de) media hora\b", t):
        try:
            return now + timedelta(minutes=30)
        except (ValueError, OverflowError):
            return None

    tod = _time_of_day(t)

    # Fecha explícita: 2026-10-25 o 25/10[/2026]
    day = None
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        try:
            day = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=tz)
        except (ValueError, OverflowError):
            return None
    else:
        m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
        if m:
            year = int(m.group(3)) if m.group(3) else now.year
            year = year + 2000 if year < 100 else year
            try:
                day = datetime(year, int(m.group(2)), int(m.group(1)), tzinfo=tz)
                if not m.group(3) and day.date() < now.date():
                    day = day.replace(year=year + 1)
            except (ValueError, OverflowError):
                return None

    if day is None:
        try:
            if "pasado manana" in t:
                day = now + timedelta(days=2)
            elif re.search(r"\bmanana\b", t.replace("de la manana", "")):
                day = now + timedelta(days=1)
            elif "hoy" in t or "esta noche" in t or "esta tarde" in t:
                day = now
            else:
                for name, idx in WEEKDAYS.items():
                    if re.search(rf"\b{name}\b", t):
                        ahead = (idx - now.weekday()) % 7
                        if ahead == 0 and (not tod or (tod[0], tod[1]) <= (now.hour, now.minute)):
                            ahead = 7
                        if "proximo" in t or "que viene" in t:
                            ahead = ahead if ahead > 0 else 7
                        day = now + timedelta(days=ahead)
                        break
        except (ValueError, OverflowError):
            return None

    if day is None and tod is None:
        return None
    if day is None:
        day = now
    if tod is None:
        tod = (19, 0) if "esta noche" in t else (16, 0) if "esta tarde" in t else (9, 0)
    try:
        result = day.replace(hour=tod[0], minute=tod[1], second=0, microsecond=0)
        if result <= now and not re.search(r"\d{4}-|/", t) and "hoy" not in t and day.date() == now.date():
            result += timedelta(days=1)  # "a las 8" cuando ya pasaron las 8 = mañana
    except (ValueError, OverflowError):
        return None
    return result


def next_occurrence(due: datetime, repeat: str) -> Optional[datetime]:
    if repeat == "diario":
        return due + timedelta(days=1)
    if repeat == "semanal":
        return due + timedelta(days=7)
    if repeat == "habiles":
        nxt = due + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
        return nxt
    if repeat == "mensual":
        import calendar

        month = due.month % 12 + 1
        year = due.year + (1 if due.month == 12 else 0)
        max_d = calendar.monthrange(year, month)[1]
        target_d = min(due.day, max_d)
        return due.replace(year=year, month=month, day=target_d)
    return None


def describe(dt: datetime, now: Optional[datetime] = None) -> str:
    tz = local_tz()
    dt = dt.astimezone(tz)
    now = (now or datetime.now(tz)).astimezone(tz)
    days = (dt.date() - now.date()).days
    hhmm = dt.strftime("%H:%M")
    if days == 0:
        return f"hoy a las {hhmm}"
    if days == 1:
        return f"mañana a las {hhmm}"
    names = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    if 1 < days < 7:
        return f"el {names[dt.weekday()]} a las {hhmm}"
    return dt.strftime("%d/%m/%Y a las %H:%M")
