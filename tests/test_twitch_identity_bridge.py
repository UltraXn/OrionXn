import asyncio
import sys
from unittest.mock import AsyncMock, MagicMock, patch

# Mock dependencies if running in an environment without them (e.g. Windows bare metal)
if "discord" not in sys.modules:
    mock_discord = MagicMock()
    mock_discord.Embed = MagicMock
    mock_discord.utils.utcnow = MagicMock()
    sys.modules["discord"] = mock_discord

    class MockCog:
        def __init_subclass__(cls, **kwargs):
            pass

    def mock_decorator(*args, **kwargs):
        def dec(f):
            f.start = MagicMock()
            f.cancel = MagicMock()
            f.is_running = MagicMock(return_value=False)
            f.before_loop = lambda x: x
            return f

        return dec

    mock_commands = MagicMock()
    mock_commands.Cog = MockCog
    mock_commands.command = mock_decorator
    mock_commands.Bot = MagicMock

    mock_tasks = MagicMock()
    mock_tasks.loop = mock_decorator

    mock_ext = MagicMock()
    mock_ext.commands = mock_commands
    mock_ext.tasks = mock_tasks
    sys.modules["discord.ext"] = mock_ext
    sys.modules["discord.ext.commands"] = mock_commands
    sys.modules["discord.ext.tasks"] = mock_tasks

if "streamlink" not in sys.modules:
    sys.modules["streamlink"] = MagicMock()

if "orjson" not in sys.modules:
    import json

    sys.modules["orjson"] = json

if "structlog" not in sys.modules:
    sys.modules["structlog"] = MagicMock()

from cogs.twitch_observer import (
    TwitchObserverCog,
    is_dm_request,
    resolve_twitch_user_identity,
)
from twitch.irc import TwitchIRCMessage


def test_is_dm_request_detection():
    # Casos positivos: Solicitudes explícitas de MD / DM por Discord
    assert is_dm_request("tengo un problema, se me rompieron mis audifonos ¿podrías mandarme un MD al discord?") is True
    assert is_dm_request("orion mandame un md") is True
    assert is_dm_request("abreme dm en discord") is True
    assert is_dm_request("escribeme al privado") is True
    assert is_dm_request("puedes enviarme un mensaje privado?") is True
    assert is_dm_request("mandame un mensaje al discord") is True
    assert is_dm_request("abreme un chat privado") is True

    # Casos negativos: Conversación normal o saludos
    assert is_dm_request("hola orion como estas") is False
    assert is_dm_request("mira esa jugada") is False
    assert is_dm_request("mandame saludos") is False
    assert is_dm_request("que opinas de este juego?") is False
    assert is_dm_request("") is False


def test_resolve_twitch_user_identity_creator():
    # NerofernoUltranix / Nero / Hermes debe resolver a Nero (ID: 256492108041551873, Nivel 0)
    res = resolve_twitch_user_identity("nerofernoultranix")
    assert res is not None
    assert res["discord_id"] == 256492108041551873
    assert res["is_creator"] is True
    assert res["level"] == 0

    # Case-insensitive
    res_upper = resolve_twitch_user_identity("NerofernoUltranix")
    assert res_upper is not None
    assert res_upper["discord_id"] == 256492108041551873
    assert res_upper["is_creator"] is True

    # Con prefijo @
    res_at = resolve_twitch_user_identity("@neroferno")
    assert res_at is not None
    assert res_at["discord_id"] == 256492108041551873


def test_resolve_twitch_user_identity_killu():
    # killubysmalivt debe resolver a Killu (ID: 185179518451843072, Nivel 1)
    res = resolve_twitch_user_identity("killubysmalivt")
    assert res is not None
    assert res["discord_id"] == 185179518451843072
    assert res["is_creator"] is False
    assert res["level"] == 1


def test_resolve_twitch_user_identity_unknown():
    res = resolve_twitch_user_identity("random_viewer_123")
    assert res is None


def test_dispatch_discord_dm_success():
    async def _run():
        bot = MagicMock()
        mock_user = AsyncMock()
        mock_user.name = "Nero"
        mock_user.display_name = "Nero"
        mock_dm_channel = AsyncMock()
        mock_user.create_dm = AsyncMock(return_value=mock_dm_channel)
        mock_user.dm_channel = mock_dm_channel
        bot.get_user = MagicMock(return_value=mock_user)

        with (
            patch("cogs.twitch_observer.TwitchAuthManager"),
            patch("cogs.twitch_observer.TwitchIRCClient"),
            patch("cogs.twitch_observer.TwitchStreamWatcher"),
            patch("cogs.twitch_observer.TwitchBrain"),
            patch("cogs.twitch_observer.TwitchStreamListener"),
        ):
            cog = TwitchObserverCog(bot)
            result = await cog.dispatch_discord_dm(
                discord_id=256492108041551873,
                original_text="se me rompieron mis audifonos ¿podrías mandarme un MD al discord?",
                twitch_user="nerofernoultranix",
            )
            assert result is True
            mock_dm_channel.send.assert_called_once()

    asyncio.run(_run())


def test_process_pending_mentions_dm_flow():
    async def _run():
        bot = MagicMock()
        mock_user = AsyncMock()
        mock_user.name = "Nero"
        mock_user.display_name = "Nero"
        mock_dm_channel = AsyncMock()
        mock_user.create_dm = AsyncMock(return_value=mock_dm_channel)
        mock_user.dm_channel = mock_dm_channel
        bot.get_user = MagicMock(return_value=mock_user)

        with (
            patch("cogs.twitch_observer.TwitchAuthManager"),
            patch("cogs.twitch_observer.TwitchIRCClient") as mock_irc_cls,
            patch("cogs.twitch_observer.TwitchStreamWatcher"),
            patch("cogs.twitch_observer.TwitchBrain") as mock_brain_cls,
            patch("cogs.twitch_observer.TwitchStreamListener"),
        ):
            cog = TwitchObserverCog(bot)
            cog.brain = mock_brain_cls.return_value
            cog.brain.evaluate = AsyncMock(return_value="¡Listo Nero! Ya te mandé MD a Discord.")
            cog.irc_client = mock_irc_cls.return_value
            cog.irc_client.send_message = AsyncMock()

            msg = TwitchIRCMessage(
                raw="raw",
                command="PRIVMSG",
                params=[
                    "#killubysmalivt",
                    "@orionxnbot se me rompieron mis audifonos ¿podrías mandarme un MD al discord?",
                ],
                user="nerofernoultranix",
                channel="#killubysmalivt",
                text="@orionxnbot se me rompieron mis audifonos ¿podrías mandarme un MD al discord?",
            )

            cog.pending_chat_mentions.append(msg)
            await cog.process_pending_mentions()

            # 1. Verificar que el DM se despachó por Discord
            mock_dm_channel.send.assert_called_once()

            # 2. Verificar que se evaluó el prompt con la identidad y el contexto de acción
            cog.brain.evaluate.assert_called_once()
            kwargs = cog.brain.evaluate.call_args.kwargs
            assert kwargs.get("target_user") == "nerofernoultranix"
            assert kwargs.get("user_identity") is not None
            assert kwargs.get("user_identity")["is_creator"] is True
            assert "ACCIÓN REALIZADA EXITOSAMENTE" in kwargs.get("action_context")

            # 3. Verificar que Orion respondió en el chat de Twitch
            cog.irc_client.send_message.assert_called_once_with("¡Listo Nero! Ya te mandé MD a Discord.")

    asyncio.run(_run())
