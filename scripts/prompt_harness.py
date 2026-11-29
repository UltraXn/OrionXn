#!/usr/bin/env python3
"""
Prompt Harness & Enforcement CLI (2026)
----------------------------------------
Zero-friction, high-fidelity prompt engineering scaffolder for developers.
Generates hardened RCOF prompts with automated context harvesting (git status, clipboard)
and copies the result directly to the Windows clipboard (clip.exe / Set-Clipboard).

Usage:
  Interactive mode:
    python scripts/prompt_harness.py
    pgen

  Quick one-liner expansion:
    python scripts/prompt_harness.py "crear endpoint para pagos con stripe webhook"
    python scripts/prompt_harness.py -t bugfix "error 401 en refresh token" -f "auth/jwt.py"
    python scripts/prompt_harness.py -t cv "migré 4 servidores dedicados en portalesdenegocios"
"""

import argparse
import subprocess
import sys
from typing import List, Optional

# Ensure UTF-8 output on Windows terminal
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ANSI Color codes for aesthetic terminal UI
CYAN = "\033[96m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
MAGENTA = "\033[95m"
BOLD = "\033[1m"
RESET = "\033[0m"
DIM = "\033[2m"


def _try_clipboard_tool(tool: List[str], text_bytes: bytes) -> bool:
    try:
        proc = subprocess.run(tool, input=text_bytes, check=True)
        return proc.returncode == 0
    except Exception:
        return False


def copy_to_clipboard(text: str) -> bool:
    """Copies text to the Windows or OS clipboard cleanly preserving UTF-8."""
    if sys.platform == "win32":
        try:
            # Use PowerShell with UTF-8 encoding
            cmd = [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; $input | Set-Clipboard",
            ]
            proc = subprocess.run(cmd, input=text.encode("utf-8"), check=True, capture_output=True)
            return proc.returncode == 0
        except Exception:
            try:
                # Fallback to clip.exe
                proc = subprocess.run(["clip.exe"], input=text.encode("utf-16le"), check=True)
                return proc.returncode == 0
            except Exception:
                return False
    else:
        # Linux/Termux/WSL fallback
        text_bytes = text.encode("utf-8")
        for tool in [["xclip", "-selection", "clipboard"], ["wl-copy"], ["pbcopy"], ["termux-clipboard-set"]]:
            if _try_clipboard_tool(tool, text_bytes):
                return True
    return False


def get_git_modified_files() -> List[str]:
    """Retrieves modified or untracked files from git status."""
    try:
        proc = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True, check=True)
        lines = proc.stdout.strip().splitlines()
        files = []
        for line in lines:
            parts = line.strip().split(maxsplit=1)
            if len(parts) == 2:
                files.append(parts[1].replace('"', ""))
        return files[:10]  # Cap to top 10 files
    except Exception:
        return []


def build_feature_prompt(intent: str, files: List[str], target_model: str) -> str:
    """Constructs a Spec-Driven Development feature prompt."""
    file_list = "\n".join([f"- `{f}`" for f in files]) if files else "- (Definidos durante la ejecución)"

    return f"""<system_role>
Eres un Ingeniero de Software Staff y Arquitecto Técnico Senior.
Tu objetivo es implementar la siguiente funcionalidad con rigor de producción, tipado estricto y sin suposiciones no verificadas.
</system_role>

<objective>
{intent}
</objective>

<context>
Archivos objetivo / de trabajo:
{file_list}
</context>

<workflow_directives>
1. **Spec & Architecture First:** Antes de escribir código, define brevemente el contrato de datos, tipos/interfaces y edge cases (máximo 10 líneas).
2. **Strict TDD:** Diseña la verificación o caso de prueba que garantice que la implementación funciona antes de darla por concluida.
3. **Complejidad Cognitiva <= 15:** Mantén funciones atómicas y modulares. Evita anidaciones profundas.
4. **Higiene de Dependencias:** Usa las dependencias ya existentes en el proyecto. No introduzcas librerías externas superfluas.
</workflow_directives>

<negative_constraints>
- ❌ CERO AI-slop: Prohibido añadir comentarios obvios como "// asigna variable" o "// maneja error".
- ❌ Prohibido modificar contratos existentes sin compatibilidad hacia atrás.
- ❌ Prohibido mockear o hardcodear datos de prueba en rutas de producción.
</negative_constraints>

<output_format>
Devuelve la solución estructurada en:
1. Contratos / Tipos.
2. Implementación de código modular con bloques de archivo explícitos.
3. Test o comando de verificación.
</output_format>"""


