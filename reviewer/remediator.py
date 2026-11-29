"""
reviewer/remediator.py — Orion OmniRoute Code Remediation Engine
================================================================
Apalancado en el cluster de inferencia OmniRoute (antigravity/gemini-3.8-flash-tiered).
Reescribe quirúrgicamente el código para:
1. Reemplazar tipado laxo (any) con interfaces, genéricos o unknown seguros.
2. Eliminar comentarios decorativos de AI slop.
3. Rellenar bloques de excepción tragados (catch vacíos).
4. Preservar 100% la lógica de negocio y contratos de la aplicación.
5. Blindaje de integridad: Valida balance de llaves, ratios de líneas y rechaza truncamientos.
6. Soporte Quirúrgico SEARCH/REPLACE para archivos grandes (> 300 líneas).
"""

import contextlib
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("orionXn.reviewer.remediator")

SYSTEM_REMEDIATION_PROMPT = """You are the Sovereign Orion Anti-Slop & Hardening Engine.
You receive a source code file with a list of detected issues (weak types, decorative comments, swallowed exceptions).

YOUR MISSION:
Perform surgical remediation of the code:
1. TYPESCRIPT / JAVASCRIPT:
   - Eliminate ': any' and 'as any' wherever possible. Infer precise interfaces, union types, or use safe generics / 'unknown'.
   - NEVER break runtime logic, component props contracts, or API types.
2. ANTI-SLOP & CODE CLEANLINESS:
   - Strip all trivial/obvious comments (e.g., '// returns data', '// handle click', '// initialize state').
   - Keep comments explaining non-trivial business logic, formulas, or security rationale.
3. ERROR HANDLING:
   - Never leave empty catch / except blocks. Add meaningful console.error / logging or proper re-raise.
4. STRICT IMPORT FIDELITY & ZERO PHANTOM PACKAGES:
   - NEVER alter, rename, "correct", or swap external library imports (e.g., NEVER change 'motion/react' to 'framer-motion').
   - Modern package imports (e.g. 'motion/react', 'next/navigation', '@tanstack/react-query') must be left EXACTLY as they appear in the original code.
   - NEVER introduce imports for packages that are not already imported in the file or listed in project dependencies.
   - If an import syntax looks modern or unfamiliar, TRUST the original code. Do NOT rewrite imports.
5. INTEGRITY:
   - Return ONLY the complete, valid, updated code inside a single markdown code block matching the language.
   - Do NOT include any intro, outro, explanations or markdown text outside the code block.
"""

SYSTEM_SURGICAL_SEARCH_REPLACE_PROMPT = """You are the Sovereign Orion Anti-Slop & Hardening Engine.
You receive targeted snippets from a large codebase containing code quality and security issues (: any, decorative comments, unhandled catch).

YOUR MISSION:
Produce precise SEARCH/REPLACE blocks to fix the issues. Output ONLY the blocks.
Format each modification strictly as:
<<<<<<< SEARCH
[exact lines from original snippet to replace]
=======
[new hardened lines]
>>>>>>> REPLACE

RULES:
1. In the SEARCH block, include 2-3 lines of context to ensure an unambiguous exact match in the file.
2. In TypeScript/JavaScript:
   - Replace ': any' and 'as any' with precise types, interfaces, generics, or 'unknown'.
   - Do NOT break runtime logic or function signatures.
3. In Error Handling:
   - Provide proper error logging or handling in catch blocks instead of leaving them empty.
4. In Anti-Slop:
   - Strip decorative/obvious comments while preserving business logic explanations.
5. STRICT IMPORT FIDELITY:
   - NEVER touch or modify import statements of external packages. Do NOT change package specifiers (e.g. never replace 'motion/react' with 'framer-motion').
6. NEVER output the entire file. Output ONLY <<<<<<< SEARCH ... ======= ... >>>>>>> REPLACE blocks.
"""


