"""
orion_tools/security_ops.py — Herramientas modulares de DevSecOps, Radar OSINT y Shadow Sandbox.
"""

from __future__ import annotations

import asyncio
from typing import Optional


async def tool_osint_recon_scan(permission_level: int = 0) -> str:
    """Ejecuta una auditoría OSINT y de seguridad de la infraestructura y dependencias."""
    if permission_level > 1:
        return "⛔ Permiso denegado: Escaneo OSINT reservado a administradores (Nivel 0 y 1)."
    try:
        from cogs.security import run_osint_recon_audit
        res = await run_osint_recon_audit()
        score = res.get("score", 0)
        domains = len(res.get("domains", []))
        ports = len(res.get("ports", []))
        return (
            f"🛡️ **[Radar OSINT Recon]** Calificación de Seguridad: **{score}/100** | "
            f"Dominios: {domains} | Puertos: {ports}"
        )
    except Exception as e:
        return f"❌ Error ejecutando auditoría OSINT: {e}"


async def tool_shadow_sandbox_pr(
    repo_url: str,
    branch: Optional[str] = None,
    permission_level: int = 0,
) -> str:
    """Ejecuta un análisis de seguridad en sandbox efímero aislado para un repositorio o PR."""
    if permission_level > 1:
        return "⛔ Permiso denegado: El sandbox de seguridad está restringido a Nivel 0 y 1."
    try:
        from scripts.shadow_sandbox_runner import analyze_repository, format_report_markdown
        res = await asyncio.to_thread(analyze_repository, repo_url, branch)
        return format_report_markdown(res)
    except Exception as e:
        return f"❌ Error ejecutando Shadow Sandbox: {e}"


async def tool_ghost_contributor_auto_fix(
    repo_path: str,
    issue_slug: str,
    patch_diff: str,
    permission_level: int = 0,
    use_worktree: bool = True,
) -> str:
    """Prepara una rama o worktree efímero aislado para un parche de auto-reparación sin tocar main."""
    if permission_level > 1:
        return "⛔ Permiso denegado: Ghost Contributor reservado a administradores (Nivel 0 y 1)."
    try:
        from initiative.ghost_contributor import GhostContributor
        gc = GhostContributor()
        if use_worktree and not patch_diff.strip():
            wt = gc.create_isolated_worktree(repo_path, issue_slug)
            if wt.get("ok"):
                return (
                    f"🤖 [Ghost Contributor Worktree] Entorno aislado creado en `{wt['worktree_path']}` "
                    f"(rama `{wt['branch']}`)."
                )
        branch = gc.prepare_auto_fix_branch(repo_path, issue_slug, patch_diff)
        if branch:
            return f"🤖 [Ghost Contributor] Rama aislada creada con éxito: `{branch}` (Revisión requerida)."
        return "⚠️ [Ghost Contributor] El parche no produjo cambios válidos o falló la verificación."
    except Exception as e:
        return f"❌ Error en Ghost Contributor: {e}"