def build_bugfix_prompt(intent: str, files: List[str], error_log: Optional[str]) -> str:
    """Constructs a Red-Green TDD Root-Cause bugfix prompt."""
    file_list = "\n".join([f"- `{f}`" for f in files]) if files else "- (Inspeccionar según stack trace)"
    error_section = f"\n<error_trace>\n{error_log}\n</error_trace>" if error_log else ""

    return f"""<system_role>
Eres un Especialista en Depuración Sistemática y Análisis de Causa Raíz (RCA).
Tu tarea es diagnosticar y reparar el siguiente fallo de forma quirúrgica, sin parches ciegos ni regresiones.
</system_role>

<symptom_and_goal>
{intent}
</symptom_and_goal>
{error_section}
<context_files>
{file_list}
</context_files>

<systematic_debugging_protocol>
1. **Formular Hipótesis:** Identifica la causa raíz exacta (race condition, mutación de estado, tipado inválido, fallo de I/O).
2. **Reproducción (RED):** Define cómo reproducir el error de forma determinista antes de tocar el código.
3. **Solución Quirúrgica (GREEN):** Aplica la modificación mínima estrictamente necesaria.
4. **Regresión:** Confirma que ningún módulo adyacente quede comprometido.
</systematic_debugging_protocol>

<negative_constraints>
- ❌ Prohibido el "parche de curita" (ej. silenciar excepciones con `except: pass` o `catch (e) {{}}`).
- ❌ Prohibido reescribir archivos enteros si solo se requiere una corrección puntual de 10 líneas.
- ❌ No asumas que librerías externas están rotas; busca primero el error en la lógica local.
</negative_constraints>

<output_format>
Presenta:
1. Causa Raíz diagnosticada en 2 oraciones.
2. Diff o bloque de código corregido con ruta de archivo.
3. Verificación de prueba.
</output_format>"""


def build_refactor_prompt(intent: str, files: List[str]) -> str:
    """Constructs a Clean Code & SonarLint refactoring prompt."""
    file_list = "\n".join([f"- `{f}`" for f in files]) if files else "- (Verificar archivos activos)"

    return f"""<system_role>
Eres un Especialista en Refactorización, Rendimiento y Calidad de Código (SonarLint / Clean Architecture).
Tu misión es refactorizar el código para reducir deuda técnica preservando el comportamiento observable al 100%.
</system_role>

<refactor_objective>
{intent}
</refactor_objective>

<target_files>
{file_list}
</target_files>

<engineering_standards>
1. **Complejidad Cognitiva <= 15 (SonarLint S3776):** Extraer sub-funciones puras, lookup tables y early returns.
2. **Zero Strings Duplicados:** Extraer constantes o enums para cadenas repetidas 3 o más veces.
3. **Inmutabilidad & Pureza:** Favorecer funciones sin efectos secundarios y tipado estricto.
4. **Preservación de Comportamiento:** Las firmas públicas y APIs existentes deben mantenerse idénticas.
</engineering_standards>

<negative_constraints>
- ❌ Prohibido borrar comentarios explicativos de arquitectura o docstrings existentes.
- ❌ Prohibido alterar la API pública sin retrocompatibilidad.
- ❌ Prohibido agregar complejidad accidental o sobre-ingeniería innecesaria.
</negative_constraints>"""


def build_secaudit_prompt(intent: str, files: List[str]) -> str:
    """Constructs a SecTDD / AppSec security audit prompt."""
    file_list = "\n".join([f"- `{f}`" for f in files]) if files else "- (Todo el módulo)"

    return f"""<system_role>
Eres un Auditor de Ciberseguridad Ofensiva/Defensiva (AppSec, OWASP Top 10, SecTDD).
Tu misión es auditar el código objetivo, identificar vectores de ataque reales y diseñar mitigaciones robustas.
</system_role>

<audit_scope>
{intent}
</audit_scope>

<files_under_audit>
{file_list}
</files_under_audit>

<security_threat_model>
Evalúa minuciosamente los siguientes vectores:
- **Inyecciones:** SQLi, Command Injection, SSRF, Deserialización insegura.
- **Autenticación & Autorización:** BOLA / IDOR, Broken Authentication, JWT Algorithm Confusion, bypass de roles.
- **Higiene de Secretos:** Exposición accidental de claves o datos sensibles en logs/respuestas.
- **Validación de Entradas:** Falta de schemas estrictos o sanitización deficiente.
</security_threat_model>

<deliverables>
1. **Hallazgos:** Severidad (Critical/High/Med/Low), vector de explotación y prueba de concepto (PoC).
2. **Remediación:** Código corregido con validación defensiva en profundidad.
3. **Test de Regresión de Seguridad:** SecTDD para validar que el exploit sea rechazado con 400/401/403.
</deliverables>"""


