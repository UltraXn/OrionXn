#!/usr/bin/env python3
"""
🚀 ORION LINT ORCHESTRATOR — Unified Quality & AST Inspection Suite
Ejecuta la batería integral de análisis estático para OrionXn:
  1. ⚡ Ruff Check (Linteo de sintaxis, seguridad, simplificación y buenas prácticas)
  2. 🎨 Ruff Format (Consistencia de estilo de código)
  3. ⚖️ Judgment Day (Auditoría AST aislada de 3 lentes: SecLens, HardwareLens, IntegrityLens)
  4. 🧩 Mypy (Chequeo estático de tipos en modo --strict)

Uso:
  python scripts/lint.py                # Revisa diff local rápido (< 1 seg)
  python scripts/lint.py --fix          # Auto-corrige imports y formato en archivos modificados
  python scripts/lint.py --all          # Escanea todo el repositorio
  python scripts/lint.py --all --fix    # Auto-corrige todo el repositorio
  python scripts/lint.py --strict       # Ejecuta además chequeo de tipos con Mypy
"""

import argparse
import subprocess
import sys
from pathlib import Path

# Configurar salida UTF-8 en terminales Windows
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

REPO_ROOT = Path(__file__).resolve().parent.parent


def run_command(cmd: list[str], check: bool = False) -> subprocess.CompletedProcess:
    """Ejecuta un comando en el directorio raíz del repositorio."""
    return subprocess.run(cmd, cwd=REPO_ROOT, check=check)


def get_git_diff_files() -> list[str]:
    """Obtiene los archivos modificados o en staging respecto a Git."""
    try:
        # Archivos modificados o staged
        res = subprocess.run(
            ["git", "status", "--porcelain"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        )
        files = []
        for line in res.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            # Por ejemplo: 'M  orion_bot.py' o '?? scripts/lint.py'
            parts = line.split(maxsplit=1)
            if len(parts) == 2:
                _status, rel_path = parts
                rel_path = rel_path.strip('"').strip("'")
                p = REPO_ROOT / rel_path
                if p.is_file() and p.suffix == ".py":
                    # Excluir Vault, backups y cachés
                    p_str = str(rel_path).replace("\\", "/")
                    if not any(x in p_str for x in ["Vault/", ".claude_tmp", "backups_brain", "__pycache__"]):
                        files.append(rel_path)
        return sorted(set(files))
    except Exception:
        return []


def main():
    parser = argparse.ArgumentParser(description="Orion Unified Lint Orchestrator")
    parser.add_argument("--fix", action="store_true", help="Aplica auto-corrección segura con Ruff")
    parser.add_argument(
        "--all", action="store_true", help="Escanea todo el repositorio en lugar de solo archivos modificados"
    )
    parser.add_argument("--strict", action="store_true", help="Incluye chequeo estricto con Mypy")
    parser.add_argument(
        "--sonar", action="store_true", help="Ejecuta análisis con SonarQube CLI si el servidor está online"
    )
    args = parser.parse_args()

    print("=" * 70)
    print("🚀 ORION LINT ORCHESTRATOR — Fast Quality & Safety Suite")
    print("=" * 70)

    target_files = []
    if not args.all:
        target_files = get_git_diff_files()
        if not target_files:
            print("ℹ️ No hay archivos Python modificados en el diff local de Git.")
            print("  (Ejecuta con --all para auditar el repositorio completo).")
            # Dejamos que corra Judgment Day sobre default si corresponde
        else:
            print(f"🎯 Auditando {len(target_files)} archivo(s) modificado(s) en diff:")
            for f in target_files:
                print(f"   • {f}")

    overall_success = True

    # 1. RUFF CHECK
    print("\n[1/3] 🔍 Ejecutando Ruff Check...")
    ruff_cmd = ["uv", "run", "ruff", "check"]
    if args.fix:
        ruff_cmd.append("--fix")

    if not args.all and target_files:
        ruff_cmd.extend(target_files)
    elif not args.all and not target_files:
        ruff_cmd.append("scripts/lint.py")  # fallback mínimo si no hay diff

    res_ruff = run_command(ruff_cmd)
    if res_ruff.returncode != 0:
        print("⚠️  Ruff detectó observaciones.")
        overall_success = False
    else:
        print("✅ Ruff Check completado sin errores.")

    # 2. RUFF FORMAT CHECK
    print("\n[2/3] 🎨 Verificando formato con Ruff...")
    if args.fix:
        fmt_cmd = ["uv", "run", "ruff", "format"]
        if not args.all and target_files:
            fmt_cmd.extend(target_files)
        res_fmt = run_command(fmt_cmd)
    else:
        fmt_cmd = ["uv", "run", "ruff", "format", "--check"]
        if not args.all and target_files:
            fmt_cmd.extend(target_files)
        res_fmt = run_command(fmt_cmd)

    if res_fmt.returncode != 0:
        print("⚠️  Divergencia de formato detectada (ejecuta con --fix para reparar).")
        overall_success = False
    else:
        print("✅ Formato verificado correctamente.")

    # 3. JUDGMENT DAY (3-LENS AST AUDIT)
    print("\n[3/3] ⚖️ Ejecutando Judgment Day (3-Lens AST Audit)...")
    jd_cmd = ["uv", "run", "python", "scripts/judgment_day.py"]
    if args.all:
        jd_cmd.append("--all")
    else:
        jd_cmd.append("--diff")
    if args.strict:
        jd_cmd.append("--strict")

    res_jd = run_command(jd_cmd)
    if res_jd.returncode != 0:
        print("❌ Judgment Day rechazó la auditoría pre-vuelo.")
        overall_success = False
    else:
        print("✅ Judgment Day aprobado.")

    # 4. MYPY (OPCIONAL O MODO STRICT)
    if args.strict:
        print("\n[EXTRA] 🧩 Ejecutando Mypy Type Checking...")
        mypy_targets = target_files if (not args.all and target_files) else ["tools.py", "inference.py"]
        res_mypy = run_command(["uv", "run", "mypy", *mypy_targets])
        if res_mypy.returncode != 0:
            print("⚠️  Mypy encontró inconsistencias de tipo.")
            overall_success = False
        else:
            print("✅ Mypy completado con éxito.")

    # 5. SONARQUBE (OPCIONAL VIA --sonar)
    if args.sonar:
        print("\n[EXTRA] 📡 Verificando conexión con SonarQube Server...")
        import urllib.request

        sonar_alive = False
        try:
            with urllib.request.urlopen("http://127.0.0.1:9000/api/system/status", timeout=2) as resp:
                if resp.status == 200:
                    sonar_alive = True
        except Exception:
            sonar_alive = False

        if sonar_alive:
            print("🚀 SonarQube Server online. Iniciando sonar analyze...")
            res_sonar = run_command(["sonar", "analyze"])
            if res_sonar.returncode != 0:
                print("⚠️  SonarQube detectó observaciones.")
            else:
                print("✅ SonarQube análisis completado.")
        else:
            print("ℹ️  SonarQube Server (http://127.0.0.1:9000) no responde.")
            print("    Para usarlo, inicia el contenedor Docker de SonarQube.")

    print("\n" + "=" * 70)
    if overall_success:
        print("🏆 RESULTADO: Todos los linters y auditorías pasaron con éxito ✅")
        print("=" * 70)
        sys.exit(0)
    else:
        print("⚠️ RESULTADO: Se encontraron observaciones que requieren revisión.")
        print("=" * 70)
        sys.exit(1)


if __name__ == "__main__":
    main()
