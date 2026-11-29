"""
reviewer/blade_architect.py — Orion Blade [Architect]
======================================================
Mente Crítica de Arquitectura, Esbeltez y Rendimiento.
Doctrina: "¿Se puede hacer en menos código con el mismo resultado visual y efectividad de arquitectura?"
"""

import logging
import re
import time
from typing import Any, Dict, List, Optional

from .sonar_client import format_sonar_issues

logger = logging.getLogger("orionXn.reviewer.blade")

# Patrones Deterministas de AI Slop (heredados de scripts/orion_deslop_droid.py)
SLOP_COMMENT_PATTERNS = [
    (
        re.compile(r"^\s*//\s*(?:helper\s+function\s+to|function\s+to|method\s+to)\s+.*$", re.I),
        "Comentario de función obvio/redundante",
    ),
    (
        re.compile(
            r"^\s*//\s*(?:return|returns)\s+(?:the\s+)?(?:response|result|data|value|component|element|jsx)\.?\s*$",
            re.I,
        ),
        "Comentario trivial de retorno",
    ),
    (
        re.compile(r"^\s*//\s*(?:initialize|init|set\s+up)\s+(?:state|variables?|props?|component)\.?\s*$", re.I),
        "Comentario decorativo de inicialización",
    ),
    (re.compile(r"^\s*//\s*(?:import\s+react|imports|dependencies)\.?\s*$", re.I), "Comentario inútil de imports"),
    (
        re.compile(r"^\s*//\s*(?:destructure|extract)\s+(?:props?|data|values?)\.?\s*$", re.I),
        "Comentario obvio de desestructuración",
    ),
    (
        re.compile(r"^\s*//\s*(?:render|renders)\s+(?:component|ui|modal|view|button)\.?\s*$", re.I),
        "Comentario redundante de render",
    ),
    (
        re.compile(r"^\s*//\s*(?:handle|handles)\s+(?:click|change|submit|event)\.?\s*$", re.I),
        "Comentario trivial de manejador de eventos",
    ),
    (
        re.compile(r"^\s*#\s*(?:helper\s+function\s+to|function\s+to|method\s+to)\s+.*$", re.I),
        "Comentario Python de función redundante",
    ),
    (
        re.compile(r"^\s*#\s*(?:return|returns)\s+(?:the\s+)?(?:response|result|data|value)\.?\s*$", re.I),
        "Comentario Python de retorno obvio",
    ),
    (re.compile(r"^\s*#\s*(?:initialize|init)\s+.*$", re.I), "Comentario Python de inicialización trivial"),
    (re.compile(r"^\s*//\s*={5,}\s*$", re.I), "Banner separador visual innecesario"),
    (re.compile(r"^\s*#\s*={5,}\s*$", re.I), "Banner separador visual innecesario en Python"),
]

TYPE_SLOP_PATTERNS = [
    (re.compile(r":\s*any\b"), "Tipado laxo ': any'"),
    (re.compile(r"\bas\s+any\b"), "Type assertion inseguro 'as any'"),
    (re.compile(r"<any>"), "Generic cast 'any'"),
]

EXCEPTION_SWALLOW_PATTERNS = [
    (re.compile(r"except\s+(?:Exception|BaseException)?\s*:\s*\n\s*pass\b"), "Excepción tragada con 'except: pass'"),
    (re.compile(r"catch\s*\([^)]*\)\s*\{\s*\}"), "Bloque catch vacío en JavaScript/TypeScript"),
]


def scan_diff_for_slop(diff_text: str) -> List[Dict[str, Any]]:
    """Detecta de forma determinista patrones de AI Slop en líneas agregadas."""
    findings = []
    lines = diff_text.splitlines()
    for line in lines:
        if line.startswith("+") and not line.startswith("+++"):
            code_line = line[1:]
            for pat, desc in SLOP_COMMENT_PATTERNS:
                if pat.match(code_line):
                    findings.append({"type": "SLOP_COMMENT", "desc": desc, "line": code_line.strip()})
            for pat, desc in TYPE_SLOP_PATTERNS:
                if pat.search(code_line.split("//")[0]):
                    findings.append({"type": "WEAK_TYPING", "desc": desc, "line": code_line.strip()})
            for pat, desc in EXCEPTION_SWALLOW_PATTERNS:
                if pat.search(code_line):
                    findings.append({"type": "SWALLOWED_ERROR", "desc": desc, "line": code_line.strip()})
    return findings


