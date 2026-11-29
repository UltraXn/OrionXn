"""Tests para extracción de diffs locales con archivos untracked (§10 y §11 de docs/judgment_day_ai_design.md).

Verifica:
1. get_local_diff incluye archivos untracked (git ls-files --others --exclude-standard).
2. Manejo de archivos untracked vacíos.
3. Preservación estricta de finales de línea (LF y CRLF) sin str.splitlines().
4. Combinación de diffs de archivos modificados (tracked) y nuevos (untracked).
5. Exclusión de archivos ignorados por .gitignore.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from reviewer.ai.diff import parse_diff
from reviewer.ai.runner import get_local_diff


def _init_git_repo(repo_dir: Path) -> None:
    """Inicializa un repositorio git con un commit base para tests."""
    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@test.local"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=repo_dir, check=True, capture_output=True)

    tracked = repo_dir / "tracked.py"
    tracked.write_text("def base():\n    return 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.py"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "initial commit"], cwd=repo_dir, check=True, capture_output=True)


def test_get_local_diff_includes_untracked_file(tmp_path: Path):
    """get_local_diff debe incluir archivos untracked usando git diff contra /dev/null."""
    _init_git_repo(tmp_path)

    new_file = tmp_path / "new_module.py"
    new_file.write_text("def new_func():\n    return 'hello'\n", encoding="utf-8")

    diff = get_local_diff(repo_root=tmp_path)
    assert diff, "El diff no debe ser vacío cuando hay un archivo untracked"
    assert "new_module.py" in diff

    parsed = parse_diff(diff)
    added_files = [f for f in parsed if f.path == "new_module.py"]
    assert len(added_files) == 1
    assert added_files[0].status == "added"
    assert any("new_func" in line.text for hunk in added_files[0].hunks for line in hunk.lines)


def test_get_local_diff_untracked_empty_file(tmp_path: Path):
    """Caso de borde: un archivo untracked vacío de 0 bytes debe incluirse como añadido."""
    _init_git_repo(tmp_path)

    empty_file = tmp_path / "empty_untracked.txt"
    empty_file.write_bytes(b"")

    diff = get_local_diff(repo_root=tmp_path)
    assert "empty_untracked.txt" in diff

    parsed = parse_diff(diff)
    added_files = [f for f in parsed if f.path == "empty_untracked.txt"]
    assert len(added_files) == 1
    assert added_files[0].status == "added"


def test_get_local_diff_preserves_crlf_without_splitlines(tmp_path: Path):
    """Caso de borde: preservar saltos CRLF exactamente sin destruirlos con str.splitlines()."""
    _init_git_repo(tmp_path)

    crlf_file = tmp_path / "windows_script.py"
    crlf_bytes = b"def win():\r\n    return True\r\n"
    crlf_file.write_bytes(crlf_bytes)

    diff = get_local_diff(repo_root=tmp_path)
    assert "windows_script.py" in diff
    # Verificar que las líneas agregadas contengan \r\n intacto
    assert "+def win():\r\n" in diff or "+def win():\r" in diff or "return True\r" in diff


def test_get_local_diff_combines_tracked_and_untracked(tmp_path: Path):
    """Debe combinar cambios en archivos tracked con archivos nuevos untracked."""
    _init_git_repo(tmp_path)

    # Modificar tracked.py
    tracked = tmp_path / "tracked.py"
    tracked.write_text("def base():\n    return 2\n", encoding="utf-8")

    # Crear untracked.py
    untracked = tmp_path / "untracked.py"
    untracked.write_text("value = 42\n", encoding="utf-8")

    diff = get_local_diff(repo_root=tmp_path)
    assert "tracked.py" in diff
    assert "untracked.py" in diff

    parsed = parse_diff(diff)
    paths = {f.path for f in parsed}
    assert "tracked.py" in paths
    assert "untracked.py" in paths


def test_get_local_diff_respects_gitignore(tmp_path: Path):
    """Archivos ignorados por .gitignore no deben ser incluidos en el diff."""
    _init_git_repo(tmp_path)

    gitignore = tmp_path / ".gitignore"
    gitignore.write_text("*.tmp\nignored_dir/\n", encoding="utf-8")
    subprocess.run(["git", "add", ".gitignore"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "add gitignore"], cwd=tmp_path, check=True, capture_output=True)

    # Archivo ignorado
    ignored = tmp_path / "cache.tmp"
    ignored.write_text("ignored content\n", encoding="utf-8")

    # Archivo untracked legítimo
    legit = tmp_path / "legit.py"
    legit.write_text("legit = True\n", encoding="utf-8")

    diff = get_local_diff(repo_root=tmp_path)
    assert "cache.tmp" not in diff
    assert "legit.py" in diff
