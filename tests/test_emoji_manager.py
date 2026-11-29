from unittest.mock import MagicMock

import discord
import pytest

from emoji_manager import EmojiManager


@pytest.fixture
def mock_discord_setup():
    manager = EmojiManager()

    # Mock Guild 1: Santuario Oscuro (Nero)
    guild_nero = MagicMock(spec=discord.Guild)
    guild_nero.id = 1001
    guild_nero.name = "El Santuario Oscuro"

    em_wena = MagicMock(spec=discord.Emoji)
    em_wena.id = 2001
    em_wena.name = "wena"
    em_wena.animated = False
    em_wena.managed = False
    em_wena.available = True

    em_fuego = MagicMock(spec=discord.Emoji)
    em_fuego.id = 2002
    em_fuego.name = "orion_fire"
    em_fuego.animated = True
    em_fuego.managed = False
    em_fuego.available = True

    guild_nero.emojis = [em_wena, em_fuego]

    # Mock Guild 2: La Pecera de los Killufishies (Killu)
    guild_killu = MagicMock(spec=discord.Guild)
    guild_killu.id = 1002
    guild_killu.name = "La Pecera de los Killufishies"

    em_pecera = MagicMock(spec=discord.Emoji)
    em_pecera.id = 3001
    em_pecera.name = "pesquadra"
    em_pecera.animated = False
    em_pecera.managed = False
    em_pecera.available = True

    em_killu = MagicMock(spec=discord.Emoji)
    em_killu.id = 3002
    em_killu.name = "killu_sip"
    em_killu.animated = True
    em_killu.managed = False
    em_killu.available = True

    # Emote nativo sin managed
    em_killuwoah = MagicMock(spec=discord.Emoji)
    em_killuwoah.id = 3003
    em_killuwoah.name = "KilluWoah"
    em_killuwoah.animated = False
    em_killuwoah.managed = False
    em_killuwoah.available = True

    # Emote bloqueado por integración externa de Twitch subs
    em_managed_twitch = MagicMock(spec=discord.Emoji)
    em_managed_twitch.id = 3004
    em_managed_twitch.name = "killup1Woah"
    em_managed_twitch.animated = False
    em_managed_twitch.managed = True
    em_managed_twitch.available = True

    guild_killu.emojis = [em_pecera, em_killu, em_killuwoah, em_managed_twitch]

    # Mock Bot
    bot = MagicMock(spec=discord.Client)
    bot.guilds = [guild_nero, guild_killu]

    manager.set_bot(bot)
    return manager, bot, guild_nero, guild_killu


def test_get_server_emojis_summary_aggregates_guilds_and_filters_managed(mock_discord_setup):
    manager, bot, guild_nero, guild_killu = mock_discord_setup
    summary = manager.get_server_emojis_summary()
    assert ":wena:" in summary
    assert ":orion_fire:" in summary
    assert ":pesquadra:" in summary
    assert ":killu_sip:" in summary
    assert ":KilluWoah:" in summary
    # El emote gestionado por integración externa (Twitch sub) no debe exponerse a la IA
    assert ":killup1Woah:" not in summary


def test_resolve_discord_emojis_cross_guild(mock_discord_setup):
    manager, bot, guild_nero, guild_killu = mock_discord_setup
    text = "buena po :pesquadra: esto quedo de pana :wena:"
    resolved = manager.resolve_discord_emojis_in_text(text, guild=guild_nero)
    assert "<:pesquadra:3001>" in resolved
    assert "<:wena:2001>" in resolved


def test_resolve_discord_animated_emoji(mock_discord_setup):
    manager, bot, guild_nero, guild_killu = mock_discord_setup
    text = "mira esto :killu_sip:"
    resolved = manager.resolve_discord_emojis_in_text(text)
    assert "<a:killu_sip:3002>" in resolved


def test_resolve_twitch_sub_alias_to_unmanaged_emoji(mock_discord_setup):
    manager, bot, guild_nero, guild_killu = mock_discord_setup
    # Si alguien o la IA escribe :killup1woah:, se resuelve al emote nativo KilluWoah
    text = "reacciona con :killup1woah:"
    resolved = manager.resolve_discord_emojis_in_text(text)
    assert "<:KilluWoah:3003>" in resolved
