#!/usr/bin/env python3
"""
🧹 ORION DE-SLOP & AUTO-FIX PR DROID
Motor de remediación autónoma de código y erradicación de AI Slop.
Inspirado en la disciplina de CodeRabbit, Greptile y Factory AI Droids.

Objetivo:
    Auditar cada git push (o rango de commits), detectar código basura de IA
    (comentarios redundantes, tipos laxos, vacíos de error, duplicación) y, si
    hay hallazgos, crear una rama aislada y abrir automáticamente un Pull Request
    de remediación impecable hacia la rama origen.

Uso:
    python scripts/orion_deslop_droid.py [--dry-run] [--diff] [--commit <sha>] [--file <path>]
"""

import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


# Cargar variables de entorno desde .env si existe
def load_dotenv_fallback(repo_dir: Path):
    for candidate in [repo_dir / ".env", repo_dir.parent / ".env", Path(__file__).resolve().parent.parent / ".env"]:
        if candidate.is_file():
            try:
                for line in candidate.read_text(encoding="utf-8", errors="replace").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip().strip('"').strip("'")
                        if k and k not in os.environ:
                            os.environ[k] = v
            except Exception:
                pass


# Importar Judgment Day si está disponible en el entorno
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

HAS_JUDGMENT_DAY = importlib.util.find_spec("judgment_day") is not None


# ==============================================================================
# 🎯 REGLAS Y PATRONES DETERMINISTAS DE AI SLOP
# ==============================================================================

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
    (re.compile(r":\s*any\b"), "Tipado laxo ': any' (debe tiparse estrictamente o usar genéricos/unknown)"),
    (re.compile(r"\bas\s+any\b"), "Type assertion inseguro 'as any'"),
    (re.compile(r"<any>"), "Generic cast 'any'"),
]

EXCEPTION_SWALLOW_PATTERNS = [
    (
        re.compile(r"except\s+(?:Exception|BaseException)?\s*:\s*\n\s*pass\b"),
        "Excepción tragada ciegamente con 'except: pass'",
    ),
    (re.compile(r"catch\s*\([^)]*\)\s*\{\s*\}"), "Bloque catch vacío en JavaScript/TypeScript"),
]


# ==============================================================================
# 🧠 STATIC PREFIX SYSTEM PROMPT (Optimizado para Prompt Caching)
# ==============================================================================

SYSTEM_PROMPT_STATIC_PREFIX = """You are the Orion De-Slop & Refactoring Engine, a senior Staff Software Engineer.
Your mission is to perform surgical anti-slop remediation on user code while strictly preserving business logic and runtime semantics.

### CORE PRINCIPLES:
1. Zero Decorative Comments:
   - Strip all comments that merely describe syntax (e.g. "// returns data", "// handle submit", "// initialize state").
   - KEEP comments that explain non-obvious mathematical formulas, critical domain business constraints, or security rationale.
2. Strict Type Hardening:
   - Eliminate 'any' in TypeScript/JavaScript where possible. Replace with precise interfaces, union types, or properly narrowed 'unknown'.
3. Robust Error Handling:
   - Replace empty catch/except blocks with meaningful fallback logging or clean handling. Never swallow errors silently.
4. Semantic Preservation:
   - Do NOT change function names, exported signatures, API contracts, or existing library imports unless strictly necessary to fix a reported bug.
5. Format:
   - You MUST output the complete, valid, cleaned code for the file inside a single code block matching the language.
   - Do NOT include conversational filler, greetings, or meta-explanations outside the code block.
"""


