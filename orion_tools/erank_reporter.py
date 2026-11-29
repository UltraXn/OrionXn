"""Automated eRank research pipeline, configurable scheduler, and Vault/NotebookLM sync.

Generates periodic keyword intelligence reports for Etsy Invitaciones, stores
Markdown + CSV artifacts in the Obsidian Vault, uploads reports to NotebookLM,
and exposes historical snapshots so OrionXn can answer questions conversationally.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import config
from orion_tools import notebooklm_bridge

logger = logging.getLogger("orionXn.erank_reporter")

MOCHI_USER_ID = 685687901975347258
DEFAULT_TIMEZONE = "America/Santiago"
DEFAULT_COUNTRY = "USA"
DEFAULT_KEYWORDS = [
    "wedding invitation template",
    "bilingual wedding invitation",
    "canva wedding website",
    "digital wedding invite",
]

VALID_FREQUENCIES = ("daily", "weekly", "every_n_days")
WEEKDAY_NAMES_ES = (
    "Lunes",
    "Martes",
    "Miércoles",
    "Jueves",
    "Viernes",
    "Sábado",
    "Domingo",
)

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT_DIR / "data" / "erank_schedule.json"
DEFAULT_HISTORY_PATH = ROOT_DIR / "data" / "erank_history.json"
DEFAULT_REPORTS_DIR = ROOT_DIR / "Vault" / "10-Proyectos" / "Etsy_Invitaciones" / "metricas" / "erank_informes"
DEFAULT_CSV_DIR = ROOT_DIR / "Vault" / "10-Proyectos" / "Etsy_Invitaciones" / "metricas"
MAX_HISTORY_ENTRIES = 30


# =============================================================================
# Pure Metric Extraction & Normalization
# =============================================================================


def extract_metric_int(item: Dict[str, Any], key: str) -> int:
    raw = item.get(key, 0)
    if isinstance(raw, dict):
        raw = raw.get("order_value", raw.get("value", 0))
    try:
        return int(float(raw or 0))
    except (TypeError, ValueError):
        return 0


def extract_metric_ctr(item: Dict[str, Any]) -> float:
    raw = item.get("avg_ctr", 0)
    if isinstance(raw, dict):
        raw = raw.get("value", raw.get("order_value", 0))
    if isinstance(raw, str):
        raw = raw.replace("%", "").strip()
    try:
        return round(float(raw or 0.0), 2)
    except (TypeError, ValueError):
        return 0.0


def normalize_keyword_row(item: Dict[str, Any]) -> Dict[str, Any]:
    kw = str(item.get("keyword", "")).strip()
    searches = extract_metric_int(item, "avg_searches")
    clicks = extract_metric_int(item, "avg_clicks")
    ctr = extract_metric_ctr(item)
    comp = extract_metric_int(item, "competition")
    ratio = round(searches / comp, 4) if comp > 0 else float(searches)
    return {
        "keyword": kw,
        "searches": searches,
        "clicks": clicks,
        "ctr": ctr,
        "competition": comp,
        "ratio": ratio,
    }


def _opportunity_score(row: Dict[str, Any]) -> float:
    """Rank keywords favoring real demand + manageable Etsy competition + CTR."""
    searches = row["searches"]
    comp = row["competition"]
    ctr = row["ctr"]
    if searches <= 0:
        return 0.0
    comp_penalty = max(comp, 250)
    ctr_boost = 1.0 + min(ctr, 150.0) / 100.0
    return round((searches * ctr_boost) / (comp_penalty**0.65), 4)


def _slugify_keyword(keyword: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "_", keyword.strip().lower()).strip("_")
    return clean[:50] or "keyword"


# =============================================================================
# Schedule Config Persistence & Evaluation
# =============================================================================


def default_schedule_config() -> Dict[str, Any]:
    return {
        "enabled": True,
        "frequency": "weekly",
        "interval_days": 7,
        "weekday": 0,  # Monday
        "hour": 10,
        "minute": 0,
        "timezone": DEFAULT_TIMEZONE,
        "country": DEFAULT_COUNTRY,
        "keywords": list(DEFAULT_KEYWORDS),
        "recipients": [config.CREATOR_ID, MOCHI_USER_ID],
        "notebooklm_id": notebooklm_bridge.DEFAULT_ETSY_NOTEBOOK_ID,
        "sync_notebooklm": True,
        "export_csv": True,
        "last_run_at": None,
        "last_report_path": None,
        "last_notebooklm_source_id": None,
    }


def load_schedule_config(path: Path = DEFAULT_CONFIG_PATH) -> Dict[str, Any]:
    defaults = default_schedule_config()
    if not path.is_file():
        return defaults
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            defaults.update(loaded)
    except Exception as exc:
        logger.warning("No se pudo leer %s (%s); usando defaults.", path, exc)
    return defaults


def save_schedule_config(cfg: Dict[str, Any], path: Path = DEFAULT_CONFIG_PATH) -> Dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(path)
    return cfg


def parse_hhmm(time_str: str) -> Tuple[int, int]:
    match = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", time_str or "")
    if not match:
        raise ValueError("Formato de hora inválido. Usa HH:MM (ej: 10:00 o 18:30).")
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("Hora fuera de rango (00:00 a 23:59).")
    return hour, minute


def _apply_keyword_updates(
    current: List[str],
    keywords: Optional[List[str]] = None,
    add_keywords: Optional[List[str]] = None,
    remove_keywords: Optional[List[str]] = None,
) -> List[str]:
    result = [k.strip() for k in keywords if k and k.strip()] if keywords is not None else list(current)
    existing_lower = {k.lower() for k in result}

    if add_keywords:
        for kw in add_keywords:
            clean = kw.strip()
            if clean and clean.lower() not in existing_lower:
                result.append(clean)
                existing_lower.add(clean.lower())

    if remove_keywords:
        to_remove = {k.strip().lower() for k in remove_keywords if k and k.strip()}
        result = [k for k in result if k.lower() not in to_remove]

    return result


def update_schedule_config(
    *,
    enabled: Optional[bool] = None,
    frequency: Optional[str] = None,
    weekday: Optional[int] = None,
    hour: Optional[int] = None,
    minute: Optional[int] = None,
    interval_days: Optional[int] = None,
    country: Optional[str] = None,
    keywords: Optional[List[str]] = None,
    add_keywords: Optional[List[str]] = None,
    remove_keywords: Optional[List[str]] = None,
    sync_notebooklm: Optional[bool] = None,
    export_csv: Optional[bool] = None,
    notebooklm_id: Optional[str] = None,
    path: Path = DEFAULT_CONFIG_PATH,
) -> Dict[str, Any]:
    cfg = load_schedule_config(path)

    if enabled is not None:
        cfg["enabled"] = bool(enabled)
    if frequency is not None:
        freq = frequency.strip().lower()
        if freq not in VALID_FREQUENCIES:
            raise ValueError(f"Frecuencia inválida '{frequency}'. Usa: {', '.join(VALID_FREQUENCIES)}.")
        cfg["frequency"] = freq
    if weekday is not None:
        if not (0 <= int(weekday) <= 6):
            raise ValueError("El día de la semana debe estar entre 0 (Lunes) y 6 (Domingo).")
        cfg["weekday"] = int(weekday)
    if hour is not None:
        if not (0 <= int(hour) <= 23):
            raise ValueError("La hora debe estar entre 0 y 23.")
        cfg["hour"] = int(hour)
    if minute is not None:
        if not (0 <= int(minute) <= 59):
            raise ValueError("El minuto debe estar entre 0 y 59.")
        cfg["minute"] = int(minute)
    if interval_days is not None:
        if not (1 <= int(interval_days) <= 60):
            raise ValueError("El intervalo en días debe estar entre 1 y 60.")
        cfg["interval_days"] = int(interval_days)
    if country is not None and country.strip():
        cfg["country"] = country.strip().upper()
    if sync_notebooklm is not None:
        cfg["sync_notebooklm"] = bool(sync_notebooklm)
    if export_csv is not None:
        cfg["export_csv"] = bool(export_csv)
    if notebooklm_id is not None and notebooklm_id.strip():
        cfg["notebooklm_id"] = notebooklm_id.strip()

    if keywords is not None or add_keywords is not None or remove_keywords is not None:
        cfg["keywords"] = _apply_keyword_updates(
            cfg.get("keywords", []),
            keywords=keywords,
            add_keywords=add_keywords,
            remove_keywords=remove_keywords,
        )

    return save_schedule_config(cfg, path)


def _get_tz(cfg: Dict[str, Any]) -> ZoneInfo:
    tz_name = str(cfg.get("timezone") or DEFAULT_TIMEZONE)
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo(DEFAULT_TIMEZONE)


def is_schedule_due(cfg: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    """Return True when the configured schedule should trigger a new report."""
    if not cfg.get("enabled", True):
        return False
    if not cfg.get("keywords"):
        return False

    tz = _get_tz(cfg)
    current = (now or datetime.now(tz)).astimezone(tz)

    target_hour = int(cfg.get("hour", 10))
    target_minute = int(cfg.get("minute", 0))
    if (current.hour, current.minute) < (target_hour, target_minute):
        return False

    last_raw = cfg.get("last_run_at")
    last_dt: Optional[datetime] = None
    if last_raw:
        try:
            last_dt = datetime.fromisoformat(str(last_raw)).astimezone(tz)
        except ValueError:
            last_dt = None

    freq = cfg.get("frequency", "weekly")
    if freq == "daily":
        return last_dt is None or last_dt.date() < current.date()

    if freq == "weekly":
        target_weekday = int(cfg.get("weekday", 0))
        if current.weekday() != target_weekday:
            return False
        return last_dt is None or last_dt.date() < current.date()

    if freq == "every_n_days":
        interval = max(1, int(cfg.get("interval_days", 7)))
        if last_dt is None:
            return True
        return (current.date() - last_dt.date()).days >= interval

    return False


def describe_schedule(cfg: Dict[str, Any]) -> str:
    if not cfg.get("enabled", True):
        return "⏸️ Pausado"

    hhmm = f"{int(cfg.get('hour', 10)):02d}:{int(cfg.get('minute', 0)):02d}"
    tz_name = cfg.get("timezone", DEFAULT_TIMEZONE)
    freq = cfg.get("frequency", "weekly")

    if freq == "daily":
        return f"📅 Diario a las {hhmm} ({tz_name})"
    if freq == "weekly":
        day_idx = int(cfg.get("weekday", 0)) % 7
        return f"📅 Semanal · {WEEKDAY_NAMES_ES[day_idx]} a las {hhmm} ({tz_name})"
    interval = int(cfg.get("interval_days", 7))
    return f"📅 Cada {interval} días a las {hhmm} ({tz_name})"


# =============================================================================
# History & Delta Comparison
# =============================================================================


def load_history(path: Path = DEFAULT_HISTORY_PATH) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def append_history(entry: Dict[str, Any], path: Path = DEFAULT_HISTORY_PATH) -> List[Dict[str, Any]]:
    history = load_history(path)
    history.append(entry)
    trimmed = history[-MAX_HISTORY_ENTRIES:]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(trimmed, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(path)
    return trimmed


def compute_deltas(
    current_rows: List[Dict[str, Any]],
    previous_entry: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    if not previous_entry:
        return []
    prev_map: Dict[str, Dict[str, Any]] = {}
    for item in previous_entry.get("all_keywords", []):
        kw_key = str(item.get("keyword", "")).lower()
        if kw_key:
            prev_map[kw_key] = item

    deltas = []
    for row in current_rows:
        kw_key = row["keyword"].lower()
        prev = prev_map.get(kw_key)
        if not prev:
            continue
        diff_s = row["searches"] - int(prev.get("searches", 0))
        diff_c = row["competition"] - int(prev.get("competition", 0))
        if diff_s != 0 or diff_c != 0:
            deltas.append(
                {
                    "keyword": row["keyword"],
                    "searches": row["searches"],
                    "delta_searches": diff_s,
                    "competition": row["competition"],
                    "delta_competition": diff_c,
                }
            )
    deltas.sort(key=lambda d: abs(d["delta_searches"]), reverse=True)
    return deltas[:10]


# =============================================================================
# Markdown Report Generation (Vault + NotebookLM)
# =============================================================================


def format_daily_quota(quota: Any) -> str:
    """Format eRank daily keyword_tool quota cleanly from either live or legacy payload shapes."""
    if not isinstance(quota, dict):
        return "N/D"
    daily = quota.get("daily", quota) if isinstance(quota.get("daily"), dict) else quota
    kt = daily.get("keyword_tool") if isinstance(daily, dict) else None
    if isinstance(kt, dict) and "feature_quota" in kt:
        limit = int(kt.get("feature_quota") or 0)
        used = int(kt.get("current_usage") or 0)
        return f"{max(0, limit - used)} / {limit}"
    if isinstance(daily, dict) and ("remaining" in daily or "limit" in daily):
        return f"{daily.get('remaining', 'N/D')} / {daily.get('limit', 'N/D')}"
    return "N/D"


def render_markdown_report(run_data: Dict[str, Any]) -> str:
    generated_at = run_data["generated_at"]
    date_label = run_data["date_label"]
    country = run_data["country"]
    seeds = run_data["seed_keywords"]
    top_opps = run_data["top_opportunities"]
    seed_results = run_data["seed_results"]
    deltas = run_data.get("deltas", [])
    quota = run_data.get("quota") or {}
    errors = run_data.get("errors", [])

    quota_label = format_daily_quota(quota)

    lines = [
        "---",
        f'title: "Informe Automático eRank — {date_label}"',
        f"date: {date_label}",
        f"generated_at: {generated_at}",
        f"country: {country}",
        f"seed_keywords: {json.dumps(seeds, ensure_ascii=False)}",
        "tags: [etsy, erank, keywords, investigacion, informe-automatico]",
        "---",
        "",
        f"# Informe Automático eRank — Etsy Invitaciones ({date_label})",
        "",
        f"- **Fecha de captura:** {generated_at}",
        f"- **Mercado analizado:** {country}",
        f"- **Keywords semilla:** {', '.join(f'`{k}`' for k in seeds)}",
        f"- **Cuota diaria eRank restante:** {quota_label}",
        "",
        "## 1. Top Oportunidades (Alto Volumen / Competencia Manejable)",
        "",
        "| # | Keyword | Búsquedas Est. | Clics | CTR | Competencia Etsy | Ratio D/C | Score |",
        "| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]

    for idx, row in enumerate(top_opps[:15], start=1):
        ctr_str = f"{row['ctr']}%" if row["ctr"] else "N/D"
        lines.append(
            f"| {idx} | {row['keyword']} | {row['searches']:,} | {row['clicks']:,} "
            f"| {ctr_str} | {row['competition']:,} | {row['ratio']:.3f} | {row['score']:.2f} |"
        )

    if deltas:
        lines.extend(
            [
                "",
                "## 2. Cambios vs Informe Anterior (Tendencias)",
                "",
                "| Keyword | Búsquedas Actuales | Δ Búsquedas | Competencia | Δ Competencia |",
                "| :--- | :---: | :---: | :---: | :---: |",
            ]
        )
        for d in deltas:
            ds = f"{d['delta_searches']:+,}"
            dc = f"{d['delta_competition']:+,}"
            lines.append(f"| {d['keyword']} | {d['searches']:,} | {ds} | {d['competition']:,} | {dc} |")

    lines.extend(["", "## 3. Desglose por Keyword Semilla", ""])
    for seed_entry in seed_results:
        seed = seed_entry["seed"]
        rows = seed_entry["rows"]
        lines.append(f"### Semilla: `{seed}` ({len(rows)} relacionadas)")
        lines.append("")
        if not rows:
            lines.append("_Sin resultados devueltos para esta semilla._")
            lines.append("")
            continue
        lines.append("| Keyword | Búsquedas | Clics | CTR | Competencia | Ratio |")
        lines.append("| :--- | :---: | :---: | :---: | :---: | :---: |")
        for r in rows[:12]:
            ctr_str = f"{r['ctr']}%" if r["ctr"] else "N/D"
            lines.append(
                f"| {r['keyword']} | {r['searches']:,} | {r['clicks']:,} "
                f"| {ctr_str} | {r['competition']:,} | {r['ratio']:.3f} |"
            )
        lines.append("")

    if errors:
        lines.extend(["## Incidencias durante la captura", ""])
        for err in errors:
            lines.append(f"- {err}")
        lines.append("")

    return "\n".join(lines)


# =============================================================================
# Core Pipeline Execution
# =============================================================================


async def _fetch_seed_data(
    client: Any,
    seed: str,
    country: str,
    export_csv: bool,
    csv_dir: Path,
    date_label: str,
) -> Tuple[List[Dict[str, Any]], Optional[str], Optional[str]]:
    """Query eRank for a single seed keyword and optionally save CSV."""
    try:
        raw = await client.search_related_keywords(keyword=seed, country=country, per_page=50)
        items = raw.get("data", []) if isinstance(raw, dict) else []
        rows = [normalize_keyword_row(item) for item in items if item.get("keyword")]
        for r in rows:
            r["score"] = _opportunity_score(r)
            r["seed"] = seed

        csv_saved: Optional[str] = None
        if export_csv:
            csv_target = csv_dir / f"M04_erank_{_slugify_keyword(seed)}_{date_label}.csv"
            try:
                csv_saved = await client.export_related_searches(
                    keyword=seed,
                    country=country,
                    output_path=str(csv_target),
                )
            except Exception as csv_err:
                logger.warning("No se pudo exportar CSV para '%s': %s", seed, csv_err)
        return rows, csv_saved, None
    except Exception as exc:
        return [], None, f"Error consultando '{seed}': {exc}"


def _dedupe_and_rank_opportunities(all_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_kw: Dict[str, Dict[str, Any]] = {}
    for row in all_rows:
        key = row["keyword"].lower()
        existing = by_kw.get(key)
        if existing is None or row["score"] > existing["score"]:
            by_kw[key] = row

    ranked = sorted(by_kw.values(), key=lambda r: (r["score"], r["searches"]), reverse=True)
    return ranked


async def run_erank_report_pipeline(
    cfg: Optional[Dict[str, Any]] = None,
    *,
    client: Any = None,
    sync_notebooklm: Optional[bool] = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
    history_path: Path = DEFAULT_HISTORY_PATH,
    reports_dir: Path = DEFAULT_REPORTS_DIR,
    csv_dir: Path = DEFAULT_CSV_DIR,
) -> Dict[str, Any]:
    """Execute full eRank batch research, persist to Vault, and upload to NotebookLM."""
    from orion_tools.erank_client import ErankAuthError, ErankClient

    active_cfg = dict(cfg) if cfg is not None else load_schedule_config(config_path)
    tz = _get_tz(active_cfg)
    now = datetime.now(tz)
    date_label = now.strftime("%Y-%m-%d")
    stamp = now.strftime("%Y-%m-%d_%H%M")

    if client is None:
        client = ErankClient()

    country = str(active_cfg.get("country") or DEFAULT_COUNTRY)
    seeds = list(active_cfg.get("keywords") or DEFAULT_KEYWORDS)
    export_csv = bool(active_cfg.get("export_csv", True))
    do_nlm = bool(active_cfg.get("sync_notebooklm", True)) if sync_notebooklm is None else bool(sync_notebooklm)
    notebook_id = str(active_cfg.get("notebooklm_id") or notebooklm_bridge.DEFAULT_ETSY_NOTEBOOK_ID)

    seed_results: List[Dict[str, Any]] = []
    all_rows: List[Dict[str, Any]] = []
    csv_paths: List[str] = []
    errors: List[str] = []

    for idx, seed in enumerate(seeds):
        rows, csv_saved, err = await _fetch_seed_data(client, seed, country, export_csv, csv_dir, date_label)
        if err:
            if "401" in err or "403" in err or "sesión" in err.lower() or "cookie" in err.lower():
                raise ErankAuthError(err)
            errors.append(err)
        seed_results.append({"seed": seed, "rows": rows})
        all_rows.extend(rows)
        if csv_saved:
            csv_paths.append(csv_saved)
        if idx < len(seeds) - 1:
            await asyncio.sleep(0.4)

    quota: Dict[str, Any] = {}
    try:
        quota = await client.check_quota()
    except Exception as q_err:
        errors.append(f"No se pudo leer cuota eRank: {q_err}")

    ranked_opps = _dedupe_and_rank_opportunities(all_rows)
    prev_history = load_history(history_path)
    previous_entry = prev_history[-1] if prev_history else None
    deltas = compute_deltas(ranked_opps, previous_entry)

    run_data: Dict[str, Any] = {
        "generated_at": now.isoformat(),
        "date_label": date_label,
        "country": country,
        "seed_keywords": seeds,
        "top_opportunities": ranked_opps[:25],
        "all_keywords": ranked_opps[:80],
        "seed_results": seed_results,
        "deltas": deltas,
        "quota": quota,
        "csv_paths": csv_paths,
        "errors": errors,
    }

    markdown = render_markdown_report(run_data)
    reports_dir.mkdir(parents=True, exist_ok=True)
    report_path = reports_dir / f"erank_report_{stamp}.md"
    latest_path = reports_dir / "LATEST_REPORT.md"
    report_path.write_text(markdown, encoding="utf-8")
    latest_path.write_text(markdown, encoding="utf-8")

    nlm_sync: Dict[str, Any] = {"ok": False, "skipped": True}
    if do_nlm:
        title = f"eRank Informe Etsy {date_label} ({country})"
        nlm_sync = await notebooklm_bridge.add_source_file(
            report_path,
            notebook_id=notebook_id,
            title=title,
        )

    history_entry = {
        "generated_at": run_data["generated_at"],
        "date_label": date_label,
        "country": country,
        "seed_keywords": seeds,
        "report_path": str(report_path),
        "notebooklm_sync": nlm_sync,
        "top_opportunities": ranked_opps[:15],
        "all_keywords": ranked_opps[:60],
        "quota": quota,
    }
    append_history(history_entry, history_path)

    active_cfg["last_run_at"] = now.isoformat()
    active_cfg["last_report_path"] = str(report_path)
    if nlm_sync.get("ok") and nlm_sync.get("source_id"):
        active_cfg["last_notebooklm_source_id"] = nlm_sync["source_id"]
    save_schedule_config(active_cfg, config_path)

    run_data["report_path"] = str(report_path)
    run_data["latest_path"] = str(latest_path)
    run_data["markdown"] = markdown
    run_data["notebooklm_sync"] = nlm_sync
    return run_data


# =============================================================================
# Conversational Q&A Helper for Orion Tools
# =============================================================================


def get_latest_report_summary(
    keyword_filter: Optional[str] = None,
    include_history: bool = False,
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
    history_path: Path = DEFAULT_HISTORY_PATH,
    reports_dir: Path = DEFAULT_REPORTS_DIR,
) -> str:
    """Return formatted summary of the latest eRank report + schedule for Q&A."""
    cfg = load_schedule_config(config_path)
    history = load_history(history_path)
    latest_md = reports_dir / "LATEST_REPORT.md"

    header = [
        "### 📊 Estado eRank Reporter (Etsy Invitaciones)",
        f"- **Programación:** {describe_schedule(cfg)}",
        f"- **País:** {cfg.get('country', DEFAULT_COUNTRY)}",
        f"- **Keywords monitoreadas:** {', '.join(cfg.get('keywords', []))}",
        f"- **Última ejecución:** {cfg.get('last_run_at') or 'Nunca ejecutado'}",
        f"- **NotebookLM:** {notebooklm_bridge.notebook_url(cfg.get('notebooklm_id', notebooklm_bridge.DEFAULT_ETSY_NOTEBOOK_ID))}",
        "",
    ]

    if not history and not latest_md.is_file():
        header.append("ℹ️ Todavía no hay informes generados. Usa `/erank run` o pídeme ejecutar un informe ahora.")
        return "\n".join(header)

    if keyword_filter and history:
        q = keyword_filter.strip().lower()
        latest = history[-1]
        matched = [r for r in latest.get("all_keywords", []) if q in str(r.get("keyword", "")).lower()]
        header.append(
            f"#### Filtro por `{keyword_filter}` ({len(matched)} coincidencias en informe {latest.get('date_label')}):"
        )
        if not matched:
            header.append("_Sin coincidencias exactas en el último snapshot._")
        else:
            header.append("| Keyword | Búsquedas | Clics | CTR | Competencia | Ratio |")
            header.append("| :--- | :---: | :---: | :---: | :---: | :---: |")
            for r in matched[:15]:
                header.append(
                    f"| {r['keyword']} | {r['searches']:,} | {r['clicks']:,} "
                    f"| {r['ctr']}% | {r['competition']:,} | {r['ratio']:.3f} |"
                )
    elif latest_md.is_file():
        content = latest_md.read_text(encoding="utf-8")
        header.append(content[:3500])

    if include_history and len(history) > 1:
        header.extend(["", f"#### 📈 Histórico disponible ({len(history)} informes):"])
        for h in history[-5:]:
            top_kw = h["top_opportunities"][0]["keyword"] if h.get("top_opportunities") else "N/D"
            nlm_ok = "✅" if (h.get("notebooklm_sync") or {}).get("ok") else "⚠️"
            header.append(f"- `{h.get('date_label')}` ({h.get('country')}): Top `{top_kw}` · NotebookLM {nlm_ok}")

    return "\n".join(header)
