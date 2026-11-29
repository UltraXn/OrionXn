import sqlite3
from unittest.mock import patch

import config
from initiative import entity_auto_registry
from initiative.entity_auto_registry import (
    clean_display_name,
    record_user_interaction,
    sanitize_filename,
)


def test_clean_display_name_variations():
    # Clan tag Killu-
    canonical, primary = clean_display_name("Killu-Pan de chorizo")
    assert canonical == "Pan de chorizo"
    assert primary == "Pan de"

    # Brackets and special tags
    canonical2, primary2 = clean_display_name("[MOD] Chury (afk)")
    assert canonical2 == "Chury"
    assert primary2 == "Chury"

    # Name with hash suffix
    canonical3, primary3 = clean_display_name("KuroSeintsu#abyss")
    assert canonical3 == "KuroSeintsu"
    assert primary3 == "KuroSeintsu"

    # Empty name fallback
    canonical4, primary4 = clean_display_name("")
    assert canonical4 == "Amigo"
    assert primary4 == "Amigo"


def test_sanitize_filename():
    assert sanitize_filename("Chury: The Best / Admin?") == "Chury_The_Best_Admin"
    assert sanitize_filename("   ") == "Usuario_Desconocido"


def test_record_user_interaction_flow(tmp_path):
    test_db = tmp_path / "test_hermes.db"
    test_vault = tmp_path / "Vault"
    test_vault.mkdir()
    personas_dir = test_vault / "30-Memoria-IA" / "Personas"
    personas_dir.mkdir(parents=True)

    with (
        patch.object(config, "VAULT_DIR", test_vault),
        patch("tools.HERMES_DB_PATH", test_db),
        patch.object(entity_auto_registry, "AUTO_ENTITY_THRESHOLD", 3),
    ):
        # 1. First interaction: count = 1, status = recorded
        res1 = record_user_interaction(user_id=123456789, display_name="Killu-Chury", message_text="Hola Orion!")
        assert res1["status"] == "recorded"
        assert res1["count"] == 1
        assert res1["is_registered"] is False

        # Verify DB entry
        conn = sqlite3.connect(str(test_db))
        cur = conn.cursor()
        cur.execute(
            "SELECT interaction_count, is_entity_registered, canonical_name FROM user_interaction_stats WHERE user_id = 123456789"
        )
        row = cur.fetchone()
        assert row is not None
        assert row[0] == 1
        assert row[1] == 0
        assert row[2] == "Chury"
        conn.close()

        # 2. Second interaction: count = 2
        res2 = record_user_interaction(user_id=123456789, display_name="Chury", message_text="Qué tal todo?")
        assert res2["status"] == "recorded"
        assert res2["count"] == 2

        # 3. Third interaction: reaches threshold 3 -> promoted_to_entity
        res3 = record_user_interaction(user_id=123456789, display_name="Chury", message_text="Orion cómo estás?")
        assert res3["status"] == "promoted_to_entity"
        assert "entity" in res3

        # Verify Markdown file was created in Personas/
        created_file = personas_dir / "Chury.md"
        assert created_file.exists()
        content = created_file.read_text(encoding="utf-8")
        assert 'discord_id: "123456789"' in content
        assert 'nombre: "Chury"' in content
        assert "tipo: persona" in content
        assert "nivel_acceso: 3" in content

        # Verify DB marks is_entity_registered = 1
        conn = sqlite3.connect(str(test_db))
        cur = conn.cursor()
        cur.execute(
            "SELECT is_entity_registered, interaction_count FROM user_interaction_stats WHERE user_id = 123456789"
        )
        row_after = cur.fetchone()
        assert row_after[0] == 1
        assert row_after[1] == 3
        conn.close()

        # 4. Subsequent interaction: should stay registered and not regenerate
        res4 = record_user_interaction(user_id=123456789, display_name="Chury", message_text="Otro mensaje")
        assert res4["status"] == "recorded"
        assert res4["count"] == 4
        assert res4["is_registered"] is True


def test_creator_skipped():
    res = record_user_interaction(user_id=config.CREATOR_ID, display_name="Nero", message_text="Test")
    assert res["status"] == "creator_skipped"