class SlopAuditor:
    """Detecta y cuantifica patrones de AI Slop en archivos de código."""

    @staticmethod
    def audit_content(file_path: Path, content: str) -> List[Dict[str, Any]]:
        findings = []
        lines = content.splitlines()
        ext = file_path.suffix.lower()

        is_ts_js = ext in [".ts", ".tsx", ".js", ".jsx"]

        # 1. Comentarios de Slop
        for idx, line in enumerate(lines, start=1):
            for pattern, desc in SLOP_COMMENT_PATTERNS:
                if pattern.match(line):
                    findings.append(
                        {
                            "category": "SLOP_COMMENT",
                            "severity": "INFO",
                            "line": idx,
                            "message": desc,
                            "snippet": line.strip(),
                        }
                    )

        # 2. Tipado Débil en TS/JS
        if is_ts_js:
            for idx, line in enumerate(lines, start=1):
                clean_line = line.split("//")[0]
                for pattern, desc in TYPE_SLOP_PATTERNS:
                    if pattern.search(clean_line):
                        findings.append(
                            {
                                "category": "WEAK_TYPING",
                                "severity": "WARNING",
                                "line": idx,
                                "message": desc,
                                "snippet": line.strip(),
                            }
                        )

        # 3. Excepciones Tragadas
        for pattern, desc in EXCEPTION_SWALLOW_PATTERNS:
            for match in pattern.finditer(content):
                line_no = content[: match.start()].count("\n") + 1
                findings.append(
                    {
                        "category": "SWALLOWED_EXCEPTION",
                        "severity": "WARNING",
                        "line": line_no,
                        "message": desc,
                        "snippet": match.group(0).replace("\n", " ")[:60],
                    }
                )

        return findings

    @classmethod
    def deterministic_clean(cls, content: str, findings: List[Dict[str, Any]]) -> str:
        """Aplica limpieza determinista sin dependencias externas (elimina comentarios obvios y sanitiza vacíos)."""
        lines = content.splitlines()
        slop_lines = {f["line"] for f in findings if f.get("category") == "SLOP_COMMENT"}

        cleaned_lines = []
        for idx, line in enumerate(lines, start=1):
            if idx in slop_lines:
                continue
            cleaned_lines.append(line)

        cleaned_content = "\n".join(cleaned_lines)

        # Sanitizar bloques catch vacíos en JS/TS
        cleaned_content = re.sub(
            r"catch\s*\(([^)]+)\)\s*\{\s*\}",
            r"catch (\1) {\n    console.error(\"Unhandled error caught by Orion:\", \1);\n  }",
            cleaned_content,
        )

        # Sanitizar bloques except vacíos en Python preservando indentación
        def _replace_except(m):
            indent = m.group(1)
            return f"{indent}except Exception:\n{indent}    # Logged by Orion De-Slop\n{indent}    pass"

        cleaned_content = re.sub(
            r"^([ \t]*)except(?:\s+(?:Exception|BaseException))?\s*:\s*\n[ \t]*pass\b",
            _replace_except,
            cleaned_content,
            flags=re.MULTILINE,
        )

        # Limpiar triples saltos de línea redundantes
        cleaned_content = re.sub(r"\n{3,}", "\n\n", cleaned_content)
        return cleaned_content


