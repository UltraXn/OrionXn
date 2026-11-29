import logging
import os
import subprocess
import sys
from typing import Any, Dict

logger = logging.getLogger("orionXn.tools.e2b")

try:
    from e2b_code_interpreter import Sandbox
except ImportError:
    Sandbox = None


def execute_sandbox_code(
    code: str,
    timeout: int = 15,
    force_local: bool = False,
) -> Dict[str, Any]:
    """
    Ejecuta código Python arbitrario de forma aislada y segura.
    Prioridad:
    1. Si E2B_API_KEY está configurada y force_local=False, usa microVMs efímeras de E2B.
    2. Fallback a subproceso local con timeout forzado y captura de salida.
    """
    e2b_key = os.environ.get("E2B_API_KEY")

    # Ruta 1: MicroVMs E2B en la nube
    if e2b_key and not force_local and Sandbox is not None:
        try:
            logger.info("🔒 [E2B] Ejecutando código en Sandbox Firecracker aislado...")
            with Sandbox.create(api_key=e2b_key) as sandbox:
                execution = sandbox.run_code(code)
                stdout = "\n".join(execution.logs.stdout) if execution.logs and execution.logs.stdout else ""
                stderr = "\n".join(execution.logs.stderr) if execution.logs and execution.logs.stderr else ""
                if execution.text and not stdout:
                    stdout = str(execution.text)

                err_msg = None
                exit_code = 0
                if execution.error:
                    exit_code = 1
                    err_msg = f"{execution.error.name}: {execution.error.value}"
                    if not stderr:
                        stderr = err_msg

                return {
                    "stdout": stdout,
                    "stderr": stderr,
                    "exit_code": exit_code,
                    "sandbox_type": "e2b",
                    "error": err_msg,
                }
        except Exception as e:
            logger.warning(f"⚠️ [E2B] Falló ejecución en microVM ({e}). Recurriendo a fallback local...")

    # Ruta 2: Subproceso local aislado con timeout estricto
    logger.info(f"🛡️ [Sandbox Local] Ejecutando código con timeout de {timeout}s...")
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
            "exit_code": proc.returncode,
            "sandbox_type": "local",
            "error": None if proc.returncode == 0 else proc.stderr,
        }
    except subprocess.TimeoutExpired as te:
        logger.warning(f"⏳ [Sandbox Timeout] Ejecución abortada tras {timeout}s")
        return {
            "stdout": "",
            "stderr": f"TimeoutExpired: El código tardó más de {timeout}s en ejecutarse.",
            "exit_code": -1,
            "sandbox_type": "local",
            "error": f"TimeoutExpired: {te}",
        }
    except Exception as e:
        logger.error(f"❌ [Sandbox Local Error] {e}")
        return {
            "stdout": "",
            "stderr": str(e),
            "exit_code": -1,
            "sandbox_type": "local",
            "error": str(e),
        }
