"""Tests para la rotación de autenticación (Fase R de docs/judgment_day_ai_design.md).

Verifica:
1. `_check_auth` acepta `DEADMAN_SECRET_KEY` (config o entorno) y `ORION_SECRET_KEY` (entorno).
2. `_check_auth` rechaza peticiones sin token o con token incorrecto, y falla cerrado si no hay secretos.
3. Ningún archivo de código del repo contiene los secretos viejos. Se identifican por huella
   (sha256, 16 hex, la misma convención del baseline de SecLens), así que este archivo no los contiene.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import make_mocked_request

import config
from cogs.api import ApiGateway

# Huellas de los dos secretos que estuvieron en el código hasta la Fase R (filtrados en el historial de git).
OLD_SECRET_FINGERPRINTS = {"0a278d0703801ad1", "8b34b7dcaf7046c8"}

_CODE_SUFFIXES = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".mjs",
    ".cjs",
    ".sh",
    ".ps1",
    ".toml",
    ".json",
    ".jsonc",
    ".yml",
    ".yaml",
}
# El Vault son notas de Obsidian (fuera del código desplegado); mutants/ y backups_brain/ son copias generadas.
_SKIP_PREFIXES = ("Vault/", "mutants/", "backups_brain/")
_TOKEN = re.compile(r"[A-Za-z0-9_]{12,}")
_REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def api_cog():
    from unittest.mock import MagicMock

    return ApiGateway(MagicMock())


def test_check_auth_with_deadman_secret_key(api_cog, monkeypatch):
    test_key = "test_deadman_secret_valid_2026"
    monkeypatch.setattr(config, "DEADMAN_SECRET_KEY", test_key)
    monkeypatch.setenv("DEADMAN_SECRET_KEY", test_key)

    req = make_mocked_request("GET", "/api/status", headers={"Authorization": f"Bearer {test_key}"})
    assert api_cog._check_auth(req) is True

    req_header = make_mocked_request("GET", "/api/status", headers={"X-Orion-Key": test_key})
    assert api_cog._check_auth(req_header) is True


def test_check_auth_with_orion_secret_key(api_cog, monkeypatch):
    test_key = "test_orion_gateway_key_2026"
    monkeypatch.setenv("ORION_SECRET_KEY", test_key)

    req = make_mocked_request("GET", "/api/status", headers={"X-Orion-Key": test_key})
    assert api_cog._check_auth(req) is True


def test_check_auth_rejects_empty_or_missing(api_cog, monkeypatch):
    monkeypatch.setattr(config, "DEADMAN_SECRET_KEY", "real_key")
    monkeypatch.setenv("DEADMAN_SECRET_KEY", "real_key")

    req_empty = make_mocked_request("GET", "/api/status", headers={})
    assert api_cog._check_auth(req_empty) is False

    req_wrong = make_mocked_request("GET", "/api/status", headers={"Authorization": "Bearer wrong_token"})
    assert api_cog._check_auth(req_wrong) is False


def test_check_auth_fails_closed_without_any_secret(api_cog, monkeypatch):
    """Sin secretos configurados no se acepta nada (ni siquiera un token vacío)."""
    monkeypatch.setattr(config, "DEADMAN_SECRET_KEY", "")
    monkeypatch.delenv("DEADMAN_SECRET_KEY", raising=False)
    monkeypatch.delenv("ORION_SECRET_KEY", raising=False)

    for headers in ({}, {"Authorization": "Bearer "}, {"X-Orion-Key": "cualquier_cosa"}):
        assert api_cog._check_auth(make_mocked_request("GET", "/api/status", headers=headers)) is False


def _repo_code_files() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=_REPO_ROOT,
            capture_output=True,
            check=True,
        ).stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git no disponible")
    files = []
    for rel in out.split("\0"):
        if not rel or rel.startswith(_SKIP_PREFIXES) or Path(rel).suffix.lower() not in _CODE_SUFFIXES:
            continue
        path = _REPO_ROOT / rel
        if path.is_file():
            files.append(path)
    return files


def test_no_old_secret_literals_in_code():
    """Los secretos viejos no pueden seguir en el código: ni como valor por defecto de os.getenv ni en clientes."""
    offenders = []
    for path in _repo_code_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for token in set(_TOKEN.findall(text)):
            if hashlib.sha256(token.encode("utf-8")).hexdigest()[:16] in OLD_SECRET_FINGERPRINTS:
                offenders.append(path.relative_to(_REPO_ROOT).as_posix())
                break
    assert offenders == [], f"Secretos viejos todavía presentes en: {offenders}"


@pytest.mark.asyncio
async def test_handle_voice_reload_rejects_unauthorized(api_cog, monkeypatch):
    monkeypatch.setattr(config, "DEADMAN_SECRET_KEY", "real_key")
    monkeypatch.setenv("DEADMAN_SECRET_KEY", "real_key")
    req = make_mocked_request("POST", "/api/voice/reload", headers={})
    resp = await api_cog.handle_voice_reload(req)
    assert resp.status == 401
    data = json.loads(resp.body)
    assert data.get("error") == "Unauthorized"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_voice",
    [
        "InvalidVoicePreset",
        "Fenrir\nATTACK=1",
        "Puck\r\nEVIL=1",
        "Charon\x00null",
        "",
        12345,
        {"nested": "voice"},
    ],
)
async def test_handle_voice_reload_rejects_invalid_voices(api_cog, monkeypatch, invalid_voice):
    test_key = "test_deadman_secret_valid_2026"
    monkeypatch.setattr(config, "DEADMAN_SECRET_KEY", test_key)
    monkeypatch.setenv("DEADMAN_SECRET_KEY", test_key)

    req = make_mocked_request("POST", "/api/voice/reload", headers={"Authorization": f"Bearer {test_key}"})
    req.json = AsyncMock(return_value={"voice": invalid_voice})

    resp = await api_cog.handle_voice_reload(req)
    assert resp.status == 400
    data = json.loads(resp.body)
    assert data["ok"] is False
    assert data["error"] == "Invalid voice preset"


@pytest.mark.parametrize(
    "bad_key,bad_value",
    [
        ("INJECTION\nKEY", "valid_value"),
        ("INJECTION\rKEY", "valid_value"),
        ("INJECTION\x00KEY", "valid_value"),
        ("lowercase_key", "valid_value"),
        ("KEY-WITH-DASHES", "valid_value"),
        ("", "valid_value"),
        ("VALID_KEY", "value\ninjection"),
        ("VALID_KEY", "value\rinjection"),
        ("VALID_KEY", "value\x00injection"),
    ],
)
def test_persist_env_variable_rejects_injections(bad_key, bad_value):
    with pytest.raises(ValueError, match="Invalid env variable key or value"):
        config.persist_env_variable(bad_key, bad_value)


@pytest.mark.asyncio
async def test_handle_voice_reload_accepts_valid_voice(api_cog, monkeypatch):
    test_key = "test_deadman_secret_valid_2026"
    monkeypatch.setattr(config, "DEADMAN_SECRET_KEY", test_key)
    monkeypatch.setenv("DEADMAN_SECRET_KEY", test_key)
    monkeypatch.setattr(config, "persist_env_variable", lambda k, v: True)
    monkeypatch.setattr(config, "reload_voice_config", lambda: {"voice": "Puck", "engine": "live"})

    req = make_mocked_request("POST", "/api/voice/reload", headers={"Authorization": f"Bearer {test_key}"})
    req.json = AsyncMock(return_value={"voice": "Puck"})

    resp = await api_cog.handle_voice_reload(req)
    assert resp.status == 200
    data = json.loads(resp.body)
    assert data["ok"] is True
    assert data["voice"] == "Puck"


def test_orion_voice_token_scoped_to_voice_only(api_cog, monkeypatch):
    """ORION_VOICE_TOKEN solo autentica cuando allow_voice_token=True y falla cerrado si está vacío."""
    monkeypatch.setattr(config, "DEADMAN_SECRET_KEY", "master_deadman_key")
    monkeypatch.setenv("DEADMAN_SECRET_KEY", "master_deadman_key")
    monkeypatch.setattr(config, "ORION_VOICE_TOKEN", "scoped_voice_token_2026")
    monkeypatch.setenv("ORION_VOICE_TOKEN", "scoped_voice_token_2026")

    voice_req = make_mocked_request(
        "POST", "/api/voice/talk", headers={"Authorization": "Bearer scoped_voice_token_2026"}
    )
    exec_req = make_mocked_request(
        "POST", "/api/system/exec", headers={"Authorization": "Bearer scoped_voice_token_2026"}
    )

    assert api_cog._check_auth(exec_req) is False
    assert api_cog._check_auth(voice_req, allow_voice_token=True) is True

    # Empty voice token must fail closed even with allow_voice_token=True
    monkeypatch.setattr(config, "ORION_VOICE_TOKEN", "")
    monkeypatch.delenv("ORION_VOICE_TOKEN", raising=False)
    empty_req = make_mocked_request("POST", "/api/voice/talk", headers={"Authorization": "Bearer "})
    assert api_cog._check_auth(empty_req, allow_voice_token=True) is False


@pytest.mark.asyncio
async def test_orion_voice_token_rejected_on_system_exec_and_accepted_on_voice(api_cog, monkeypatch):
    monkeypatch.setattr(config, "DEADMAN_SECRET_KEY", "master_deadman_key")
    monkeypatch.setenv("DEADMAN_SECRET_KEY", "master_deadman_key")
    monkeypatch.setattr(config, "ORION_VOICE_TOKEN", "scoped_voice_token_2026")
    monkeypatch.setenv("ORION_VOICE_TOKEN", "scoped_voice_token_2026")
    monkeypatch.setattr(config, "persist_env_variable", lambda k, v: True)
    monkeypatch.setattr(config, "reload_voice_config", lambda: {"voice": "Puck", "engine": "live"})

    exec_req = make_mocked_request(
        "POST", "/api/system/exec", headers={"Authorization": "Bearer scoped_voice_token_2026"}
    )
    exec_resp = await api_cog.handle_system_exec(exec_req)
    assert exec_resp.status == 401

    voice_req = make_mocked_request(
        "POST", "/api/voice/reload", headers={"Authorization": "Bearer scoped_voice_token_2026"}
    )
    voice_req.json = AsyncMock(return_value={"voice": "Puck"})
    voice_resp = await api_cog.handle_voice_reload(voice_req)
    assert voice_resp.status == 200


def test_reply_task_fails_without_secret(monkeypatch):
    import os
    import sys

    clean_env = {k: v for k, v in os.environ.items() if k not in ("ORION_SECRET", "DEADMAN_SECRET_KEY")}
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "scripts" / "reply_task.py")],
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode != 0
    assert "ORION_SECRET" in proc.stderr