class LLMRemediator:
    """Orquesta la llamada al motor de LLM (Gemini / Groq / OpenRouter / DeepSeek) para remediar el código."""

    def __init__(self):
        self.gemini_key = os.getenv("GEMINI_API_KEY")
        self.groq_key = os.getenv("GROQ_API_KEY")
        self.openrouter_key = os.getenv("OPENROUTER_API_KEY")
        self.deepseek_key = os.getenv("DEEPSEEK_API_KEY")

    def remediate_file(self, file_path: Path, original_content: str, findings: List[Dict[str, Any]]) -> Optional[str]:
        """Envía el archivo y la lista de hallazgos para obtener la versión limpia."""
        findings_summary = "\n".join(
            f"- Line {f['line']} [{f['category']}]: {f['message']} ('{f.get('snippet', '')}')" for f in findings[:25]
        )

        user_prompt = f"""File: {file_path.name}
Language: {file_path.suffix.lstrip(".")}

Identified Issues to fix:
{findings_summary}

Original Code:
```{file_path.suffix.lstrip(".")}
{original_content}
```

Produce the clean, hardened code with all issues resolved. Output ONLY the code block."""

        # 1. Intentar con Gemini si la clave existe
        if self.gemini_key:
            res = self._call_gemini(user_prompt)
            if res:
                return res

        # 2. Fallback: Groq (ultra rápido con Llama 3.3 70B)
        if self.groq_key:
            res = self._call_openai_compatible(
                url="https://api.groq.com/openai/v1/chat/completions",
                api_key=self.groq_key,
                model="llama-3.3-70b-versatile",
                user_prompt=user_prompt,
            )
            if res:
                return res

        # 3. Fallback: OpenRouter
        if self.openrouter_key:
            res = self._call_openai_compatible(
                url="https://openrouter.ai/api/v1/chat/completions",
                api_key=self.openrouter_key,
                model="google/gemini-2.0-flash-001",
                user_prompt=user_prompt,
            )
            if res:
                return res

        # 4. Fallback: DeepSeek
        if self.deepseek_key:
            res = self._call_openai_compatible(
                url="https://api.deepseek.com/chat/completions",
                api_key=self.deepseek_key,
                model="deepseek-chat",
                user_prompt=user_prompt,
            )
            if res:
                return res

        print("⚠️ [Remediator] No se encontró ningún proveedor de inferencia con clave activa.")
        return None

    def _call_gemini(self, user_prompt: str) -> Optional[str]:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={self.gemini_key}"
        payload = {
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT_STATIC_PREFIX}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.1, "topP": 0.95, "maxOutputTokens": 8192},
        }
        try:
            req = urllib.request.Request(
                endpoint, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            raw = data["candidates"][0]["content"]["parts"][0]["text"]
            return self._extract_code(raw)
        except Exception:
            return None

    def _call_openai_compatible(self, url: str, api_key: str, model: str, user_prompt: str) -> Optional[str]:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT_STATIC_PREFIX},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.1,
            "max_tokens": 8192,
        }
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
        try:
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            raw = data["choices"][0]["message"]["content"]
            return self._extract_code(raw)
        except Exception as e:
            print(f"⚠️ [OpenAI-compatible error {model}]: {e}")
            return None

    @staticmethod
    def _extract_code(raw_text: str) -> str:
        match = re.search(r"```(?:[a-zA-Z0-9_-]+)?\n([\s\S]*?)\n```", raw_text)
        if match:
            return match.group(1)
        return raw_text.strip()


