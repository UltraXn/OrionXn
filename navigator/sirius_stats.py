"""
Estadísticas de Sirius sobre los spans de telemetry.db (`!sirius stats` en el bot).

Lee los spans kind=sirius (una fila por llamada a herramienta, del bot o del MCP), kind=cdp
(fases: launch, navigate, settle...) y kind=decision (un paso del piloto automático, con
name = ruta: rules | s1 | s2) de las últimas N horas y calcula p50/p95, errores, bloqueos
del guard y el % de pasos decididos sin LLM.

Cada nodo guarda sus propios spans: en OCI se ve el bot; en el PC, Rigel. Para ver los de
Rigel en el PC:  python -m navigator.sirius_stats --hours 24
"""

import argparse
import math
import sqlite3
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

# Forzar codificación UTF-8 en terminal de Windows
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

_BLOCKED_ERRORS = {"BlockedURLError"}
_DISCORD_LIMIT = 1900


def percentile(values: Sequence[float], q: float) -> Optional[float]:
    """Percentil por rango más cercano (q entre 0 y 100)."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


@dataclass
class Row:
    name: str
    durations: List[float] = field(default_factory=list)
    errors: int = 0
    timeouts: int = 0
    blocked: int = 0
    callers: Counter = field(default_factory=Counter)

    @property
    def calls(self) -> int:
        return len(self.durations)

    @property
    def p50(self) -> Optional[float]:
        return percentile(self.durations, 50)

    @property
    def p95(self) -> Optional[float]:
        return percentile(self.durations, 95)


@dataclass
class SiriusStats:
    hours: float
    tools: Dict[str, Row]
    phases: Dict[str, Row]
    decision_paths: Dict[str, Row]
    recent_errors: List[Tuple[str, str, str, str]]  # (ts, herramienta, tipo, mensaje)
    db_found: bool = True

    def path_share(self, *paths: str) -> Optional[float]:
        total = sum(r.calls for r in self.decision_paths.values())
        return sum(self.decision_paths[p].calls for p in paths if p in self.decision_paths) / total if total else None

    @property
    def s1_share(self) -> Optional[float]:
        return self.path_share("s1")


def _cutoff(hours: float, now: Optional[datetime]) -> str:
    now = now or datetime.now(timezone.utc)
    return (now - timedelta(hours=hours)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def collect(db_path: Union[str, Path], hours: float = 24.0, now: Optional[datetime] = None) -> SiriusStats:
    """Agrega los spans de Sirius. Abre la base en solo lectura: no compite con el escritor."""
    path = Path(db_path)
    empty = SiriusStats(hours, {}, {}, {}, [], db_found=path.exists())
    if not path.exists():
        return empty
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5.0)
    try:
        rows = conn.execute(
            "SELECT kind, name, status, ts, duration_ms, error_type, error_msg, caller "
            "FROM spans WHERE kind IN ('sirius', 'cdp', 'decision') AND ts >= ? ORDER BY ts",
            (_cutoff(hours, now),),
        ).fetchall()
    except sqlite3.OperationalError:  # base recién creada, sin tabla todavía
        return empty
    finally:
        conn.close()

    tools: Dict[str, Row] = {}
    phases: Dict[str, Row] = {}
    paths: Dict[str, Row] = {}
    errors: List[Tuple[str, str, str, str]] = []
    for kind, name, status, ts, duration, err_type, err_msg, caller in rows:
        bucket = {"sirius": tools, "cdp": phases}.get(kind, paths)
        row = bucket.setdefault(name, Row(name))
        row.durations.append(float(duration or 0.0))
        row.callers[(caller or "internal").split(":")[0]] += 1
        if err_type in _BLOCKED_ERRORS:
            row.blocked += 1
        elif status == "timeout":
            row.timeouts += 1
        elif status not in ("ok", "fallback"):
            row.errors += 1
            if kind == "sirius":
                errors.append((ts, name, err_type or status, err_msg or ""))
    return SiriusStats(hours, tools, phases, paths, errors[-5:][::-1])


def _ms(value: Optional[float]) -> str:
    if value is None:
        return "-"
    return f"{value / 1000:.1f}s" if value >= 1000 else f"{value:.0f}ms"


def format_report(stats: SiriusStats) -> str:
    """Texto para Discord (bloques de código monoespaciados, bajo el límite de 2000 caracteres)."""
    title = f"🐕 **Sirius · últimas {stats.hours:g} h**"
    if not stats.db_found:
        return f"{title}\nNo hay base de telemetría en este nodo todavía."
    if not stats.tools and not stats.phases and not stats.decision_paths:
        return f"{title}\nSin llamadas a Sirius en este periodo."

    lines = [title]
    if stats.tools:
        lines.append("```")
        lines.append(f"{'herramienta':<24}{'n':>5}{'p50':>8}{'p95':>8}  err blq t/o  origen")
        for row in sorted(stats.tools.values(), key=lambda r: r.calls, reverse=True):
            origin = ",".join(f"{c}:{n}" for c, n in row.callers.most_common(2))
            lines.append(
                f"{row.name[:23]:<24}{row.calls:>5}{_ms(row.p50):>8}{_ms(row.p95):>8}"
                f"  {row.errors:>3} {row.blocked:>3} {row.timeouts:>3}  {origin}"
            )
        lines.append("```")
    if stats.phases:
        lines.append("**Fases CDP**")
        lines.append("```")
        for row in sorted(stats.phases.values(), key=lambda r: r.p95 or 0, reverse=True)[:8]:
            fails = row.errors + row.timeouts
            lines.append(
                f"{row.name[:23]:<24}{row.calls:>5}{_ms(row.p50):>8}{_ms(row.p95):>8}"
                + (f"  ❌{fails}" if fails else "")
            )
        lines.append("```")
    local = stats.path_share("rules", "s1")
    if local is None:
        lines.append("Piloto automático: sin pasos en este periodo.")
    else:
        detail = " · ".join(
            f"{r.name} {r.calls} (p50 {_ms(r.p50)})"
            for r in sorted(stats.decision_paths.values(), key=lambda r: r.calls, reverse=True)
        )
        lines.append(f"Piloto automático: **{local:.0%}** de pasos sin LLM ({detail})")
    if stats.recent_errors:
        lines.append("**Últimos errores**")
        for ts, name, err_type, msg in stats.recent_errors:
            lines.append(f"• `{ts[11:19]}` {name}: {err_type} {msg[:120]}".rstrip())

    text = "\n".join(lines)
    if len(text) > _DISCORD_LIMIT:
        text = text[:_DISCORD_LIMIT].rsplit("\n", 1)[0] + "\n…"
        if text.count("```") % 2:
            text += "\n```"
    return text


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Estadísticas de Sirius desde telemetry.db")
    parser.add_argument("--hours", type=float, default=24.0)
    parser.add_argument("--db", help="Ruta de telemetry.db (por defecto, la de telemetry)")
    args = parser.parse_args(argv)
    if args.db:
        db = Path(args.db)
    else:
        import telemetry

        db = telemetry.db_path()
    print(format_report(collect(db, args.hours)).replace("```", "").replace("**", ""))


if __name__ == "__main__":
    main()
