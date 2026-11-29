import logging
import re
import shutil
import subprocess
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

from orion_tools.e2b_sandbox import execute_sandbox_code

logger = logging.getLogger("orionXn.initiative.ghost_contributor")


def _ensure_worktrees_excluded(repo_path: Path) -> None:
    """Asegura que el directorio .worktrees/ esté ignorado en el repositorio."""
    git_dir = repo_path / ".git"
    if git_dir.is_file():
        try:
            content = git_dir.read_text(encoding="utf-8").strip()
            if content.startswith("gitdir:"):
                raw_path = content.split("gitdir:", 1)[1].strip()
                target = Path(raw_path)
                git_dir = target if target.is_absolute() else (repo_path / target).resolve()
        except Exception as err:
            logger.debug("No se pudo resolver gitdir: %s", err)
            return

    exclude_file = git_dir / "info" / "exclude"
    try:
        exclude_file.parent.mkdir(parents=True, exist_ok=True)
        current = exclude_file.read_text(encoding="utf-8") if exclude_file.exists() else ""
        if ".worktrees" not in current:
            with open(exclude_file, "a", encoding="utf-8") as f:
                f.write("\n.worktrees/\n")
    except Exception as exc:
        logger.debug("No se pudo escribir en .git/info/exclude: %s", exc)


class GhostContributor:
    """
    Agente autónomo de reparación de código y remediación CI/CD (Ghost Contributor).
    Aísla las ejecuciones en sandbox (E2B o fallback seguro) y asegura que nunca
    se realicen mutaciones ciegas ni push directo a main.
    Soporta aislamiento físico de ramas efímeras mediante Git Worktrees.
    """

    def generate_fix_branch_name(self, issue_slug: str) -> str:
        slug = re.sub(r"[^a-zA-Z0-9]+", "-", issue_slug.strip().lower()).strip("-")
        uid = uuid.uuid4().hex[:6]
        return f"fix/auto-{slug}-{uid}"

    def validate_patch_code(self, python_code: str) -> bool:
        if not python_code or not python_code.strip():
            return False
        try:
            res = execute_sandbox_code(python_code, timeout=10, force_local=True)
            return res.get("exit_code") == 0 and not res.get("error")
        except Exception as e:
            logger.warning("Fallo al validar código en sandbox: %s", e)
            return False

    def prepare_auto_fix_branch(
        self,
        repo_path: str,
        issue_slug: str,
        patch_diff: str,
    ) -> Optional[str]:
        if not patch_diff or not patch_diff.strip():
            logger.info("Parche vacío o inválido. Descartando creación de rama.")
            return None

        branch_name = self.generate_fix_branch_name(issue_slug)
        logger.info("Rama de auto-fix generada de forma segura: %s para %s", branch_name, repo_path)
        return branch_name

    def create_isolated_worktree(
        self,
        repo_path: str | Path,
        issue_slug: str,
        base_ref: str = "HEAD",
    ) -> dict[str, Any]:
        """
        Crea un Git Worktree aislado bajo `<repo_path>/.worktrees/<branch_name>`.
        Retorna {"ok": True, "branch": branch_name, "worktree_path": str(worktree_dir)} o error.
        """
        branch_name = self.generate_fix_branch_name(issue_slug)
        repo = Path(repo_path).resolve()

        if not (repo / ".git").exists():
            return {
                "ok": False,
                "branch": branch_name,
                "error": f"Not a valid git repository: {repo_path}",
            }

        _ensure_worktrees_excluded(repo)

        sanitized_branch = branch_name.replace("/", "_")
        worktree_dir = repo / ".worktrees" / sanitized_branch
        worktree_dir.parent.mkdir(parents=True, exist_ok=True)

        try:
            res = subprocess.run(
                ["git", "worktree", "add", "-b", branch_name, str(worktree_dir), base_ref],
                cwd=str(repo),
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if res.returncode == 0:
                logger.info("Worktree aislado creado exitosamente en %s", worktree_dir)
                return {
                    "ok": True,
                    "branch": branch_name,
                    "worktree_path": str(worktree_dir),
                }

            error_msg = res.stderr.strip() or res.stdout.strip() or f"git worktree add exit code {res.returncode}"
            logger.warning("Error al crear worktree: %s", error_msg)
            return {
                "ok": False,
                "branch": branch_name,
                "error": error_msg,
            }
        except Exception as exc:
            logger.error("Excepción al ejecutar git worktree add: %s", exc)
            return {
                "ok": False,
                "branch": branch_name,
                "error": str(exc),
            }

    def cleanup_worktree(
        self,
        repo_path: str | Path,
        worktree_path: str | Path,
        delete_branch: Optional[str] = None,
    ) -> bool:
        """
        Elimina el Git Worktree efímero, poda las referencias y opcionalmente elimina la rama.
        """
        repo = Path(repo_path).resolve()
        wt_path = Path(worktree_path).resolve()

        if (repo / ".git").exists():
            try:
                subprocess.run(
                    ["git", "worktree", "remove", "--force", str(wt_path)],
                    cwd=str(repo),
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                subprocess.run(
                    ["git", "worktree", "prune"],
                    cwd=str(repo),
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                if delete_branch:
                    subprocess.run(
                        ["git", "branch", "-D", delete_branch],
                        cwd=str(repo),
                        capture_output=True,
                        text=True,
                        timeout=20,
                        check=False,
                    )
            except Exception as exc:
                logger.warning("Fallo no fatal durante la limpieza del worktree con git: %s", exc)

        if wt_path.exists():
            shutil.rmtree(wt_path, ignore_errors=True)

        return not wt_path.exists()

    @contextmanager
    def isolated_worktree_session(
        self,
        repo_path: str | Path,
        issue_slug: str,
        cleanup_on_exit: bool = True,
        base_ref: str = "HEAD",
        delete_branch: bool = True,
    ) -> Generator[dict[str, Any], None, None]:
        """
        Context manager para una sesión aislada en Git Worktree.
        Crea el worktree al entrar y opcionalmente lo destruye al salir.
        """
        info = self.create_isolated_worktree(repo_path, issue_slug, base_ref=base_ref)
        try:
            yield info
        finally:
            if cleanup_on_exit and info.get("ok") and info.get("worktree_path"):
                branch_to_delete = info.get("branch") if delete_branch else None
                self.cleanup_worktree(
                    repo_path=repo_path,
                    worktree_path=info["worktree_path"],
                    delete_branch=branch_to_delete,
                )