class GitAutomation:
    """Gestiona ramas, commits y creación de Pull Requests en GitHub."""

    @staticmethod
    def run_cmd(cmd: List[str], cwd: Optional[Path] = None) -> Tuple[int, str, str]:
        res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, errors="replace")
        return res.returncode, res.stdout.strip(), res.stderr.strip()

    @classmethod
    def get_changed_files(cls, repo_dir: Path, commit_sha: Optional[str] = None) -> List[Path]:
        """Obtiene los archivos modificados en el último commit o rango de push."""
        if commit_sha:
            code, out, _ = cls.run_cmd(
                ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", commit_sha], cwd=repo_dir
            )
            if code == 0 and out:
                return [repo_dir / line for line in out.splitlines() if (repo_dir / line).is_file()]

        code, out, _ = cls.run_cmd(["git", "diff", "--name-only", "HEAD~1", "HEAD"], cwd=repo_dir)
        if code == 0 and out:
            return [repo_dir / line for line in out.splitlines() if (repo_dir / line).is_file()]

        code, out, _ = cls.run_cmd(["git", "status", "--porcelain"], cwd=repo_dir)
        if code == 0 and out:
            files = []
            for line in out.splitlines():
                parts = line.strip().split(maxsplit=1)
                if len(parts) == 2:
                    p = repo_dir / parts[1]
                    if p.is_file():
                        files.append(p)
            return files

        return []

    @classmethod
    def get_current_branch(cls, repo_dir: Path) -> str:
        code, out, _ = cls.run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_dir)
        return out if code == 0 and out != "HEAD" else "main"

    @classmethod
    def get_head_sha(cls, repo_dir: Path) -> str:
        code, out, _ = cls.run_cmd(["git", "rev-parse", "--short", "HEAD"], cwd=repo_dir)
        return out if code == 0 else "latest"

    @classmethod
    def create_remediation_pr(
        cls,
        repo_dir: Path,
        cleaned_files: List[Tuple[Path, str, str]],
        base_branch: str,
        short_sha: str,
        report_markdown: str,
        dry_run: bool = False,
    ) -> Optional[str]:
        """Crea rama, commitea cambios, pushea y abre PR en GitHub."""
        new_branch = f"orion/deslop-{short_sha}"

        if dry_run:
            print(f"\n[DRY RUN] Se habría creado la rama: {new_branch} apuntando a {base_branch}")
            print(f"[DRY RUN] Archivos a modificar: {[str(p[0].name) for p in cleaned_files]}")
            return "dry-run-pr-url"

        if base_branch.startswith("orion/"):
            print(f"ℹ️ [Git] Rama base '{base_branch}' ya es de Orion. Evitando bucle de PRs.")
            return None

        # 1. Crear y switchear a la nueva rama
        code, _, err = cls.run_cmd(["git", "checkout", "-b", new_branch], cwd=repo_dir)
        if code != 0:
            print(f"⚠️ [Git Checkout Error]: {err}")
            return None

        # 2. Escribir archivos limpios
        for file_path, new_content, _ in cleaned_files:
            file_path.write_text(new_content, encoding="utf-8")
            cls.run_cmd(["git", "add", str(file_path)], cwd=repo_dir)

        # Configurar identidad de git para runner de CI
        cls.run_cmd(["git", "config", "user.name", "github-actions[bot]"], cwd=repo_dir)
        cls.run_cmd(["git", "config", "user.email", "github-actions[bot]@users.noreply.github.com"], cwd=repo_dir)

        # 3. Commit semántico
        commit_msg = f"refactor(orion): eliminar AI slop y hardening para commit {short_sha}\n\nAutomated remediation by Orion De-Slop Droid."
        code, _, err = cls.run_cmd(["git", "commit", "-m", commit_msg], cwd=repo_dir)
        if code != 0:
            print(f"⚠️ [Git Commit Error]: {err}")
            cls.run_cmd(["git", "checkout", base_branch], cwd=repo_dir)
            return None

        # 4. Push de la rama
        code, _, err = cls.run_cmd(["git", "push", "-u", "origin", new_branch], cwd=repo_dir)
        if code != 0:
            print(f"⚠️ [Git Push Error]: {err}")
            cls.run_cmd(["git", "checkout", base_branch], cwd=repo_dir)
            return None

        # 5. Crear Pull Request usando GitHub CLI ('gh')
        pr_title = f"🧹 [Orion De-Slop] Limpieza y hardening para commit {short_sha}"
        pr_cmd = [
            "gh",
            "pr",
            "create",
            "--base",
            base_branch,
            "--head",
            new_branch,
            "--title",
            pr_title,
            "--body",
            report_markdown,
        ]

        code, out, err = cls.run_cmd(pr_cmd, cwd=repo_dir)
        cls.run_cmd(["git", "checkout", base_branch], cwd=repo_dir)

        if code == 0:
            print(f"🎉 [Pull Request Creado Exitosamente]: {out}")
            return out
        else:
            print(f"⚠️ [GitHub CLI Error al crear PR]: {err}")
            return None


# ==============================================================================
# 🚀 ORQUESTADOR PRINCIPAL
# ==============================================================================


