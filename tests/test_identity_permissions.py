"""Permisos por Snowflake ID: una sola fuente para el nivel, sin leerlo de textos libres."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import config

ROOT = Path(config.__file__).resolve().parent
AGENT_IDS = (1538873319183355925, 1539012055712145510)
STRANGER = 900000000000000001


def _persona(tmp_path, body_frontmatter: str) -> Path:
    f = tmp_path / "persona.md"
    f.write_text(
        f'---\nnombre: "Prueba"\ndiscord_id: "{STRANGER}"\n{body_frontmatter}---\n\ncuerpo\n', encoding="utf-8"
    )
    return f


# ---------- identity.permissions ----------


def test_is_protected_and_is_creator():
    from identity.permissions import OFFICIAL_AGENT_IDS, is_creator, is_protected

    assert is_creator(config.CREATOR_ID) and not is_creator(STRANGER)
    assert set(AGENT_IDS) == set(OFFICIAL_AGENT_IDS)
    for uid in (config.CREATOR_ID, *AGENT_IDS):
        assert is_protected(uid)
    assert not is_protected(STRANGER)
    assert not is_protected(config.LEVEL1_MAX_TRUST_USER_IDS[0])


def test_is_protected_follows_admin_list(monkeypatch):
    from identity.permissions import is_protected

    monkeypatch.setattr(config, "ADMIN_USER_IDS", [config.CREATOR_ID, STRANGER])
    assert is_protected(STRANGER)


def test_static_level_uses_config_lists(monkeypatch):
    from identity.permissions import static_level

    assert static_level(config.CREATOR_ID) == 0
    assert static_level(AGENT_IDS[0]) == 0
    assert static_level(config.LEVEL1_MAX_TRUST_USER_IDS[0]) == 1
    assert static_level(config.LEVEL2_TRUST_USER_IDS[0]) == 2
    assert static_level(STRANGER) is None
    # Restringido gana a confianza; el Creador nunca queda restringido
    l1 = config.LEVEL1_MAX_TRUST_USER_IDS[0]
    monkeypatch.setattr(config, "RESTRICTED_USER_IDS", [l1, config.CREATOR_ID])
    assert static_level(l1) == 4
    assert static_level(config.CREATOR_ID) == 0


@pytest.mark.parametrize(
    "raw, expected",
    [(1, 1), ("2", 2), (3, 3), ("4", 4), (0, 3), ("0", 3), (5, 3), (-1, 3), (None, 3), ("", 3), ("uno", 3), ("1.5", 3)],
)
def test_vault_level_only_accepts_1_to_4(raw, expected):
    from identity.permissions import vault_level

    assert vault_level(raw) == expected


# ---------- nivel desde la ficha del Vault ----------


def test_persona_level_comes_from_field_not_from_role_text(tmp_path, monkeypatch):
    import orion_bot

    parsed = orion_bot._parse_persona_markdown(
        _persona(tmp_path, "nivel_acceso: 3\nrol: Conocido de alguien de Nivel 1, nunca bloqueado ni ignorado\n")
    )
    assert parsed is not None
    uid, data = parsed
    assert data["level"] == 3

    monkeypatch.setattr(orion_bot, "load_known_user_identities", lambda *a, **k: {uid: data})
    monkeypatch.setattr(orion_bot, "BLOCKED_USERS_CACHE", set())
    assert orion_bot.get_user_permission_level(uid) == 3
    assert orion_bot._is_user_blocked_by_policy_or_identity(uid) is False
    assert orion_bot._classify_identity_entry(uid, data) == (None, None)


def test_persona_without_level_gets_least_privilege(tmp_path):
    import orion_bot

    _, data = orion_bot._parse_persona_markdown(_persona(tmp_path, "rol: Amigo\n"))
    assert data["level"] == 3


def test_persona_cannot_grant_creator_level(tmp_path, monkeypatch):
    import orion_bot

    uid, data = orion_bot._parse_persona_markdown(_persona(tmp_path, "nivel_acceso: 0\nrol: Creador\n"))
    assert data["level"] == 3
    monkeypatch.setattr(orion_bot, "load_known_user_identities", lambda *a, **k: {uid: data})
    assert orion_bot.get_user_permission_level(uid) == 3


@pytest.mark.parametrize("level, bucket", [(1, "n1"), (2, "n2"), (4, "n4")])
def test_persona_levels_1_2_4_are_honoured(tmp_path, monkeypatch, level, bucket):
    import orion_bot

    uid, data = orion_bot._parse_persona_markdown(_persona(tmp_path, f"nivel_acceso: {level}\nrol: x\n"))
    monkeypatch.setattr(orion_bot, "load_known_user_identities", lambda *a, **k: {uid: data})
    assert orion_bot.get_user_permission_level(uid) == level
    assert orion_bot._classify_identity_entry(uid, data)[0] == bucket
    assert orion_bot._is_user_blocked_by_policy_or_identity(uid) is (level == 4)


# ---------- un solo criterio en todo el código ----------


def test_mood_engine_trust_level_matches_static_level():
    from identity.permissions import static_level
    from mood_engine import MoodEngine

    get = MoodEngine.get_trust_level
    for uid in (config.CREATOR_ID, *AGENT_IDS, config.LEVEL1_MAX_TRUST_USER_IDS[0], config.LEVEL2_TRUST_USER_IDS[0]):
        assert get(None, uid) == static_level(uid)
    assert get(None, STRANGER) == 3


@pytest.mark.parametrize(
    "rel",
    [
        "orion_bot.py",
        "tools.py",
        "mood_engine.py",
        "cogs/memory.py",
        "cogs/careers.py",
        "cogs/initiative.py",
        "cogs/reminders.py",
        "cogs/api.py",
        "cogs/cloud_worker.py",
        "cogs/twitch_observer.py",
        "cogs/voice.py",
        "initiative/entity_auto_registry.py",
        "views/dashboard_view.py",
    ],
)
def test_no_hardcoded_creator_or_agent_ids(rel):
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    banned = {config.CREATOR_ID, *AGENT_IDS}
    found = sorted(node.lineno for node in ast.walk(tree) if isinstance(node, ast.Constant) and node.value in banned)
    assert not found, f"{rel}: ID escrito a mano en las líneas {found}; usar config.CREATOR_ID o identity.permissions"


@pytest.mark.parametrize("rel", ["cogs/careers.py", "cogs/initiative.py", "cogs/reminders.py"])
def test_cogs_share_is_creator(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert "def _is_creator" not in src
    assert "from identity.permissions import is_creator" in src
