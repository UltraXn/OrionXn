#!/usr/bin/env python3
"""
Custom Skill: clipper_pipeline
Wrapper agéntico para la producción de clips 9:16 verticales en Orion.
"""

import os
import sys
from pathlib import Path
from typing import Any, Optional

# Asegurar que el root de orionXn esté en el sys.path
BASE_DIR = Path(__file__).resolve().parent.parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

try:
    from scripts.clipper_pipeline import process_clip
except ImportError:
    # Fallback si se ejecuta desde otra estructura
    import importlib.util

    pipeline_path = BASE_DIR / "scripts" / "clipper_pipeline.py"
    if pipeline_path.is_file():
        spec = importlib.util.spec_from_file_location("clipper_pipeline", str(pipeline_path))
        clipper_pipeline = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(clipper_pipeline)
        process_clip = clipper_pipeline.process_clip
    else:
        process_clip = None


def execute(
    url: str,
    start: str,
    end: str,
    title: Optional[str] = None,
    subtitle: Optional[str] = None,
    style: str = "blur_fit",
    remove_silence: bool = False,
    **kwargs: Any,
) -> str:
    """
    Ejecuta el pipeline de creación de clips verticales 9:16 y retorna un reporte formateado.
    """
    if not process_clip:
        return "❌ Error: Módulo 'scripts/clipper_pipeline.py' no disponible en el entorno."

    if not url or not start or not end:
        return "❌ Error: 'url', 'start' y 'end' son parámetros obligatorios."

    output_dir = "/tmp/orion_clips"
    try:
        os.makedirs(output_dir, exist_ok=True)
    except Exception:
        output_dir = "./output_clips"
        os.makedirs(output_dir, exist_ok=True)

    result = process_clip(
        url=url.strip(),
        start=str(start).strip(),
        end=str(end).strip(),
        output_dir=output_dir,
        title=title.strip() if title else None,
        subtitle=subtitle.strip() if subtitle else None,
        style=style if style in ["blur_fit", "crop"] else "blur_fit",
        remove_silence=bool(remove_silence),
        cleanup_temp=True,
    )

    if result.get("status") != "success":
        err_step = result.get("step", "desconocido")
        err_msg = result.get("message", "Error sin detalle")
        return f"❌ Fallo al generar clip en paso '{err_step}':\n```\n{err_msg[:800]}\n```"

    video_path = result.get("video_path")
    duration = result.get("duration_sec", 0.0)
    size_mb = result.get("size_mb", 0.0)
    viral = result.get("viral_meta", {})
    hooks = viral.get("suggested_hooks", [""])
    hashtags = viral.get("hashtags", "")

    report = (
        f"🎬 **[Orion Clipper • Video 9:16 Generado con Éxito]**\n"
        f"• **Archivo final:** `{video_path}`\n"
        f"• **Duración:** `{duration}s` | **Tamaño:** `{size_mb} MB`\n"
        f"• **Formato:** `1080x1920 (9:16 Vertical)` | **Estilo:** `{result.get('style')}`\n"
        f"• **Masterización Audio:** `EBU R128 (-14 LUFS)`\n"
        f"• **Armadura:** `Sony ILME-FX3 Cinema Line + C2PA Purged`\n\n"
        f"💡 **Hook sugerido:**\n_{hooks[0]}_\n\n"
        f"🏷️ **Hashtags optimizados (Clipeamos / TikTok):**\n`{hashtags}`\n\n"
        f"✅ *Listo para ser despachado o publicado directamente en campañas de clipeo.*"
    )

    return report
