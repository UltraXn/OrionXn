"""Motor de reparación para Orion: diagnostica y PROPONE un arreglo; nunca escribe en el repo.

Directiva cardinal (§10.3 y Q12 de docs/judgment_day_ai_design.md; CLAUDE.md: nada irreversible sin un
"dale" de Nero):
- Solo propone: devuelve el diff unificado del arreglo. Aplicarlo es una decisión humana.
- Estricto principio de reparación: NADA de mejoras, refactors ni nuevas funcionalidades.
  Solo repara el fallo/excepción exacto para restaurar el funcionamiento.
- Blindaje anti-bucle: máximo de 2 intentos por firma de error para prevenir bucles infinitos.
- Validación TDD en sandbox: `verified` es True solo si un test de verificación corrió y pasó.
"""

from __future__ import annotations

import ast
import difflib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .backends import OmniRouteBackend, ReviewBackend


@dataclass
class RepairResult:
    success: bool
    file: str = ""
    diff: str = ""
    explanation: str = ""
    error: str = ""
    attempts: int = 1
    verified: bool = False  # True solo si un test de verificación corrió y pasó en el sandbox

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "file": self.file,
            "diff": self.diff,
            "explanation": self.explanation,
            "error": self.error,
            "attempts": self.attempts,
            "verified": self.verified,
        }


def _safe_subpath(root: Path, rel_path: str | None) -> Path | None:
    """Valida y resuelve una ruta relativa asegurando que no escape de root."""
    if not rel_path:
        return None
    raw = str(rel_path).strip()
    if not raw:
        return None
    candidate_path = Path(raw)
    if candidate_path.is_absolute() or candidate_path.drive or raw.startswith(("/", "\\")):
        return None
    try:
        resolved_root = root.resolve()
        candidate = (resolved_root / candidate_path).resolve()
        if candidate.is_relative_to(resolved_root):
            return candidate
        return None
    except (ValueError, RuntimeError):
        return None