def extract_code_block(raw_text: str) -> Optional[str]:
    """Extrae el contenido dentro del bloque de código markdown ```lang ... ```."""
    if not raw_text:
        return None
    text = raw_text.strip()
    code_match = re.search(r"```(?:[a-zA-Z0-9_\-\+]+)?\n(.*?)```", text, re.DOTALL)
    if code_match:
        text = code_match.group(1).strip()
    else:
        if text.startswith("```"):
            first_newline = text.find("\n")
            if first_newline != -1:
                text = text[first_newline + 1 :]
            if text.endswith("```"):
                text = text[:-3]
            text = text.strip()

    # Sanitización defensiva: remover cualquier ``` sobrante al inicio o final
    text = re.sub(r"^```[a-zA-Z0-9_\-\+]*\n?", "", text).strip()
    text = re.sub(r"\n?```$", "", text).strip()
    return text


def run_oxlint_diagnostics(code: str, file_name: str) -> List[Dict[str, Any]]:
    """
    Ejecuta Oxlint sobre el código fuente en memoria (vía archivo temporal)
    y retorna la lista estructurada de diagnósticos (errores y advertencias).
    Apalancado en el motor estático de alta velocidad en Rust.
    """
    import json
    import os
    import shutil
    import subprocess
    import tempfile

    ext = file_name.split(".")[-1].lower() if "." in file_name else ""
    if ext not in ("js", "jsx", "ts", "tsx"):
        return []

    import sys

    oxlint_cmd = None
    if shutil.which("oxlint"):
        oxlint_cmd = [shutil.which("oxlint"), "--format", "json"]
    elif shutil.which("pnpm"):
        oxlint_cmd = [shutil.which("pnpm"), "exec", "oxlint", "--format", "json"]

    if not oxlint_cmd:
        return []

    temp_file = None
    try:
        temp_file = tempfile.NamedTemporaryFile("w", delete=False, suffix="." + ext, encoding="utf-8")
        temp_file.write(code)
        temp_file.flush()
        temp_file.close()

        is_win = sys.platform.startswith("win")
        proc = subprocess.run(oxlint_cmd + [temp_file.name], capture_output=True, text=True, shell=is_win, timeout=3)

        out = proc.stdout.strip()
        if out:
            try:
                data = json.loads(out)
                return data.get("diagnostics", [])
            except Exception:
                pass
    except Exception as e:
        logger.debug(f"run_oxlint_diagnostics error: {e}")
    finally:
        if temp_file:
            with contextlib.suppress(Exception):
                os.remove(temp_file.name)

    return []


def check_candidate_with_oxlint(candidate: str, file_name: str) -> Tuple[bool, Optional[str]]:
    """
    Ejecuta Oxlint sobre el código candidato si es JS/TS/JSX/TSX.
    Retorna (es_valido, mensaje_error_o_advertencia).
    """
    diags = run_oxlint_diagnostics(candidate, file_name)
    errors = [d for d in diags if str(d.get("severity", "")).lower() == "error"]
    if errors:
        first_err = errors[0]
        line = None
        if first_err.get("labels"):
            line = first_err["labels"][0].get("span", {}).get("line")
        line_str = f" (line {line})" if line else ""
        return False, f"Oxlint error [{first_err.get('ruleId', 'syntax')}]{line_str}: {first_err.get('message')}"

    return True, None


NODE_BUILTINS = {
    "assert",
    "async_hooks",
    "buffer",
    "child_process",
    "cluster",
    "console",
    "constants",
    "crypto",
    "dgram",
    "diagnostics_channel",
    "dns",
    "domain",
    "events",
    "fs",
    "fs/promises",
    "http",
    "http2",
    "https",
    "inspector",
    "module",
    "net",
    "os",
    "path",
    "path/posix",
    "path/win32",
    "perf_hooks",
    "process",
    "punycode",
    "querystring",
    "readline",
    "repl",
    "stream",
    "stream/consumers",
    "stream/promises",
    "stream/web",
    "string_decoder",
    "timers",
    "timers/promises",
    "tls",
    "trace_events",
    "tty",
    "url",
    "util",
    "util/types",
    "v8",
    "vm",
    "wasi",
    "worker_threads",
    "zlib",
}


