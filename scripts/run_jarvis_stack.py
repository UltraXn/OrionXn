#!/usr/bin/env python3
"""
scripts/run_jarvis_stack.py — Lanzador y Verificador del Stack Unificado de OrionXn
===================================================================================
Coordina los puertos locales y el arranque de los 3 componentes del Hito V0:
  1. API Gateway / HUD Hub (HTTP :5050) -> orion_bot.py / cogs/api.py
  2. Voice Gateway (WebSocket :8765)   -> voice_gateway.py
  3. Cliente Nativo de Escritorio       -> clients/orion-gpui/target/debug/orion-app.exe

Uso:
  python scripts/run_jarvis_stack.py --status      # Inspecciona puertos y procesos activos
  python scripts/run_jarvis_stack.py --voice       # Inicia únicamente voice_gateway.py
  python scripts/run_jarvis_stack.py --bot         # Inicia únicamente orion_bot.py
  python scripts/run_jarvis_stack.py --hud         # Inicia únicamente el binario GPUI
  python scripts/run_jarvis_stack.py --all         # Inicia el stack completo supervisado
"""

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_API_PORT = 5050
DEFAULT_VOICE_PORT = 8765

GPUI_EXE_PATH = REPO_ROOT / "clients" / "orion-gpui" / "target" / "debug" / "orion-app.exe"
GPUI_RELEASE_EXE = REPO_ROOT / "clients" / "orion-gpui" / "target" / "release" / "orion-app.exe"


