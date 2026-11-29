"""Tests para el modo profundo y backend de Agentes AgyBackend (Fase F8 de docs/judgment_day_ai_design.md).

Prueba:
1. `AgyBackend` ejecuta exitosamente el comando `agy` CLI cuando está disponible y devuelve su respuesta JSON.
2. `AgyBackend` realiza fallback transparente a `OmniRouteBackend` (o fallback provisto) si `agy` falla, lanza timeout o no existe en PATH.
3. `run_review(..., deep=True)` selecciona `AgyBackend` por defecto y completa la revisión.
4. CLI `judgment_day.py --review --deep` acepta la bandera `--deep`.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from reviewer.ai.backends import AgyBackend, FakeBackend
from reviewer.ai.runner import run_review


@pytest.mark.asyncio
async def test_agy_backend_success_execution():
    """AgyBackend invoca agy CLI y devuelve la respuesta de stdout."""
    expected_resp = json.dumps(
        [
            {
                "id": "jd-deep-1",
                "file": "app.py",
                "line_start": 1,
                "line_end": 1,
                "severity": "minor",
                "category": "style",
                "title": "Aviso deep",
                "body": "Revisión profunda",
                "evidence": "x = 1",
                "confidence": 0.8,
                "source": "reviewer/ai",
            }
        ]
    )

    backend = AgyBackend(model="inherit")

    with patch.object(backend, "_execute_agy", new_callable=AsyncMock) as mock_exec:
        mock_exec.return_value = expected_resp
        out = await backend.generate_review("revisa app.py", schema=None)
        assert out == expected_resp
        mock_exec.assert_awaited_once()


@pytest.mark.asyncio
async def test_agy_backend_fallback_on_cli_failure():
    """Si agy CLI falla, AgyBackend realiza fallback transparente al backend de respaldo."""
    fallback_backend = FakeBackend(responses=['[{"fallback": true}]'])
    backend = AgyBackend(model="inherit", fallback_backend=fallback_backend)

    with patch.object(backend, "_execute_agy", side_effect=RuntimeError("agy no encontrado")):
        out = await backend.generate_review("revisa app.py")
        assert out == '[{"fallback": true}]'
        assert fallback_backend.call_count == 1


@pytest.mark.asyncio
async def test_run_review_with_deep_flag(tmp_path: Path):
    """run_review con deep=True ejecuta con AgyBackend y fallback funcional."""
    repo_dir = tmp_path / "repo_deep"
    repo_dir.mkdir()
    f = repo_dir / "calc.py"
    f.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    diff_text = (
        "diff --git a/calc.py b/calc.py\n"
        "--- a/calc.py\n"
        "+++ b/calc.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def add(a, b):\n"
        "-    return a + b\n"
        "+    return a + b\n"
    )

    # Fake backend para el fallback de AgyBackend
    fake_fallback = FakeBackend(responses=["[]", '{"summary": "ok", "file_changes": []}'])
    backend = AgyBackend(fallback_backend=fake_fallback)

    res = await run_review(
        repo_root=repo_dir,
        diff_text=diff_text,
        backend=backend,
        deep=True,
    )

    assert res.walkthrough is not None
    assert res.findings == []


def test_judgment_day_cli_has_deep_flag():
    """Verifica que scripts/judgment_day.py acepte la bandera --deep."""
    from scripts.judgment_day import parse_args

    with patch("sys.argv", ["judgment_day.py", "--review", "--deep"]):
        args = parse_args()
        assert args.review is True
        assert args.deep is True