def build_cv_prompt(intent: str) -> str:
    """Constructs an ATS 2026 / Google XYZ Resume bullet engineering prompt."""
    return f"""<system_role>
Eres un Reclutador Técnico Principal y Consultor Senior de Empleabilidad Tech especializado en screening de ATS modernos (Workday, Greenhouse, Ashby 2026).
</system_role>

<experience_or_project_to_transform>
{intent}
</experience_or_project_to_transform>

<ats_engineering_rules>
1. **Fórmula Google XYZ:** Estructurar cada bullet como: [Verbo de Acción Fuerte] + [Qué se construyó / Tarea técnica] + [Impacto de negocio cuantificado con métrica].
2. **Habilidades Lightcast Ontologies:** Incluir palabras clave técnicas estandarizadas de alta demanda sin saturación artificial (Zero Keyword Stuffing).
3. **Cero Ficción:** Si no se proporciona una métrica exacta, utiliza el marcador de posición `[MÉTRICA REAL: ej. % de latencia / horas ahorradas]` para que yo inserte el dato fáctico.
4. **Tono Ejecutivo:** Redacción concisa, directa y de alto impacto técnico en inglés y español.
</ats_engineering_rules>

<output_structure>
Entrega 3 variantes pulidas para el CV:
- Variante A: Foco en Arquitectura y Escalabilidad.
- Variante B: Foco en Negocio y Optimización de Costos/Tiempos.
- Variante C: Bullet conciso de 1 línea de máximo impacto.
</output_structure>"""


def build_intent_expander_prompt(intent: str, files: List[str]) -> str:
    """Expands a raw 1-line developer thought into a comprehensive RCOF prompt."""
    file_list = "\n".join([f"- `{f}`" for f in files]) if files else "- (Definidos durante la ejecución)"

    return f"""<role>
Ingeniero Staff Senior y Consultor de Código Limpio.
</role>

<task_objective>
{intent}
</task_objective>

<context>
Archivos y componentes involucrados:
{file_list}
</context>

<execution_requirements>
1. Analiza el problema y propone la solución mínima óptima con tipado estricto.
2. Diseña la solución siguiendo arquitectura modular y principios SOLID.
3. Provee código completo y listo para producción sin marcadores de posición tipo 'TODO: implementar'.
4. Incluye instrucciones explícitas de prueba y verificación de funcionamiento.
</execution_requirements>

<negative_constraints>
- Sin dependencias superfluas no declaradas.
- Sin código redundante ni comentarios innecesarios.
- Respetar convenciones preexistentes del repositorio.
</negative_constraints>"""


