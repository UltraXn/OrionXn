#!/usr/bin/env python3
"""
Custom Skill: ffmpeg_suite
Wrapper agéntico para las herramientas y scripts de ffmpeg-skill
(probe, cut, join, silence, loudness, audio, caption, fit, color, check, export, scenes).
"""

import json
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any, List, Optional


def _resolve_scripts_dir() -> Optional[Path]:
    """Localiza el directorio de scripts de ffmpeg-skill en OCI o entorno local."""
    candidates = [
        Path("/app/ffmpeg-skill/scripts"),
        Path("/opt/orionxn/ffmpeg-skill/scripts"),
        Path(__file__).resolve().parent.parent.parent / "ffmpeg-skill" / "scripts",
        Path("F:/ffmpeg-skill/scripts"),
        Path("F:\\ffmpeg-skill\\scripts"),
    ]
    for cand in candidates:
        if cand.is_dir() and (cand / "probe.py").is_file():
            return cand
    return None


def execute(
    action: str,
    input_path: str,
    output_path: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    transition: Optional[str] = None,
    target_lufs: Optional[float] = None,
    aspect_ratio: Optional[str] = None,
    accurate: bool = False,
    extra_args: Optional[str] = None,
    **kwargs: Any,
) -> str:
    """
    Ejecuta una operación audiovisual mediante la suite de scripts de ffmpeg-skill.
    """
    scripts_dir = _resolve_scripts_dir()
    if not scripts_dir:
        return "❌ Error: Directorio de scripts 'ffmpeg-skill/scripts' no encontrado en el sistema."

    act = action.strip().lower()
    script_file = scripts_dir / f"{act}.py"
    if not script_file.is_file():
        valid_actions = [
            "probe",
            "cut",
            "join",
            "silence",
            "loudness",
            "audio",
            "caption",
            "fit",
            "color",
            "check",
            "export",
            "scenes",
        ]
        return f"❌ Acción '{action}' no válida. Opciones disponibles: {', '.join(valid_actions)}"

    # Parsear input_path(s)
    if not input_path or not input_path.strip():
        return "❌ Error: El parámetro 'input_path' es obligatorio."

    inputs = [p.strip() for p in input_path.split(",") if p.strip()] if "," in input_path else [input_path.strip()]

    # Construir comando CLI
    cmd: List[str] = [sys.executable, str(script_file)]

    if act == "probe":
        cmd.extend(inputs)
        cmd.append("--json")

    elif act == "cut":
        cmd.append(inputs[0])
        if start:
            cmd.extend(["--start", str(start)])
        if end:
            cmd.extend(["--end", str(end)])
        if accurate:
            cmd.append("--accurate")
        if output_path:
            cmd.extend(["-o", output_path])
        cmd.append("--json")

    elif act == "join":
        cmd.extend(inputs)
        if transition:
            cmd.extend(["--transition", str(transition)])
        if output_path:
            cmd.extend(["-o", output_path])
        cmd.append("--json")

    elif act == "silence":
        cmd.append(inputs[0])
        if output_path:
            cmd.extend(["--cut", "-o", output_path])
        cmd.append("--json")

    elif act == "loudness":
        cmd.append(inputs[0])
        if target_lufs is not None:
            cmd.extend(["--target", str(target_lufs)])
        if output_path:
            cmd.extend(["-o", output_path])
        cmd.append("--json")

    elif act == "fit":
        cmd.append(inputs[0])
        if aspect_ratio:
            cmd.extend(["--aspect", str(aspect_ratio)])
        if output_path:
            cmd.extend(["-o", output_path])
        cmd.append("--json")

    elif act in ("audio", "caption", "color", "export"):
        cmd.append(inputs[0])
        if output_path:
            cmd.extend(["-o", output_path])
        cmd.append("--json")

    elif act in ("check", "scenes"):
        cmd.append(inputs[0])
        cmd.append("--json")

    # Agregar argumentos adicionales si fueron provistos
    if extra_args:
        try:
            extra_tokens = shlex.split(extra_args)
            cmd.extend(extra_tokens)
        except Exception as pe:
            return f"❌ Error parseando 'extra_args': {pe}"

    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=300,
            cwd=str(scripts_dir),
        )

        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()

        if proc.returncode != 0:
            err_msg = stderr or stdout or f"Código de salida: {proc.returncode}"
            return f"❌ Fallo al ejecutar ffmpeg_suite ({act}):\n```\n{err_msg[:1500]}\n```"

        # Intentar parsear salida JSON para presentación amigable
        if stdout:
            try:
                parsed = json.loads(stdout)
                pretty = json.dumps(parsed, indent=2, ensure_ascii=False)
                return f"🎬 **[FFmpeg Suite • {act.upper()}]**\n```json\n{pretty}\n```"
            except Exception:
                return f"🎬 **[FFmpeg Suite • {act.upper()}]**\n{stdout}"

        if stderr:
            return f"🎬 **[FFmpeg Suite • {act.upper()}]**\n{stderr}"

        return f"✅ Operación '{act}' completada exitosamente."

    except subprocess.TimeoutExpired:
        return f"⏱️ Timeout: La operación '{act}' excedió el límite de 300 segundos."
    except Exception as e:
        return f"❌ Excepción ejecutando ffmpeg_suite ({act}): {e!s}"