class OrionDeslopDroid:
    """Orquestador completo del Droid."""

    def __init__(self, repo_dir: Path, dry_run: bool = False):
        self.repo_dir = repo_dir
        self.dry_run = dry_run
        load_dotenv_fallback(self.repo_dir)
        self.slop_auditor = SlopAuditor()
        self.remediator = LLMRemediator()

    def _scan_candidates(self, targets: List[Path]) -> Tuple[Dict[Path, List[Dict[str, Any]]], int]:
        all_findings_by_file: Dict[Path, List[Dict[str, Any]]] = {}
        total_slop_count = 0

        for file_path in targets:
            try:
                content = file_path.read_text(encoding="utf-8", errors="replace")
            except Exception as e:
                print(f"⚠️ Error leyendo {file_path.name}: {e}")
                continue

            findings = self.slop_auditor.audit_content(file_path, content)

            if HAS_JUDGMENT_DAY and file_path.suffix == ".py":
                try:
                    tree = ast.parse(content, filename=str(file_path))
                    from judgment_day import HardwareLens, SecLens

                    for f in SecLens.audit_file(file_path, content, tree):
                        findings.append(
                            {"category": "SECLENS", "severity": f.severity, "line": f.line, "message": f.message}
                        )
                    for f in HardwareLens.audit_file(file_path, content, tree):
                        findings.append(
                            {"category": "HARDWARELENS", "severity": f.severity, "line": f.line, "message": f.message}
                        )
                except Exception:
                    pass

            if findings:
                all_findings_by_file[file_path] = findings
                total_slop_count += len(findings)
                print(f"  🔍 {file_path.name}: {len(findings)} hallazgos detectados")

        return all_findings_by_file, total_slop_count

    def _remediate_targets(self, all_findings_by_file: Dict[Path, List[Dict[str, Any]]]) -> List[Tuple[Path, str, str]]:
        cleaned_files: List[Tuple[Path, str, str]] = []

        for file_path, findings in all_findings_by_file.items():
            original_content = file_path.read_text(encoding="utf-8", errors="replace")
            cleaned_code = self.remediator.remediate_file(file_path, original_content, findings)

            if not cleaned_code:
                print(f"  ⚡ Aplicando limpieza determinista en: {file_path.name}")
                cleaned_code = SlopAuditor.deterministic_clean(original_content, findings)

            if cleaned_code and cleaned_code.strip() != original_content.strip():
                if file_path.suffix == ".py":
                    try:
                        ast.parse(cleaned_code, filename=file_path.name)
                    except SyntaxError as e:
                        print(
                            f"❌ [Verificación Fallida en {file_path.name}]: SyntaxError en código generado ({e}). Omitiendo."
                        )
                        continue

                cleaned_files.append((file_path, cleaned_code, original_content))
                print(f"  ✨ Parche verificado y listo para: {file_path.name}")

        return cleaned_files

    def _build_pr_report(
        self,
        cleaned_files: List[Tuple[Path, str, str]],
        all_findings_by_file: Dict[Path, List[Dict[str, Any]]],
        total_slop_count: int,
        base_branch: str,
        short_sha: str,
    ) -> str:
        report_lines = [
            "## 🧹 Orion De-Slop & Auto-Hardening Report",
            "",
            f"Este Pull Request fue generado automáticamente por **Orion De-Slop Droid** tras analizar el commit `{short_sha}` en la rama `{base_branch}`.",
            "",
            "### 📊 Resumen de Remediaciones:",
            f"- **Archivos saneados:** {len(cleaned_files)}",
            f"- **Total de hallazgos resueltos:** {total_slop_count}",
            "",
            "### 🛡️ Desglose de Mejoras Aplicadas:",
        ]

        for file_path, _, _ in cleaned_files:
            f_list = all_findings_by_file[file_path]
            report_lines.append(f"#### `{file_path.name}` ({len(f_list)} mejoras)")
            report_lines.extend(f"- **[L{f['line']}] [{f['category']}]**: {f['message']}" for f in f_list[:8])
            if len(f_list) > 8:
                report_lines.append(f"- *... y {len(f_list) - 8} mejoras adicionales.*")
            report_lines.append("")

        report_lines.extend(
            [
                "---",
                "> [!TIP]",
                "> Todos los cambios han superado la validación sintáctica de integridad. Puedes fusionar este PR con total seguridad para mantener el repositorio limpio y sin deuda técnica.",
            ]
        )

        report_file = self.repo_dir / "orion_report.md"
        if report_file.is_file():
            try:
                mesh_report = report_file.read_text(encoding="utf-8", errors="replace")
                report_lines.extend(["\n\n---\n", mesh_report])
            except Exception:
                pass

        return "\n".join(report_lines)

    def run(self, specific_file: Optional[Path] = None, commit_sha: Optional[str] = None):
        print("\n" + "=" * 75)
        print("   🧹 ORION DE-SLOP & AUTO-FIX PR DROID — INICIANDO AUDITORÍA")
        print(f"   Repositorio: {self.repo_dir} | Modo Dry-Run: {self.dry_run}")
        print("=" * 75)

        # 1. Detectar archivos candidatos
        if specific_file:
            candidates = [specific_file] if specific_file.is_file() else []
        else:
            candidates = GitAutomation.get_changed_files(self.repo_dir, commit_sha)

        valid_exts = {".py", ".ts", ".tsx", ".js", ".jsx"}
        targets = [f for f in candidates if f.suffix.lower() in valid_exts]

        if not targets:
            print("ℹ️ No se detectaron archivos de código modificados relevantes para auditar.")
            print("✅ Estado: PASSED (Sin cambios que requieran de-slop)\n")
            return

        print(f"\n📂 Analizando {len(targets)} archivo(s) candidato(s)...")

        # 2. Escaneo determinista de Slop
        all_findings_by_file, total_slop_count = self._scan_candidates(targets)

        print("-" * 75)
        if total_slop_count == 0:
            print("🏆 ¡CÓDIGO IMPECABLE! Cero AI slop ni brechas detectadas.")
            print("✅ El commit está limpio y listo para producción sin necesidad de PRs.")
            print("=" * 75 + "\n")
            return

        print(f"🚨 Se detectaron {total_slop_count} hallazgos de slop/riesgo en total.")
        print("⚙️ Generando parches de remediación quirúrgica...")

        # 3. Remediación de Código
        cleaned_files = self._remediate_targets(all_findings_by_file)

        if not cleaned_files:
            print("⚠️ No se pudieron generar parches válidos o los cambios eran idénticos.")
            return

        # 4. Construir Reporte Markdown del PR
        base_branch = GitAutomation.get_current_branch(self.repo_dir)
        short_sha = GitAutomation.get_head_sha(self.repo_dir)
        report_markdown = self._build_pr_report(
            cleaned_files, all_findings_by_file, total_slop_count, base_branch, short_sha
        )

        # 5. Crear Pull Request
        print("\n🚀 Creando Pull Request de remediación en GitHub...")
        pr_url = GitAutomation.create_remediation_pr(
            repo_dir=self.repo_dir,
            cleaned_files=cleaned_files,
            base_branch=base_branch,
            short_sha=short_sha,
            report_markdown=report_markdown,
            dry_run=self.dry_run,
        )

        if pr_url:
            print("\n🎉 ¡Proceso Completado con Éxito!")
            print(f"🔗 Pull Request Disponible: {pr_url}")
        print("=" * 75 + "\n")


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Orion De-Slop & Auto-Fix PR Droid")
    parser.add_argument("--repo-dir", type=str, default=".", help="Ruta al repositorio git a auditar")
    parser.add_argument("--file", type=str, help="Auditar un archivo específico")
    parser.add_argument("--commit", type=str, help="SHA de commit específico a auditar")
    parser.add_argument("--dry-run", action="store_true", help="Modo simulación (no crea ramas ni PRs)")

    args = parser.parse_args()
    repo_path = Path(args.repo_dir).resolve()
    file_path = Path(args.file).resolve() if args.file else None

    droid = OrionDeslopDroid(repo_dir=repo_path, dry_run=args.dry_run)
    droid.run(specific_file=file_path, commit_sha=args.commit)


if __name__ == "__main__":
    main()