class AutoRepairEngine:
    """Motor de auto-reparación autónoma para fallos de Orion."""

    def __init__(
        self,
        repo_root: Path | None = None,
        backend: ReviewBackend | None = None,
        max_attempts: int = 2,
    ):
        self.repo_root = Path(repo_root) if repo_root is not None else Path.cwd()
        self.backend = backend or OmniRouteBackend()
        self.max_attempts = max_attempts
        self._attempts_counter: dict[str, int] = {}

    def _compute_error_signature(self, error_trace: str) -> str:
        """Extrae una firma concisa y estable del fallo."""
        lines = [line.strip() for line in error_trace.strip().split("\n") if line.strip()]
        if not lines:
            return "UnknownError"
        # Tomar la última línea que suele ser el tipo de excepción
        return lines[-1][:120]

    def _run_verification(
        self,
        sandbox_dir: Path,
        verification_test: str | None = None,
    ) -> tuple[bool, str]:
        """Ejecuta la verificación en el sandbox temporal."""
        if not verification_test:
            return True, "OK"

        test_path = _safe_subpath(sandbox_dir, verification_test)
        if not test_path or not test_path.exists():
            return True, "Test no encontrado en sandbox; verificación omitida"

        cmd = [
            sys.executable,
            "-m",
            "pytest",
            str(test_path),
            "-q",
        ]

        env = os.environ.copy()
        env["PYTHONPATH"] = str(sandbox_dir)

        try:
            res = subprocess.run(
                cmd,
                cwd=str(sandbox_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=30,
            )
            if res.returncode == 0:
                return True, "OK"
            return False, f"pytest falló con código {res.returncode}:\n{res.stdout}\n{res.stderr}"
        except Exception as e:
            return False, f"Excepción ejecutando verificación: {e}"

    async def repair_file(
        self,
        relative_path: str,
        error_trace: str,
        verification_test: str | None = None,
    ) -> RepairResult:
        """Diagnostica el fallo, genera el parche mínimo, lo valida en sandbox y devuelve el diff propuesto."""
        safe_target = _safe_subpath(self.repo_root, relative_path)
        if safe_target is None:
            return RepairResult(
                success=False,
                file=str(relative_path),
                error="Ruta de archivo fuera del repositorio no permitida",
            )

        norm_path = relative_path.replace("\\", "/").strip("/")

        safe_test_repo: Path | None = None
        if verification_test is not None:
            safe_test_repo = _safe_subpath(self.repo_root, verification_test)
            if safe_test_repo is None:
                return RepairResult(
                    success=False,
                    file=norm_path,
                    error="Ruta de test de verificación inválida",
                )

        target_file = safe_target

        if not target_file.exists():
            return RepairResult(
                success=False,
                file=norm_path,
                error=f"Archivo objetivo no encontrado: {norm_path}",
            )

        sig = self._compute_error_signature(error_trace)
        current_attempts = self._attempts_counter.get(sig, 0)

        if current_attempts >= self.max_attempts:
            return RepairResult(
                success=False,
                file=norm_path,
                error=f"Límite de reintentos ({self.max_attempts}) alcanzado para el error '{sig}'. Abortando para evitar bucle.",
                attempts=current_attempts,
            )

        self._attempts_counter[sig] = current_attempts + 1

        try:
            current_code = target_file.read_text(encoding="utf-8")
        except Exception as e:
            return RepairResult(
                success=False,
                file=norm_path,
                error=f"No se pudo leer el archivo: {e}",
                attempts=self._attempts_counter[sig],
            )

        # 1. Construir prompt para reparación estricta (sin mejoras, solo fix)
        prompt = (
            "Eres el motor de auto-reparación (Self-Healing) de OrionXn.\n"
            "Se ha producido el siguiente fallo en un archivo del sistema:\n\n"
            f"Archivo: {norm_path}\n"
            f"Error / Traceback:\n{error_trace}\n\n"
            f"Código actual del archivo:\n```python\n{current_code}\n```\n\n"
            "DIRECTIVA ESTRICTA DEL CREADOR:\n"
            "1. NO agregues mejoras, NO refactorices, NO añadas nuevas funcionalidades ni cambies la arquitectura.\n"
            "2. SOLO repara el fallo exacto para que el código vuelva a funcionar y no ocurra el error.\n"
            "3. Devuelve tu respuesta estrictamente en formato JSON con la siguiente estructura:\n"
            "{\n"
            '  "explanation": "breve resumen técnico en español del arreglo exacto",\n'
            '  "fixed_content": "el código completo corregido del archivo (sin bloques markdown ni backticks)"\n'
            "}"
        )

        try:
            raw_resp = await self.backend.generate_review(prompt)
        except Exception as e:
            return RepairResult(
                success=False,
                file=norm_path,
                error=f"El backend de inferencia falló: {e}",
                attempts=self._attempts_counter[sig],
            )

        # 2. Parsear y sanear respuesta JSON
        raw_clean = raw_resp.strip()
        if raw_clean.startswith("```"):
            lines = raw_clean.split("\n")
            if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
                raw_clean = "\n".join(lines[1:-1]).strip()

        try:
            data = json.loads(raw_clean)
            explanation = str(data.get("explanation", "Reparación autónoma aplicada")).strip()
            fixed_content = str(data.get("fixed_content", "")).strip()
        except Exception as jde:
            return RepairResult(
                success=False,
                file=norm_path,
                error=f"Respuesta JSON inválida del modelo: {jde}",
                attempts=self._attempts_counter[sig],
            )

        if not fixed_content:
            return RepairResult(
                success=False,
                file=norm_path,
                error="El modelo devolvió un contenido vacío.",
                attempts=self._attempts_counter[sig],
            )

        # 3. Validación de sintaxis Python antes de sandbox
        if norm_path.endswith(".py"):
            try:
                ast.parse(fixed_content)
            except SyntaxError as se:
                return RepairResult(
                    success=False,
                    file=norm_path,
                    error=f"El código propuesto tiene errores de sintaxis: {se}",
                    attempts=self._attempts_counter[sig],
                )

        # 4. Verificación en Sandbox aislado
        with tempfile.TemporaryDirectory(prefix="orion_healing_") as temp_dir:
            sandbox_dir = Path(temp_dir)

            # Copiar archivos relevantes
            dest_file = sandbox_dir / norm_path
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            dest_file.write_text(fixed_content, encoding="utf-8")

            if verification_test:
                safe_test_sandbox = _safe_subpath(sandbox_dir, verification_test)
                if safe_test_sandbox is None:
                    return RepairResult(
                        success=False,
                        file=norm_path,
                        error="Ruta de test de verificación inválida",
                        attempts=self._attempts_counter[sig],
                    )
                src_test = safe_test_repo or _safe_subpath(self.repo_root, verification_test)
                if src_test is not None and src_test.exists():
                    safe_test_sandbox.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_test, safe_test_sandbox)

            test_ran = bool(verification_test) and (sandbox_dir / verification_test).exists()
            passed, v_msg = self._run_verification(sandbox_dir, verification_test)
            if not passed:
                return RepairResult(
                    success=False,
                    file=norm_path,
                    error=f"La verificación falló en el sandbox: {v_msg}",
                    attempts=self._attempts_counter[sig],
                )

        # 5. Diff propuesto (el archivo original no se toca; aplicarlo lo decide Nero)
        old_lines = current_code.split("\n")
        new_lines = fixed_content.split("\n")
        diff_lines = list(
            difflib.unified_diff(
                old_lines,
                new_lines,
                fromfile=f"a/{norm_path}",
                tofile=f"b/{norm_path}",
                lineterm="",
            )
        )
        diff_text = "\n".join(diff_lines)

        return RepairResult(
            success=True,
            file=norm_path,
            diff=diff_text,
            explanation=explanation,
            attempts=self._attempts_counter[sig],
            verified=test_ran,
        )