def run_interactive():
    """Runs the interactive terminal wizard."""
    print(f"\n{BOLD}{CYAN}════════════════════════════════════════════════════════════{RESET}")
    print(f"{BOLD}{GREEN}  🚀 ORION PROMPT HARNESS & ENFORCEMENT CLI (2026){RESET}")
    print(f"{DIM}  Inversión de fricción: Prompts de élite en 5 segundos{RESET}")
    print(f"{BOLD}{CYAN}════════════════════════════════════════════════════════════{RESET}\n")

    print(f"{BOLD}Selecciona el tipo de prompt:{RESET}")
    print(f"  {CYAN}[1]{RESET} Feature / Spec-Driven (Nueva funcionalidad, contratos, TDD)")
    print(f"  {CYAN}[2]{RESET} Bugfix / Root Cause (Depuración sistemática, Red-Green)")
    print(f"  {CYAN}[3]{RESET} Refactor / Clean Code (SonarLint, Complejidad <= 15, Anti-slop)")
    print(f"  {CYAN}[4]{RESET} Security Audit / SecTDD (OWASP, JWT, BOLA, AppSec)")
    print(f"  {CYAN}[5]{RESET} ATS Resume / CV Bullet (Fórmula Google XYZ, Lightcast 2026)")
    print(f"  {CYAN}[6]{RESET} Quick Intent Expander (Convierte 1 frase en prompt blindado)")

    choice = input(f"\n{BOLD}Opción [1-6] (default: 6): {RESET}").strip() or "6"

    # Git file harvesting
    git_files = get_git_modified_files()
    selected_files = []
    if git_files and choice != "5":
        print(f"\n{YELLOW}📂 Archivos modificados detectados en Git:{RESET}")
        for idx, gf in enumerate(git_files, 1):
            print(f"  {DIM}[{idx}]{RESET} {gf}")
        attach_git = input(f"\n{BOLD}¿Adjuntar archivos al contexto? (S/n): {RESET}").strip().lower()
        if attach_git in ("", "s", "si", "y", "yes"):
            selected_files = git_files

    # Prompt Intent
    print(f"\n{BOLD}Describe tu objetivo o intención (en 1 o 2 frases simples):{RESET}")
    intent = input(f"{GREEN}➔ {RESET}").strip()
    if not intent:
        intent = "Implementar la solución óptima para el requerimiento actual siguiendo estándares de producción."

    error_trace = None
    if choice == "2":
        print(f"\n{BOLD}(Opcional) Pega el error o stack trace (o presiona Enter para omitir):{RESET}")
        error_trace = input(f"{YELLOW}➔ {RESET}").strip() or None

    # Target Model
    print(
        f"\n{BOLD}Modelo objetivo:{RESET} [1] Claude 3.5/3.7  [2] Gemini 2.5  [3] DeepSeek / Qwen  [4] Antigravity/Agent"
    )
    model_choice = input("Opción [1-4] (default: 1): ").strip() or "1"
    model_map = {"1": "Claude", "2": "Gemini", "3": "DeepSeek", "4": "Agent"}
    target_model = model_map.get(model_choice, "Claude")

    # Generate Prompt
    if choice == "1":
        prompt = build_feature_prompt(intent, selected_files, target_model)
    elif choice == "2":
        prompt = build_bugfix_prompt(intent, selected_files, error_trace)
    elif choice == "3":
        prompt = build_refactor_prompt(intent, selected_files)
    elif choice == "4":
        prompt = build_secaudit_prompt(intent, selected_files)
    elif choice == "5":
        prompt = build_cv_prompt(intent)
    else:
        prompt = build_intent_expander_prompt(intent, selected_files)

    # Deliver to clipboard
    success = copy_to_clipboard(prompt)

    print(f"\n{BOLD}{CYAN}════════════════════════════════════════════════════════════{RESET}")
    if success:
        print(f"{BOLD}{GREEN}✅ ¡PROMPT COPIADO AL PORTAPAPELES EXITOSAMENTE!{RESET}")
        print(f"{DIM}Solo abre tu chat con {target_model} o tu editor y presiona Ctrl + V.{RESET}")
    else:
        print(f"{YELLOW}⚠️ No se pudo copiar directamente al portapapeles.{RESET}")
    print(f"{BOLD}{CYAN}════════════════════════════════════════════════════════════{RESET}\n")

    preview = input("¿Deseas ver una vista previa del prompt generado? (s/N): ").strip().lower()
    if preview in ("s", "si", "y", "yes"):
        print(f"\n{MAGENTA}--- INICIO DEL PROMPT GENERADO ---{RESET}\n")
        print(prompt)
        print(f"\n{MAGENTA}--- FIN DEL PROMPT GENERADO ---{RESET}\n")


def main():
    parser = argparse.ArgumentParser(description="Orion Prompt Harness & Enforcement CLI")
    parser.add_argument("intent", nargs="?", help="Intención rápida o descripción de la tarea")
    parser.add_argument(
        "-t",
        "--type",
        choices=["feature", "bugfix", "refactor", "secaudit", "cv", "expand"],
        default=None,
        help="Tipo de prompt a generar",
    )
    parser.add_argument("-f", "--files", nargs="*", default=[], help="Archivos de contexto para adjuntar")
    parser.add_argument("-e", "--error", help="Stack trace o log de error")
    parser.add_argument("-m", "--model", default="Claude", help="Modelo objetivo (Claude, Gemini, DeepSeek, Agent)")
    parser.add_argument("--print", action="store_true", help="Imprimir prompt en terminal en vez de solo portapapeles")

    args = parser.parse_args()

    # If no arguments provided, enter interactive wizard
    if not args.intent and not args.type:
        run_interactive()
        return

    # Non-interactive CLI execution
    intent = args.intent or "Realizar la tarea solicitada con buenas prácticas de ingeniería."
    files = args.files or get_git_modified_files()
    ptype = args.type or "expand"

    if ptype == "feature":
        prompt = build_feature_prompt(intent, files, args.model)
    elif ptype == "bugfix":
        prompt = build_bugfix_prompt(intent, files, args.error)
    elif ptype == "refactor":
        prompt = build_refactor_prompt(intent, files)
    elif ptype == "secaudit":
        prompt = build_secaudit_prompt(intent, files)
    elif ptype == "cv":
        prompt = build_cv_prompt(intent)
    else:
        prompt = build_intent_expander_prompt(intent, files)

    copied = copy_to_clipboard(prompt)
    if args.print:
        print(prompt)
    else:
        status = "✅ Copiado al portapapeles" if copied else "⚠️ No se pudo copiar al portapapeles"
        print(f"{status} [{ptype.upper()} - {args.model}]: {intent[:60]}...")


if __name__ == "__main__":
    main()