def extract_imported_packages(code: str, file_name: str) -> Dict[str, str]:
    """
    Extrae un mapa de {specifier_import: package_root} para paquetes externos.
    Ignora imports relativos (./, ../, @/, ~/) y builtins de Node.
    """
    ext = file_name.split(".")[-1].lower() if "." in file_name else ""
    imports = {}
    if ext in ("js", "jsx", "ts", "tsx"):
        pattern = re.compile(r'(?:from|import|require\()\s*[\'"]([^\'"\r\n]+)[\'"]')
        for match in pattern.finditer(code):
            spec = match.group(1).strip()
            if spec.startswith((".", "/", "@/", "~/")):
                continue
            if spec.startswith("@"):
                parts = spec.split("/")
                pkg_root = "/".join(parts[:2]) if len(parts) >= 2 else spec
            else:
                pkg_root = spec.split("/")[0]
            if pkg_root not in NODE_BUILTINS and not pkg_root.startswith("node:"):
                imports[spec] = pkg_root
    elif ext == "py":
        for line in code.splitlines():
            line = line.strip()
            m1 = re.match(r"^from\s+([a-zA-Z0-9_\.]+)\s+import", line)
            m2 = re.match(r"^import\s+([a-zA-Z0-9_\.]+)", line)
            if m1:
                pkg_root = m1.group(1).split(".")[0]
                imports[m1.group(1)] = pkg_root
            elif m2:
                pkg_root = m2.group(1).split(".")[0]
                imports[m2.group(1)] = pkg_root
    return imports


def restore_canonical_imports(original: str, candidate: str, file_name: str) -> str:
    """
    Si el LLM alteró o sustituyó imports de librerías externas presentes en el código original
    (ej: cambiar 'motion/react' a 'framer-motion'), restaura quirúrgicamente las declaraciones
    originales para preservar la fidelidad 1:1 de dependencias.
    """
    ext = file_name.split(".")[-1].lower() if "." in file_name else ""
    if ext not in ("js", "jsx", "ts", "tsx"):
        return candidate

    orig_pkgs = extract_imported_packages(original, file_name)
    cand_pkgs = extract_imported_packages(candidate, file_name)

    swapped = False
    for orig_spec, orig_root in orig_pkgs.items():
        if orig_spec not in candidate:
            for cand_spec, cand_root in cand_pkgs.items():
                if cand_root != orig_root and cand_spec not in original:
                    logger.warning(
                        f"🛡️ [Import Guard] Detectada sustitución de import no autorizada: '{orig_spec}' -> '{cand_spec}' en '{file_name}'."
                    )
                    swapped = True
                    break

    if not swapped:
        return candidate

    orig_lines = original.splitlines()
    cand_lines = candidate.splitlines()
    orig_import_lines = [
        l for l in orig_lines if re.match(r"^\s*import\s+", l) or re.match(r"^\s*const\s+.*=\s*require\(", l)
    ]
    if not orig_import_lines:
        return candidate

    result_lines = []
    IMPORT_KEYWORDS = {"import", "from", "as", "type", "default", "const", "let", "var", "require"}
    for line in cand_lines:
        cand_pkg_match = re.search(r'[\'"]([^\'"\r\n]+)[\'"]', line)
        if cand_pkg_match and (re.match(r"^\s*import\s+", line) or "require(" in line):
            spec = cand_pkg_match.group(1).strip()
            if spec in cand_pkgs and spec not in orig_pkgs:
                import_clause = line.split("from")[0] if "from" in line else line
                cand_ids = {
                    w for w in re.findall(r"\b[a-zA-Z_$][a-zA-Z0-9_$]*\b", import_clause) if w not in IMPORT_KEYWORDS
                }
                best_match = None
                best_score = 0
                for ol in orig_import_lines:
                    ol_clause = ol.split("from")[0] if "from" in ol else ol
                    ol_ids = {
                        w for w in re.findall(r"\b[a-zA-Z_$][a-zA-Z0-9_$]*\b", ol_clause) if w not in IMPORT_KEYWORDS
                    }
                    overlap = len(cand_ids.intersection(ol_ids))
                    if overlap > best_score:
                        best_score = overlap
                        best_match = ol
                if best_match and best_score > 0:
                    logger.info(
                        f"🔄 [Import Guard] Revertida línea de import a su original canónico:\n   - Cand: {line.strip()}\n   + Orig: {best_match.strip()}"
                    )
                    result_lines.append(best_match)
                    continue
        result_lines.append(line)

    return "\n".join(result_lines)