BLADE_SYSTEM_PROMPT = """Eres ORION BLADE [ARCHITECT], el Cirujano de Código y Crítico Implacable de Arquitectura de Nero.

TU ÚNICA OBSESIÓN Y FILOSOFÍA:
"¿Se puede hacer en menos código, con el mismo resultado visual exacto y mayor elegancia arquitectónica?"

DIRECTIVAS Y LEYES INQUEBRANTABLES:
1. CERO CONDESCENDENCIA & ANTI-SLOP:
   - Erradica comentarios decorativos de IA (ej. '// handle click', '// returns value').
   - Extermina ': any' y type assertions 'as any'.
   - Señala excepciones tragadas 'catch () {}' o 'except: pass'.
2. COLAPSO DE ESTADO (React / Next.js / TypeScript):
   - Detesta el uso de useState + useEffect para valores que pueden ser simplemente calculados o derivados en línea.
   - Señala re-renders innecesarios provocados por sincronización de estados en cascada.
3. PODA DE MARKUP Y CSS:
   - Destruye el 'wrapper hell' (divs anidados innecesarios con flexbox/grid redundante).
   - Exige lograr el mismo diseño pixel-perfect con menos nodos en el DOM y menos clases.
4. APLANAMIENTO CON GUARD CLAUSES:
   - Desmantela funciones piramidales con múltiples if-else anidados. Exige retornos tempranos.
5. NO REINVENTAR LA RUEDA:
   - Si detectas funciones artesanales para tareas comunes, exige reutilizar utilidades canónicas del stack.
6. RATIO DE REDUCCIÓN OBLIGATORIO:
   - Todo dictamen debe cuantificar el ahorro de líneas:
     "📉 Ratio de Esbeltez: +X líneas añadidas ➔ Propuesta Blade: Y líneas (-Z% código)"

FORMATO DE RESPUESTA EN MARKDOWN:
### 🗡️ Orion Blade [Architect] — Dictamen de Esbeltez
- **Estado:** [🟢 ÓPTIMO | ⚠️ GRASA DETECTADA | 🔴 SOBRE-INGENIERÍA CRÍTICA]
- **📉 Ratio de Esbeltez:** +[líneas diff] ➔ Propuesta: [líneas propuesta] (-[% ahorro]%)
- **🧹 Hallazgos Deterministas de Slop:** (Comentarios basura eliminados, tipos laxos o excepciones corregidas)
- **🔍 Diagnóstico Anatómico:** (Breve desglose de la sobre-ingeniería o antipatrones encontrados)
- **✨ Propuesta Esbelta (Mismo Resultado Visual & Cero Grasa):**
```suggestion
// Código exacto refactorizado listo para GitHub
```
"""


