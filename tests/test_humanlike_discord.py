from unittest.mock import MagicMock, patch

import discord
import pytest

from mood_engine import MoodEngine
from orion_bot import _pick_casual_reaction


def test_pick_casual_reaction_triggers_on_dev_and_bugs():
    categories = {
        "bug_crash": "se cayó el contenedor con un crash en oci",
        "git_commit": "acabo de hacer git push a main con el parche",
        "gaming": "estoy jugando subnautica en vivo",
        "acuerdo": "wena dale hermanito",
    }

    emoji_bug = _pick_casual_reaction(categories["bug_crash"], categories["bug_crash"], False, force_match=True)
    assert emoji_bug in ["💀", "👀", "🐛", "🔧"]

    emoji_git = _pick_casual_reaction(categories["git_commit"], categories["git_commit"], False, force_match=True)
    assert emoji_git in ["🚀", "🫡", "🔥"]

    emoji_game = _pick_casual_reaction(categories["gaming"], categories["gaming"], False, force_match=True)
    assert emoji_game in ["🎮", "🌊", "👑", "🔥"]


def test_lurk_channels_recognizes_general_and_dev():
    from orion_bot import _is_lurkable_channel

    ch_general = MagicMock(spec=discord.TextChannel)
    ch_general.name = "general"
    assert _is_lurkable_channel(ch_general) is True

    ch_dev = MagicMock(spec=discord.TextChannel)
    ch_dev.name = "dev-chat"
    assert _is_lurkable_channel(ch_dev) is True

    ch_announcements = MagicMock(spec=discord.TextChannel)
    ch_announcements.name = "anuncios"
    assert _is_lurkable_channel(ch_announcements) is False


def test_mood_engine_injects_discord_anti_sycophancy_rules():
    engine = MoodEngine()
    prompt = engine.build_prompt_injection(
        user_id=256492108041551873, username="Nero", content="wena que tal", channel_name="general"
    )
    assert "REGLAS DE CHAT EN DISCORD" in prompt
    assert "punto final" in prompt.lower()
    assert "---SPLIT---" in prompt
    assert "discord_send_channel_message" in prompt


@pytest.mark.asyncio
async def test_tool_discord_send_channel_message_rejects_current_channel():
    import tools
    from tools import tool_discord_send_channel_message

    mock_channel = MagicMock(spec=discord.TextChannel)
    mock_channel.id = 123456789
    mock_channel.name = "orion-y-bots"

    mock_bot = MagicMock()
    mock_bot.guilds = []

    with (
        patch.object(tools, "_DISCORD_BOT_INSTANCE", mock_bot),
        patch("tools._find_guild_channel", return_value=mock_channel),
    ):
        res = await tool_discord_send_channel_message(
            channel_target="orion-y-bots", message="hola", permission_level=0, current_channel_id=123456789
        )
        assert "Estás respondiendo" in res or "Estás conversando" in res
        assert "---SPLIT---" in res
        mock_channel.send.assert_not_called()


def test_mood_engine_injects_discourse_pacing_directive():
    engine = MoodEngine()
    prompt = engine.build_prompt_injection(256492108041551873, "Nero", "hola", "general")
    assert "CADENCIA Y MENSAJES EN DISCORD" in prompt
    assert "EMOTES DE SERVIDORES" in prompt
    assert "---SPLIT---" in prompt