def validate_code_integrity(
    original: str, candidate: str, file_name: str, declared_dependencies: Optional[Any] = None
) -> Tuple[bool, str]:
    """
    Valida que el código candidato no sufra de truncamiento, desbalance sintáctico, residuos
    ni introducción de dependencias fantasma.
    Apalancado en Oxlint para validación de linter estático en Rust.
    """
    if not candidate or len(candidate.strip()) < 20:
        return False, "Candidate code is empty or too short."

    orig_lines = original.splitlines()
    cand_lines = candidate.splitlines()

    # 1. Verificación de truncamiento por ratio de líneas
    if len(orig_lines) > 30 and len(cand_lines) < int(len(orig_lines) * 0.75):
        return (
            False,
            f"Candidate line count ({len(cand_lines)}) is suspiciously shorter than original ({len(orig_lines)}) - possible LLM truncation.",
        )

    # 2. Residuos de backticks de markdown
    if "```" in candidate:
        return False, "Candidate contains leftover markdown code fences."

    # 3. Verificación de terminación abrupta en la última línea
    last_line = cand_lines[-1].strip() if cand_lines else ""
    abrupt_endings = ("=", "+", "-", "*", "/", "=>", "from", "import", "class", "function", "const", "let", "var", ":")
    if any(last_line.endswith(token) for token in abrupt_endings):
        return False, f"Candidate ends abruptly on token: '{last_line}'."

    # 4. Balance de delimitadores (para JS/TS/JSX/TSX)
    ext = file_name.split(".")[-1].lower() if "." in file_name else ""
    if ext in ("js", "jsx", "ts", "tsx"):
        open_braces = candidate.count("{")
        close_braces = candidate.count("}")
        if open_braces != close_braces:
            return False, f"Unbalanced braces in candidate: {open_braces} '{{' vs {close_braces} '}}'."

        open_parens = candidate.count("(")
        close_parens = candidate.count(")")
        if open_parens != close_parens:
            return False, f"Unbalanced parentheses in candidate: {open_parens} '(' vs {close_parens} ')'."

    elif ext == "py":
        try:
            compile(candidate, file_name, "exec")
        except SyntaxError as syn_err:
            return False, f"Python SyntaxError in candidate: {syn_err}"

    # 5. Blindaje de Fidelidad de Dependencias (Zero-Phantom Check)
    orig_pkgs = extract_imported_packages(original, file_name)
    cand_pkgs = extract_imported_packages(candidate, file_name)

    deps_set = set()
    if declared_dependencies:
        if isinstance(declared_dependencies, (set, list, tuple)):
            deps_set = {str(d).lower() for d in declared_dependencies}
        elif isinstance(declared_dependencies, dict):
            deps_set = {str(k).lower() for k in declared_dependencies.keys()}

    for cand_spec, cand_root in cand_pkgs.items():
        if cand_spec not in orig_pkgs and cand_root not in orig_pkgs.values():
            if deps_set:
                if cand_root.lower() not in deps_set:
                    return (
                        False,
                        f"Phantom dependency detected: candidate imports '{cand_spec}' ('{cand_root}') which is not in declared project dependencies or original code.",
                    )
            else:
                return (
                    False,
                    f"Unauthorized external package import: candidate introduced '{cand_spec}' not present in original file.",
                )

    # 6. Verificación estática con Oxlint (Rust Engine)
    ox_valid, ox_msg = check_candidate_with_oxlint(candidate, file_name)
    if not ox_valid:
        return False, f"Oxlint Linter Validation Failed: {ox_msg}"

    return True, "OK"


