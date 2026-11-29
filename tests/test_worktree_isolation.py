import subprocess
import tempfile
from pathlib import Path

import pytest

from initiative.ghost_contributor import GhostContributor


@pytest.fixture
def temp_git_repo():
    """Crea un repositorio Git temporal con un commit inicial en main."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        repo_path = Path(tmp_dir) / "test_repo"
        repo_path.mkdir(parents=True, exist_ok=True)

        subprocess.run(["git", "init"], cwd=str(repo_path), check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "orion_test@example.com"],
            cwd=str(repo_path),
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Orion Tester"],
            cwd=str(repo_path),
            check=True,
            capture_output=True,
        )

        readme = repo_path / "README.md"
        readme.write_text("# Temporary Repository\n", encoding="utf-8")
        subprocess.run(["git", "add", "README.md"], cwd=str(repo_path), check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "Initial commit"],
            cwd=str(repo_path),
            check=True,
            capture_output=True,
        )
        yield repo_path


def test_create_isolated_worktree_creates_branch_and_preserves_main(temp_git_repo):
    """Verifica que el worktree se crea en .worktrees/ con su rama sin alterar la rama activa."""
    gc = GhostContributor()

    main_branch_proc = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(temp_git_repo),
        capture_output=True,
        text=True,
        check=True,
    )
    main_branch_before = main_branch_proc.stdout.strip()

    res = gc.create_isolated_worktree(temp_git_repo, "leak-detector")
    assert res["ok"] is True
    assert res["branch"].startswith("fix/auto-leak-detector-")

    wt_path = Path(res["worktree_path"])
    assert wt_path.exists()
    assert wt_path.is_dir()
    assert wt_path.parent == temp_git_repo / ".worktrees"

    wt_branch_proc = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(wt_path),
        capture_output=True,
        text=True,
        check=True,
    )
    assert wt_branch_proc.stdout.strip() == res["branch"]

    main_branch_after = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(temp_git_repo),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert main_branch_after == main_branch_before

    gc.cleanup_worktree(temp_git_repo, wt_path, delete_branch=res["branch"])


def test_worktree_modification_does_not_dirty_main_repo(temp_git_repo):
    """Verifica que mutaciones dentro del worktree no ensucien el git status del repo principal."""
    gc = GhostContributor()
    res = gc.create_isolated_worktree(temp_git_repo, "dirty-check")
    assert res["ok"] is True

    wt_path = Path(res["worktree_path"])

    (wt_path / "README.md").write_text("# Modified in worktree\n", encoding="utf-8")
    (wt_path / "new_patch.py").write_text("print('hello')\n", encoding="utf-8")

    wt_status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=str(wt_path),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert "README.md" in wt_status
    assert "new_patch.py" in wt_status

    main_status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=str(temp_git_repo),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert main_status == ""

    gc.cleanup_worktree(temp_git_repo, wt_path, delete_branch=res["branch"])


def test_cleanup_worktree_removes_dir_and_prunes_git_ref(temp_git_repo):
    """Verifica que cleanup_worktree remueva el directorio y pode la referencia en git."""
    gc = GhostContributor()
    res = gc.create_isolated_worktree(temp_git_repo, "cleanup-test")
    assert res["ok"] is True

    wt_path = Path(res["worktree_path"])
    branch = res["branch"]
    assert wt_path.exists()

    cleaned = gc.cleanup_worktree(temp_git_repo, wt_path, delete_branch=branch)
    assert cleaned is True
    assert not wt_path.exists()

    wt_list = subprocess.run(
        ["git", "worktree", "list"],
        cwd=str(temp_git_repo),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert str(wt_path) not in wt_list

    branch_list = subprocess.run(
        ["git", "branch", "--list", branch],
        cwd=str(temp_git_repo),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert branch_list == ""


def test_isolated_worktree_session_context_manager(temp_git_repo):
    """Verifica que isolated_worktree_session gestione el ciclo de vida con __enter__ y __exit__."""
    gc = GhostContributor()
    captured_wt_path = None
    captured_branch = None

    with gc.isolated_worktree_session(temp_git_repo, "session-test") as session:
        assert session["ok"] is True
        captured_wt_path = Path(session["worktree_path"])
        captured_branch = session["branch"]
        assert captured_wt_path.exists()

        (captured_wt_path / "scratch.txt").write_text("temporary data", encoding="utf-8")
        assert (captured_wt_path / "scratch.txt").exists()

    assert not captured_wt_path.exists()

    branch_check = subprocess.run(
        ["git", "branch", "--list", captured_branch],
        cwd=str(temp_git_repo),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert branch_check == ""


def test_create_isolated_worktree_invalid_repo(tmp_path):
    """Verifica el manejo de error cuando el path no es un repo git válido."""
    gc = GhostContributor()
    res = gc.create_isolated_worktree(tmp_path, "invalid-repo")
    assert res["ok"] is False
    assert "Not a valid git repository" in res["error"]


def test_original_methods_backward_compatibility():
    """Verifica que los métodos originales mantengan 100% compatibilidad."""
    gc = GhostContributor()

    branch = gc.generate_fix_branch_name("ruff_unused_import")
    assert branch.startswith("fix/auto-ruff-")

    empty_res = gc.prepare_auto_fix_branch(repo_path=".", issue_slug="test_fix", patch_diff="")
    assert empty_res is None

    patch_res = gc.prepare_auto_fix_branch(
        repo_path=".",
        issue_slug="test_fix",
        patch_diff="diff --git a/test.py b/test.py",
    )
    assert patch_res is not None
    assert patch_res.startswith("fix/auto-test-fix-")