def is_port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """Verifica si un puerto TCP está abierto y aceptando conexiones."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def get_pid_listening_on_port(port: int) -> Optional[int]:
    """Obtiene el PID del proceso que escucha en un puerto en Windows."""
    if sys.platform != "win32":
        return None
    try:
        output = subprocess.check_output(
            ["netstat", "-ano", "-p", "tcp"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        for line in output.splitlines():
            parts = line.strip().split()
            if len(parts) >= 5 and parts[3] == "LISTENING":
                local_addr = parts[1]
                if local_addr.endswith(f":{port}"):
                    return int(parts[4])
    except Exception:
        pass
    return None


def get_process_name(pid: int) -> str:
    """Obtiene el nombre del ejecutable a partir de su PID en Windows."""
    if sys.platform != "win32":
        return "Unknown"
    try:
        output = subprocess.check_output(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        first_line = output.strip().splitlines()[0]
        name = first_line.split(",")[0].strip('"')
        return name
    except Exception:
        return "Unknown"


def print_status() -> Dict[str, bool]:
    """Reporta el estado de puertos y binarios de OrionXn."""
    print("=" * 60)
    print("🧭 OrionXn — Estado de Puertos y Servicios Locales")
    print("=" * 60)

    api_active = is_port_in_use(DEFAULT_API_PORT)
    voice_active = is_port_in_use(DEFAULT_VOICE_PORT)

    api_pid = get_pid_listening_on_port(DEFAULT_API_PORT) if api_active else None
    voice_pid = get_pid_listening_on_port(DEFAULT_VOICE_PORT) if voice_active else None

    api_name = get_process_name(api_pid) if api_pid else "-"
    voice_name = get_process_name(voice_pid) if voice_pid else "-"

    print(f"  * API Hub (:5050):    {'ACTIVO' if api_active else 'LIBRE'} (PID: {api_pid or '-'}, Proceso: {api_name})")
    print(
        f"  * Voice (:8765):      {'ACTIVO' if voice_active else 'LIBRE'} "
        f"(PID: {voice_pid or '-'}, Proceso: {voice_name})"
    )

    exe = resolve_gpui_executable()
    gpui_exists = exe is not None
    gpui_target = exe if exe else GPUI_EXE_PATH
    print(f"  * Binario orion-app:  {'LISTO' if gpui_exists else 'NO ENCONTRADO'} ({gpui_target})")
    print("=" * 60)

    return {
        "api": api_active,
        "voice": voice_active,
        "gpui": gpui_exists,
    }


def launch_process(cmd: List[str], env: Optional[Dict[str, str]] = None) -> subprocess.Popen:
    """Inicia un subproceso hijo en una nueva sesión de consola."""
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)

    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP

    return subprocess.Popen(
        cmd,
        cwd=str(REPO_ROOT),
        env=merged_env,
        creationflags=creationflags,
    )


def terminate_process(proc: subprocess.Popen) -> None:
    """Termina un proceso hijo de forma segura."""
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.call(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            proc.terminate()
            proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def resolve_python_executable() -> str:
    """Localiza el interprete Python del virtualenv local si existe."""
    venv_py = REPO_ROOT / ".venv" / "Scripts" / "python.exe"
    if venv_py.exists():
        return str(venv_py)
    venv_posix = REPO_ROOT / ".venv" / "bin" / "python"
    if venv_posix.exists():
        return str(venv_posix)
    return sys.executable


def resolve_gpui_executable() -> Optional[Path]:
    """Localiza el binario ejecutable de GPUI en CARGO_TARGET_DIR o debug/release."""
    # 1. Variable de entorno CARGO_TARGET_DIR si está definida
    target_env = os.environ.get("CARGO_TARGET_DIR")
    if target_env:
        td = Path(target_env)
        for sub in ["release", "debug"]:
            candidate = td / sub / "orion-app.exe"
            if candidate.exists():
                return candidate

    # 2. Directorio local clients/orion-gpui/target
    for sub in ["release", "debug"]:
        candidate = REPO_ROOT / "clients" / "orion-gpui" / "target" / sub / "orion-app.exe"
        if candidate.exists():
            return candidate

    # 3. Directorio de target global configurado en el sistema (ej. F:\cargo_target)
    for fallback_root in [Path("F:/cargo_target"), Path("C:/cargo_target")]:
        for sub in ["release", "debug"]:
            candidate = fallback_root / sub / "orion-app.exe"
            if candidate.exists():
                return candidate

    return None


def run_stack(run_bot: bool, run_voice: bool, run_hud: bool) -> int:
    """Ejecuta los procesos solicitados de forma coordinada."""
    procs: List[Tuple[str, subprocess.Popen]] = []

    def signal_handler(signum, frame):
        print("\n🛑 Señal de interrupción recibida. Deteniendo servicios...")
        for name, p in procs:
            print(f"   Deteniendo {name} (PID: {p.pid})...")
            terminate_process(p)
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        if run_voice:
            if is_port_in_use(DEFAULT_VOICE_PORT):
                pid = get_pid_listening_on_port(DEFAULT_VOICE_PORT)
                print(
                    f"⚠️ El puerto {DEFAULT_VOICE_PORT} ya está ocupado por PID {pid}. Omitiendo arranque de voice_gateway.py."
                )
            else:
                py_bin = resolve_python_executable()
                print(f"🚀 Iniciando voice_gateway.py (: {DEFAULT_VOICE_PORT}) con {py_bin}...")
                p = launch_process([py_bin, str(REPO_ROOT / "voice_gateway.py")])
                procs.append(("VoiceGateway", p))
                time.sleep(1.0)

        if run_bot:
            if is_port_in_use(DEFAULT_API_PORT):
                pid = get_pid_listening_on_port(DEFAULT_API_PORT)
                print(
                    f"⚠️ El puerto {DEFAULT_API_PORT} ya está ocupado por PID {pid}. Omitiendo arranque de orion_bot.py."
                )
            else:
                py_bin = resolve_python_executable()
                print(f"🚀 Iniciando orion_bot.py (: {DEFAULT_API_PORT}) con {py_bin}...")
                p = launch_process([py_bin, str(REPO_ROOT / "orion_bot.py")])
                procs.append(("OrionBot", p))
                time.sleep(1.5)

        if run_hud:
            exe = resolve_gpui_executable()
            if not exe:
                print("❌ No se encontró el binario orion-app.exe. Ejecuta 'cargo build -p orion-app' primero.")
            else:
                print(f"🚀 Iniciando orion-app ({exe})...")
                p = launch_process([str(exe)])
                procs.append(("OrionHUD", p))

        if not procs:
            print("ℹ️ No se iniciaron nuevos procesos.")
            return 0

        print(f"\n✅ Stack activo ({len(procs)} procesos supervisados). Presiona Ctrl+C para finalizar.\n")
        while True:
            for name, p in procs:
                ret = p.poll()
                if ret is not None:
                    print(f"⚠️ Proceso {name} terminó con código {ret}.")
            time.sleep(1.0)

    except KeyboardInterrupt:
        signal_handler(signal.SIGINT, None)

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Lanzador y verificador del stack OrionXn")
    parser.add_argument("--status", action="store_true", help="Reporta estado de puertos y binarios")
    parser.add_argument("--all", action="store_true", help="Inicia bot, gateway de voz y cliente HUD")
    parser.add_argument("--bot", action="store_true", help="Inicia únicamente orion_bot.py")
    parser.add_argument("--voice", action="store_true", help="Inicia únicamente voice_gateway.py")
    parser.add_argument("--hud", action="store_true", help="Inicia únicamente el cliente GPUI")

    args = parser.parse_args()

    if args.status or (not args.all and not args.bot and not args.voice and not args.hud):
        print_status()
        return 0

    return run_stack(
        run_bot=args.all or args.bot,
        run_voice=args.all or args.voice,
        run_hud=args.all or args.hud,
    )


if __name__ == "__main__":
    sys.exit(main())
