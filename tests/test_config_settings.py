from pydantic_settings import BaseSettings

import config


def test_orion_settings_instantiation():
    assert isinstance(config.settings, config.OrionSettings)
    assert isinstance(config.settings, BaseSettings)
    assert config.settings.COMMAND_PREFIX == "!"
    assert config.settings.TZ == "America/Santiago"
    assert config.settings.LURK_ENGAGE_PROBABILITY >= 0.0


def test_orion_settings_environment_override(monkeypatch):
    monkeypatch.setenv("COMMAND_PREFIX", "?")
    monkeypatch.setenv("LURK_ENGAGE_PROBABILITY", "0.42")
    custom_settings = config.OrionSettings()
    assert custom_settings.COMMAND_PREFIX == "?"
    assert custom_settings.LURK_ENGAGE_PROBABILITY == 0.42


def test_legacy_module_attributes_preserved():
    assert hasattr(config, "TIMEZONE")
    assert hasattr(config, "CREATOR_ID")
    assert hasattr(config, "ADMIN_USER_IDS")
    assert isinstance(config.ADMIN_USER_IDS, list)
    assert config.CREATOR_ID in config.ADMIN_USER_IDS