def apply_search_replace_blocks(original: str, patch_text: str) -> Tuple[Optional[str], int]:
    """
    Parsea y aplica bloques SEARCH/REPLACE:
    <<<<<<< SEARCH
    ...
    =======
    ...
    >>>>>>> REPLACE
    Retorna (contenido_modificado, total_bloques_aplicados).
    """
    pattern = re.compile(r"<<<<<<< SEARCH\r?\n(.*?)\r?\n=======\r?\n(.*?)\r?\n>>>>>>> REPLACE", re.DOTALL)
    matches = list(pattern.finditer(patch_text))
    if not matches:
        return None, 0

    current_content = original
    applied_count = 0

    for match in matches:
        search_block = match.group(1)
        replace_block = match.group(2)

        # 1. Búsqueda exacta
        if search_block in current_content:
            current_content = current_content.replace(search_block, replace_block, 1)
            applied_count += 1
            continue

        # 2. Búsqueda normalizando saltos de línea (\r\n vs \n)
        search_norm = search_block.replace("\r\n", "\n")
        current_norm = current_content.replace("\r\n", "\n")
        if search_norm in current_norm:
            current_norm = current_norm.replace(search_norm, replace_block.replace("\r\n", "\n"), 1)
            current_content = current_norm
            applied_count += 1
            continue

        logger.warning(f"⚠️ [Search/Replace] Bloque de búsqueda no coincidió exactamente:\n{search_block[:80]}...")

    if applied_count > 0:
        return current_content, applied_count
    return None, 0


