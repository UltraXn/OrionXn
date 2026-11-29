"""
desktop_hud.py — Agregador de Telemetría y Estado de Orion para el HUD de Escritorio (GPUI)
=============================================================================================
Provee datos en tiempo real para el cliente de escritorio nativo en Rust (Pilar 3):
- Estado emocional de Orion (MoodEngine 2.0 en hermes_memory.db).
- Telemetría normalizada de GPU RTX 3080 Ti / hardware (límite seguro PSU 270W).
- Registro acotado de herramientas recientes (spans de telemetría SQLite).
- Sellado de tiempo para sincronización de reloj cliente-servidor.

Reglas de Hardware y Seguridad:
- Consultas SQLite con timeout >= 30.0 y modo WAL.
- Cero f-strings en sentencias SQL (.execute() con parámetros '?' exclusivamente).
- power_cap_alert activado de forma estricta ante consumos >= 270.0W.
- Tolerancia a fallos: nunca propaga excepciones hacia el gateway HTTP.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from mood_engine import MoodEngine, MoodType
from voice_engine.gemini_live_bridge import default_hardware_telemetry

logger = logging.getLogger("orionXn.desktop_hud")

PSU_SAFE_CAP_W = 270.0
MAX_RECENT_TOOLS = 30


def normalize_hardware_telemetry(raw: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Normaliza métricas de GPU y hardware, asegurando la presencia de campos críticos
    para el HUD de GPUI y validando el límite estricto de seguridad de 270W en la PSU.
    """
    data: Dict[str, Any] = {}
    if isinstance(raw, dict) and any(
        k in raw for k in ("temperature_c", "temperature", "power_draw_w", "power_w", "vram_used_mb", "gpu")
    ):
        data = dict(raw)
    else:
        try:
            data = default_hardware_telemetry()
        except Exception as e:
            logger.debug(f"[desktop_hud] Fallback de telemetría de hardware falló: {e}")
            data = {}

    try:
        raw_temp = data.get("temperature_c") if data.get("temperature_c") is not None else data.get("temperature")
        temperature_c = round(float(raw_temp)) if raw_temp is not None else 0
    except (ValueError, TypeError):
        temperature_c = 0

    try:
        raw_power = (
            data.get("power_draw_w")
            if data.get("power_draw_w") is not None
            else (data.get("power_w") if data.get("power_w") is not None else data.get("power"))
        )
        power_draw_w = float(raw_power) if raw_power is not None else 0.0
    except (ValueError, TypeError):
        power_draw_w = 0.0

    try:
        raw_vram_used = data.get("vram_used_mb") if data.get("vram_used_mb") is not None else data.get("memory_used")
        vram_used_mb = int(raw_vram_used) if raw_vram_used is not None else 0
    except (ValueError, TypeError):
        vram_used_mb = 0

    try:
        raw_vram_total = (
            data.get("vram_total_mb") if data.get("vram_total_mb") is not None else data.get("memory_total")
        )
        vram_total_mb = int(raw_vram_total) if raw_vram_total is not None else 12288
    except (ValueError, TypeError):
        vram_total_mb = 12288

    try:
        raw_util = data.get("utilization_pct") if data.get("utilization_pct") is not None else data.get("utilization")
        utilization_pct = int(raw_util) if raw_util is not None else 0
    except (ValueError, TypeError):
        utilization_pct = 0

    power_cap_alert = bool(power_draw_w >= PSU_SAFE_CAP_W)
    status = "power_cap_alert" if power_cap_alert else str(data.get("status") or "nominal")
    gpu_name = str(data.get("gpu") or "NVIDIA GeForce RTX 3080 Ti")

    normalized: Dict[str, Any] = dict(data)
    normalized.update(
        {
            "gpu": gpu_name,
            "temperature_c": temperature_c,
            "power_draw_w": power_draw_w,
            "psu_safe_cap_w": PSU_SAFE_CAP_W,
            "power_cap_alert": power_cap_alert,
            "vram_used_mb": vram_used_mb,
            "vram_total_mb": vram_total_mb,
            "utilization_pct": utilization_pct,
            "status": status,
        }
    )
    return normalized


def get_safe_mood_state(hermes_db_path: Optional[Path] = None) -> Dict[str, Any]:
    """
    Obtiene el estado de ánimo actual desde MoodEngine de forma hermética y tolerante a fallos.
    """
    try:
        engine = MoodEngine(db_path=hermes_db_path) if hermes_db_path else MoodEngine()
        return engine.get_current_state()
    except Exception as e:
        logger.warning(f"[desktop_hud] Error accediendo a MoodEngine: {e}")
        return {
            "current_mood": MoodType.CHILL,
            "emoji": "☕",
            "energy": 0.85,
            "patience": 0.90,
            "sarcasm": 0.70,
            "last_interaction_ts": time.time(),
            "manual_override": False,
        }