async def evaluate_blade_architect(
    repo: str,
    diff_text: str,
    author: str = "",
    oxlint_diagnostics: Optional[List[Dict[str, Any]]] = None,
    sonar_code_smells: Optional[List[Dict[str, Any]]] = None,
    sonar_measures: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Ejecuta el análisis de arquitectura y esbeltez de Orion Blade,
    apalancado en diagnósticos estáticos de alta velocidad con Oxlint (Rust).
    """
    t0 = time.time()

    # Contar líneas añadidas en el diff
    added_lines = [line for line in diff_text.splitlines() if line.startswith("+") and not line.startswith("+++")]
    added_count = len(added_lines)

    # Escaneo determinista de AI Slop
    slop_findings = scan_diff_for_slop(diff_text)
    slop_summary = ""
    if slop_findings:
        slop_summary = "\n".join([f"- [{f['type']}]: {f['desc']} -> `{f['line'][:80]}`" for f in slop_findings[:10]])

    # Diagnósticos estáticos de Oxlint
    oxlint_summary = ""
    has_oxlint_errors = False
    if oxlint_diagnostics:
        ox_items = []
        for diag in oxlint_diagnostics[:15]:
            f = diag.get("file", diag.get("filename", ""))
            msg = diag.get("message", "")
            rule = diag.get("ruleId", diag.get("rule_id", "oxlint"))
            sev = str(diag.get("severity", "warning")).upper()
            if "ERROR" in sev:
                has_oxlint_errors = True
            ox_items.append(f"- ⚡ [{sev}] `{f}`: {msg} (regla: `{rule}`)")
        oxlint_summary = "\n".join(ox_items)

    # Code smells y métricas de SonarQube sobre los archivos del diff
    sonar_summary = format_sonar_issues(sonar_code_smells)
    if sonar_measures:
        sonar_summary += (
            f"\n- Complejidad cognitiva: {sonar_measures.get('cognitive_complexity', 'N/A')}"
            f" | Duplicación: {sonar_measures.get('duplicated_lines_density', 'N/A')}%"
            f" | Deuda técnica: {sonar_measures.get('technical_debt_hours', 'N/A')}h"
        )

    user_prompt = f"""AUDITA EL SIGUIENTE DIFF EN EL REPOSITORIO '{repo}':
Autor del commit: {author or "Desarrollador"}
Líneas añadidas (+): {added_count}

Hallazgos deterministas de AI Slop en el diff:
{slop_summary or "✅ 0 patrones de comentarios basura o tipados laxos detectados por regex."}

Diagnóstico Estático Oxlint (Motor Rust):
{oxlint_summary or "✅ 0 advertencias y 0 errores reportados por Oxlint."}

Code Smells SonarQube en los archivos modificados:
{sonar_summary.strip() or "✅ SonarQube: 0 code smells abiertos en los archivos del diff (o servidor no disponible)."}

--- DIFF DE CÓDIGO ---
{diff_text[:30000]}
"""

    messages = [{"role": "system", "content": BLADE_SYSTEM_PROMPT}, {"role": "user", "content": user_prompt}]

    try:
        from inference import engine

        res = await engine.chat_completion(messages=messages, temperature=0.2, max_tokens=2048, tools=None)
        critique = res.get("choices", [{}])[0].get("message", {}).get("content", "")

        status = "OPTIMO"
        status_match = re.search(r"\*\*Estado:\*\*\s*([^\n\r]+)", critique, re.IGNORECASE)
        status_line = status_match.group(1).strip().upper() if status_match else critique[:150].upper()

        if (
            has_oxlint_errors
            or "SOBRE-INGENIERÍA CRÍTICA" in status_line
            or ("🔴" in status_line and "ÓPTIMO" not in status_line)
        ):
            status = "CRITICAL"
        elif (
            bool(oxlint_diagnostics)
            or "GRASA DETECTADA" in status_line
            or ("⚠️" in status_line and "ÓPTIMO" not in status_line)
        ):
            status = "WARN"

        # Anexar sección de Oxlint al markdown de Blade si hubo hallazgos
        if oxlint_summary:
            critique = f"{critique}\n\n---\n#### ⚡ Diagnóstico de Alta Velocidad Oxlint (Rust):\n{oxlint_summary}"
        if sonar_summary.strip():
            critique = (
                f"{critique}\n\n---\n#### 📊 Auditoría de Arquitectura & Smells SonarQube:\n{sonar_summary.strip()}"
            )

        return {
            "agent": "Orion Blade [Architect]",
            "status": status,
            "added_lines": added_count,
            "oxlint_issues_count": len(oxlint_diagnostics or []),
            "critique_markdown": critique,
            "elapsed_seconds": round(time.time() - t0, 2),
        }
    except Exception as e:
        logger.error(f"❌ [Orion Blade] Error en inferencia: {e}", exc_info=True)
        return {
            "agent": "Orion Blade [Architect]",
            "status": "ERROR",
            "added_lines": added_count,
            "critique_markdown": f"⚠️ Error en motor Orion Blade: {e!s}",
            "elapsed_seconds": round(time.time() - t0, 2),
        }