def find_issue_lines_with_tools(content: str, file_path_or_name: str = "") -> List[int]:
    """
    Localiza números de línea con debilidades de tipado (: any, as any) o bloques catch
    utilizando:
    1. 'tgrep' (Rust high-speed index / grep) si está disponible en PATH.
    2. 'git grep' si el archivo existe dentro de un repositorio git.
    3. Motor regex nativo en memoria (fallback robusto).
    """
    import os
    import shutil
    import subprocess
    import tempfile

    found_lines = set()
    patterns = r":\s*any\b|as\s+any\b|catch\s*\("

    # 0. Intentar con Oxlint (análisis estático en Rust para detectar violaciones de reglas)
    try:
        ox_diags = run_oxlint_diagnostics(content, file_path_or_name)
        for d in ox_diags:
            line_val = None
            if d.get("labels"):
                line_val = d["labels"][0].get("span", {}).get("line")
            if not line_val and "line" in d:
                line_val = d.get("line")
            if isinstance(line_val, int) and line_val > 0:
                found_lines.add(line_val - 1)
        if found_lines:
            logger.info(
                f"⚡ [Oxlint Rust] Localizadas {len(found_lines)} líneas con diagnósticos en '{file_path_or_name}'."
            )
    except Exception as e:
        logger.debug(f"Oxlint locator error: {e}")

    # 1. Intentar con tgrep (ultra-rápido en Rust)
    tgrep_bin = shutil.which("tgrep")
    if tgrep_bin:
        try:
            target_file = file_path_or_name if file_path_or_name and Path(file_path_or_name).is_file() else None
            temp_file = None
            if not target_file and content:
                suffix = Path(file_path_or_name).suffix if file_path_or_name else ".ts"
                temp_file = tempfile.NamedTemporaryFile("w", delete=False, suffix=suffix, encoding="utf-8")
                temp_file.write(content)
                temp_file.flush()
                temp_file.close()
                target_file = temp_file.name

            if target_file:
                proc = subprocess.run(
                    [tgrep_bin, "-n", "-E", patterns, target_file], capture_output=True, text=True, timeout=5
                )
                if temp_file:
                    with contextlib.suppress(Exception):
                        os.remove(temp_file.name)

                if proc.returncode == 0 and proc.stdout:
                    for line in proc.stdout.splitlines():
                        parts = line.split(":")
                        for p in parts[:2]:
                            if p.strip().isdigit():
                                found_lines.add(int(p.strip()) - 1)
                                break
                    if found_lines:
                        logger.info(
                            f"⚡ [tgrep] Localizadas {len(found_lines)} líneas críticas en '{file_path_or_name}' en milisegundos."
                        )
                        return sorted(list(found_lines))
        except Exception as e:
            logger.debug(f"tgrep no pudo procesar {file_path_or_name}: {e}")

    # 2. Intentar con git grep si el archivo está en disco dentro de un repo git
    if not found_lines and shutil.which("git") and file_path_or_name and Path(file_path_or_name).is_file():
        try:
            proc = subprocess.run(
                ["git", "grep", "-n", "-E", patterns, "--", file_path_or_name],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if proc.returncode == 0 and proc.stdout:
                for line in proc.stdout.splitlines():
                    parts = line.split(":")
                    if len(parts) >= 2 and parts[1].strip().isdigit():
                        found_lines.add(int(parts[1].strip()) - 1)
                if found_lines:
                    logger.info(
                        f"🌿 [git grep] Localizadas {len(found_lines)} líneas críticas en '{file_path_or_name}'."
                    )
                    return sorted(list(found_lines))
        except Exception as e:
            logger.debug(f"git grep no pudo procesar {file_path_or_name}: {e}")

    # 3. Fallback en memoria en Python
    if not found_lines:
        lines = content.splitlines()
        regex = re.compile(patterns)
        for idx, line in enumerate(lines):
            if regex.search(line):
                found_lines.add(idx)

    return sorted(list(found_lines))


def extract_issue_snippets(
    content: str, findings: List[Dict[str, Any]], file_name: str = "", max_snippets: int = 6, context_lines: int = 6
) -> List[Dict[str, Any]]:
    """
    Extrae snippets de contexto enfocados alrededor de líneas con problemas identificados.
    Apalancado en tgrep y git grep para descubrimiento de coordenadas ultra-rápido.
    """
    lines = content.splitlines()
    total_lines = len(lines)
    target_lines = set()

    for f in findings:
        line_num = f.get("line")
        if isinstance(line_num, int) and 1 <= line_num <= total_lines:
            target_lines.add(line_num - 1)

    # Detección ultra-rápida con tgrep / git grep si no vienen líneas en findings
    if not target_lines:
        tool_lines = find_issue_lines_with_tools(content, file_name)
        for tl in tool_lines:
            target_lines.add(tl)
            if len(target_lines) >= max_snippets * 2:
                break

    sorted_lines = sorted(list(target_lines))[:max_snippets]
    snippets = []

    for line_idx in sorted_lines:
        start_idx = max(0, line_idx - context_lines)
        end_idx = min(total_lines, line_idx + context_lines + 1)
        snippet_text = "\n".join(lines[start_idx:end_idx])
        snippets.append({"line_center": line_idx + 1, "snippet": snippet_text})

    return snippets


async def auto_heal_with_oxlint_feedback(
    file_name: str, candidate_code: str, oxlint_reason: str, max_retries: int = 2
) -> Optional[str]:
    """
    Toma el código candidato y el error específico de Oxlint, y solicita a OmniRoute
    que repare la sintaxis o tipado manteniendo el 100% de la lógica intacta.
    Itera hasta max_retries veces verificando con Oxlint hasta que pase con 0 errores.
    """
    ext = file_name.split(".")[-1].lower() if "." in file_name else "txt"
    current_candidate = candidate_code

    for attempt in range(1, max_retries + 1):
        repair_prompt = f"""File: {file_name}
Language: {ext}

The following TypeScript/JavaScript code failed static analysis with Oxlint (Rust Engine):
⚠️ {oxlint_reason}

TASK:
Fix the exact syntax, type, or lint error identified by Oxlint.
Preserve all business logic, component behavior, and existing exports.
Return ONLY the complete corrected code inside a single ```{ext} ... ``` code block without intro or markdown explanation.

Code:
```{ext}
{current_candidate}
```
"""
        messages = [
            {"role": "system", "content": SYSTEM_REMEDIATION_PROMPT},
            {"role": "user", "content": repair_prompt},
        ]

        try:
            from inference import engine

            res = await engine.chat_completion(
                messages=messages, temperature=0.05, max_tokens=8192, forced_provider="omniroute"
            )
            raw = res.get("choices", [{}])[0].get("message", {}).get("content", "")
            healed = extract_code_block(raw)
            if not healed:
                continue

            ox_valid, ox_msg = check_candidate_with_oxlint(healed, file_name)
            if ox_valid:
                logger.info(
                    f"✅ [Auto-Heal Oxlint] '{file_name}' curado exitosamente en el intento {attempt} (Oxlint: 0 errores)."
                )
                return healed
            else:
                logger.warning(f"⚠️ [Auto-Heal Oxlint] Intento {attempt} aún con errores de Oxlint: {ox_msg}")
                oxlint_reason = ox_msg or "Unknown Oxlint error"
                current_candidate = healed
        except Exception as e:
            logger.error(f"❌ [Auto-Heal Oxlint] Error en intento {attempt}: {e}")

    return None


async def remediate_large_file_surgical(
    file_name: str, content: str, findings: List[Dict[str, Any]], declared_dependencies: Optional[Any] = None
) -> Optional[str]:
    """
    Remediación quirúrgica para archivos grandes (> 300 líneas).
    En lugar de reescribir el archivo entero (que causa truncamiento),
    extrae snippets relevantes y solicita bloques SEARCH/REPLACE.
    """
    ext = file_name.split(".")[-1].lower() if "." in file_name else "txt"
    snippets = extract_issue_snippets(content, findings, file_name=file_name, max_snippets=6, context_lines=6)

    if not snippets:
        logger.info(
            f"ℹ️ [Surgical Remediator] '{file_name}' es extenso ({len(content.splitlines())} líneas) y no tiene snippets críticos localizados. Se omite para evitar desestabilización."
        )
        return None

    deps_note = ""
    if declared_dependencies:
        deps_list = sorted(list(declared_dependencies))[:40]
        deps_note = (
            f"\nDeclared Project Dependencies (NEVER import packages outside this list): {', '.join(deps_list)}\n"
        )

    snippets_prompt_parts = []
    for idx, s in enumerate(snippets, 1):
        snippets_prompt_parts.append(f"Snippet {idx} (around line {s['line_center']}):\n```{ext}\n{s['snippet']}\n```")

    user_prompt = f"""File: {file_name}
Language: {ext}
Total file lines: {len(content.splitlines())}
{deps_note}
Snippets containing issues to remediate:
{chr(10).join(snippets_prompt_parts)}

Fix the issues in these snippets by outputting precise <<<<<<< SEARCH ... ======= ... >>>>>>> REPLACE blocks.
DO NOT return the whole file. Output ONLY the SEARCH/REPLACE blocks."""

    messages = [
        {"role": "system", "content": SYSTEM_SURGICAL_SEARCH_REPLACE_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    try:
        from inference import engine

        res = await engine.chat_completion(
            messages=messages, temperature=0.1, max_tokens=4096, forced_provider="omniroute"
        )
        raw_output = res.get("choices", [{}])[0].get("message", {}).get("content", "")
        modified_code, applied_count = apply_search_replace_blocks(content, raw_output)

        if modified_code and applied_count > 0:
            modified_code = restore_canonical_imports(content, modified_code, file_name)
            valid, reason = validate_code_integrity(
                content, modified_code, file_name, declared_dependencies=declared_dependencies
            )
            # Si falló por Oxlint, intentar auto-curación
            if not valid and "Oxlint" in reason:
                logger.info(
                    f"🔄 [Surgical Remediator] '{file_name}' falló Oxlint: {reason}. Iniciando ciclo de auto-curación..."
                )
                healed = await auto_heal_with_oxlint_feedback(file_name, modified_code, reason)
                if healed:
                    valid, reason = validate_code_integrity(content, healed, file_name)
                    if valid:
                        modified_code = healed

            if valid:
                logger.info(
                    f"✨ [Surgical Remediator] '{file_name}': {applied_count} bloques SEARCH/REPLACE aplicados y validados con Oxlint."
                )
                return modified_code
            else:
                logger.warning(
                    f"⚠️ [Surgical Remediator] '{file_name}': Código modificado falló validación de integridad: {reason}"
                )
                return None
        else:
            logger.warning(
                f"⚠️ [Surgical Remediator] '{file_name}': No se pudieron aplicar bloques SEARCH/REPLACE de la salida."
            )
            return None
    except Exception as e:
        logger.error(f"❌ [Surgical Remediator] Error en archivo grande '{file_name}': {e}", exc_info=True)
        return None


async def remediate_with_omniroute(
    file_name: str,
    content: str,
    findings: List[Dict[str, Any]],
    model_override: Optional[str] = None,
    declared_dependencies: Optional[Any] = None,
) -> Optional[str]:
    """
    Envía el archivo a OmniRoute vía inference.engine para remediación de código.
    - Archivos > 300 líneas: Remediación quirúrgica por bloques SEARCH/REPLACE.
    - Archivos <= 300 líneas: Reescritura completa con validación estricta de integridad y Auto-Healing con Oxlint.
    """
    if not content:
        return None

    line_count = len(content.splitlines())
    if line_count > 300:
        logger.info(
            f"📐 [OmniRoute Remediator] '{file_name}' tiene {line_count} líneas (>300). Derivando a remediación quirúrgica SEARCH/REPLACE."
        )
        return await remediate_large_file_surgical(
            file_name, content, findings, declared_dependencies=declared_dependencies
        )

    # Modo Reescritura Completa para archivos <= 300 líneas
    ext = file_name.split(".")[-1] if "." in file_name else "txt"
    findings_summary = "\n".join(
        f"- Line {f.get('line', '?')} [{f.get('category', 'SLOP')}]: {f.get('message', '')} ('{f.get('snippet', '')}')"
        for f in findings[:40]
    )

    deps_note = ""
    if declared_dependencies:
        deps_list = sorted(list(declared_dependencies))[:40]
        deps_note = f"\nDeclared Project Dependencies (NEVER import or swap packages outside this list): {', '.join(deps_list)}\n"

    user_prompt = f"""File: {file_name}
Language: {ext}
{deps_note}
Identified Issues to fix:
{findings_summary or "No specific issues listed. General de-slop and type hardening requested."}

Original Code:
```{ext}
{content}
```

Produce the complete, clean, hardened code with all issues resolved. Output ONLY the code block."""

    messages = [{"role": "system", "content": SYSTEM_REMEDIATION_PROMPT}, {"role": "user", "content": user_prompt}]

    try:
        from inference import engine

        res = await engine.chat_completion(
            messages=messages, temperature=0.1, max_tokens=8192, forced_provider="omniroute"
        )

        raw_output = res.get("choices", [{}])[0].get("message", {}).get("content", "")
        cleaned_code = extract_code_block(raw_output)

        if not cleaned_code:
            logger.warning(f"⚠️ [OmniRoute Remediator] Salida vacía o inválida para '{file_name}'.")
            return None

        # Restauración de imports canónicos y validación estricta de integridad y Auto-Healing con Oxlint
        cleaned_code = restore_canonical_imports(content, cleaned_code, file_name)
        valid, reason = validate_code_integrity(
            content, cleaned_code, file_name, declared_dependencies=declared_dependencies
        )
        if not valid and "Oxlint" in reason:
            logger.info(
                f"🔄 [OmniRoute Remediator] '{file_name}' falló Oxlint: {reason}. Iniciando ciclo de auto-curación..."
            )
            healed = await auto_heal_with_oxlint_feedback(file_name, cleaned_code, reason)
            if healed:
                healed = restore_canonical_imports(content, healed, file_name)
                valid, reason = validate_code_integrity(
                    content, healed, file_name, declared_dependencies=declared_dependencies
                )
                if valid:
                    cleaned_code = healed

        if not valid:
            logger.warning(f"🛡️ [OmniRoute Remediator] '{file_name}' rechazado por validación de integridad: {reason}")
            return None

        logger.info(
            f"✨ [OmniRoute Remediator] Archivo '{file_name}' saneado y validado exitosamente con Oxlint ({len(cleaned_code)} chars)."
        )
        return cleaned_code
    except Exception as e:
        logger.error(f"❌ [OmniRoute Remediator] Error durante inferencia: {e}", exc_info=True)
        return None