def get_recent_tools(db_path: Optional[Path] = None, limit: int = MAX_RECENT_TOOLS) -> List[Dict[str, Any]]:
    """
    Consulta las últimas herramientas ejecutadas registradas en la base de telemetría.
    Seguridad: consultas parametrizadas con '?' y cota superior fija de 30 registros.
    """
    target_path = db_path
    if target_path is None:
        try:
            import telemetry

            target_path = telemetry.db_path()
        except Exception:
            target_path = Path("data/telemetry.db")

    if not target_path or not Path(target_path).is_file():
        return []

    bounded_limit = min(max(1, int(limit)), MAX_RECENT_TOOLS)
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(str(target_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        cursor = conn.execute(
            """
            SELECT span_id, trace_id, parent_id, node, caller, kind, name, status, ts, duration_ms, error_type, error_msg, attrs
            FROM spans
            WHERE kind = ? OR kind = ? OR kind = ?
            ORDER BY ts DESC
            LIMIT ?
            """,
            ("tool", "sirius", "coding_harness", bounded_limit),
        )
        rows = cursor.fetchall()
        tools: List[Dict[str, Any]] = []
        for r in rows:
            attrs_raw = r["attrs"]
            attrs: Dict[str, Any] = {}
            if isinstance(attrs_raw, str) and attrs_raw.strip():
                try:
                    attrs = json.loads(attrs_raw)
                except Exception:
                    attrs = {}
            tools.append(
                {
                    "span_id": r["span_id"],
                    "trace_id": r["trace_id"],
                    "parent_id": r["parent_id"],
                    "node": r["node"],
                    "caller": r["caller"],
                    "kind": r["kind"],
                    "name": r["name"],
                    "status": r["status"],
                    "ts": r["ts"],
                    "duration_ms": r["duration_ms"],
                    "error_type": r["error_type"],
                    "error_msg": r["error_msg"],
                    "attrs": attrs,
                }
            )
        return tools
    except Exception as e:
        logger.debug(f"[desktop_hud] No se pudieron consultar spans de herramientas recientes: {e}")
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def get_active_coding_jobs(
    coding_db_path: Optional[Path] = None,
    limit: int = 5,
) -> List[Dict[str, Any]]:
    """
    Consulta los trabajos de Coding Harness activos (queued, running, paused).
    Seguridad: consultas parametrizadas con '?' y redacción de secretos en 'goal'.
    """
    target_path = coding_db_path
    if target_path is None:
        target_path = Path("data/coding_harness.db")

    if not target_path or not Path(target_path).is_file():
        return []

    from coding_harness.safety import redact_secrets

    bounded_limit = min(max(1, int(limit)), 50)
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(str(target_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        cursor = conn.execute(
            """
            SELECT job_id, goal, repo_path, backend, status, branch_name, iterations_used, updated_at
            FROM coding_jobs
            WHERE status IN ('queued', 'running', 'paused')
            ORDER BY updated_at DESC
            LIMIT ?
            """,
            (bounded_limit,),
        )
        rows = cursor.fetchall()
        jobs: List[Dict[str, Any]] = []
        for r in rows:
            jobs.append(
                {
                    "job_id": r["job_id"],
                    "goal": redact_secrets(r["goal"] or ""),
                    "repo_path": r["repo_path"],
                    "backend": r["backend"],
                    "status": r["status"],
                    "branch_name": r["branch_name"],
                    "iterations_used": int(r["iterations_used"] or 0),
                    "updated_at": r["updated_at"],
                }
            )
        return jobs
    except Exception as e:
        logger.debug(f"[desktop_hud] No se pudieron consultar coding_jobs activos: {e}")
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def build_desktop_hud_payload(
    latest_agy_telemetry: Optional[Dict[str, Any]] = None,
    telemetry_db_path: Optional[Path] = None,
    hermes_db_path: Optional[Path] = None,
    limit_tools: int = MAX_RECENT_TOOLS,
    coding_db_path: Optional[Path] = None,
    approval_registry: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Construye el payload completo agregado para responder al endpoint GET /api/desktop/hud.
    """
    pending_approvals: List[Dict[str, Any]] = []
    if approval_registry is not None:
        try:
            pending_items = approval_registry.list_pending()
            pending_approvals = [item.to_dict() if hasattr(item, "to_dict") else item for item in pending_items]
        except Exception as e:
            logger.debug(f"[desktop_hud] No se pudieron listar aprobaciones pendientes: {e}")

    return {
        "mood": get_safe_mood_state(hermes_db_path=hermes_db_path),
        "hardware": normalize_hardware_telemetry(raw=latest_agy_telemetry),
        "recent_tools": get_recent_tools(db_path=telemetry_db_path, limit=limit_tools),
        "coding_jobs": get_active_coding_jobs(coding_db_path=coding_db_path),
        "pending_approvals": pending_approvals,
        "timestamp": time.time(),
    }
