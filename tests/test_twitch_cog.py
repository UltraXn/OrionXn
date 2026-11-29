from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from discord.ext import commands

import config
from cogs.twitch_observer import TwitchObserverCog
from twitch.irc import TwitchIRCMessage
from twitch.stream_watcher import StreamStatus


@pytest.fixture
def mock_bot():
    bot = MagicMock(spec=commands.Bot)
    return bot


@pytest.fixture
def twitch_cog(mock_bot):
    with (
        patch("cogs.twitch_observer.TwitchAuthManager") as mock_auth,
        patch("cogs.twitch_observer.TwitchIRCClient") as mock_irc,
        patch("cogs.twitch_observer.TwitchStreamWatcher") as mock_watcher,
        patch("cogs.twitch_observer.TwitchBrain") as mock_brain,
    ):
        cog = TwitchObserverCog(mock_bot)
        cog.auth_manager = mock_auth.return_value
        cog.irc_client = mock_irc.return_value
        cog.irc_client.start = AsyncMock()
        cog.watcher = mock_watcher.return_value
        cog.brain = mock_brain.return_value
        return cog


@pytest.mark.asyncio
async def test_twitch_status_command(twitch_cog):
    ctx = MagicMock()
    ctx.send = AsyncMock()

    twitch_cog.watcher.check_stream_status = AsyncMock(
        return_value=StreamStatus(
            is_live=True,
            channel_login="killubysmalivt",
            user_id="722145594",
            title="Noche de Terror con Killu",
            game_name="Silent Hill 2",
            viewer_count=50,
        )
    )
    twitch_cog.irc_client._ws = MagicMock(closed=False)

    await twitch_cog.twitch_status.callback(twitch_cog, ctx)
    ctx.send.assert_called_once()
    args, kwargs = ctx.send.call_args
    embed = kwargs.get("embed")
    assert embed is not None
    assert "KilluBysmaliVT" in embed.title or "killubysmalivt" in embed.title.lower()


@pytest.mark.asyncio
async def test_twitch_say_command(twitch_cog):
    ctx = MagicMock()
    ctx.author.id = config.CREATOR_ID
    ctx.send = AsyncMock()
    twitch_cog.irc_client.send_message = AsyncMock()

    await twitch_cog.twitch_say.callback(twitch_cog, ctx, mensaje="Hola a todos en el chat")
    twitch_cog.irc_client.send_message.assert_called_once_with("Hola a todos en el chat")
    ctx.send.assert_called_once()


@pytest.mark.asyncio
async def test_twitch_watch_toggle_command(twitch_cog):
    ctx = MagicMock()
    ctx.author.id = config.CREATOR_ID
    ctx.send = AsyncMock()

    await twitch_cog.twitch_watch.callback(twitch_cog, ctx, modo="off")
    assert twitch_cog.enabled is False
    ctx.send.assert_called_once()

    await twitch_cog.twitch_watch.callback(twitch_cog, ctx, modo="on")
    assert twitch_cog.enabled is True


@pytest.mark.asyncio
async def test_on_twitch_chat_message_evaluates_mention(twitch_cog):
    msg = TwitchIRCMessage(
        raw="raw",
        command="PRIVMSG",
        params=["#killubysmalivt", "@orionxnbot hola!"],
        user="viewer1",
        channel="#killubysmalivt",
        text="@orionxnbot hola!",
    )

    twitch_cog.brain.evaluate = AsyncMock(return_value="Hola viewer1!")
    twitch_cog.irc_client.send_message = AsyncMock()

    await twitch_cog.on_twitch_chat_message(msg)
    if twitch_cog._mention_worker_task:
        await twitch_cog._mention_worker_task
    twitch_cog.brain.evaluate.assert_called_once()
    twitch_cog.irc_client.send_message.assert_called_once_with("Hola viewer1!")


def test_detect_chatter_language():
    from cogs.twitch_observer import detect_chatter_language

    assert detect_chatter_language("Hallo wie gehts dir mein freund? danke schön") == "alemán"
    assert detect_chatter_language("Hello how are you doing today? Nice game") == "inglés"
    assert detect_chatter_language("こんにちは！元気ですか？") == "japonés"
    assert detect_chatter_language("Hola amigos como estan jaja que buen stream") == "español"


@pytest.mark.asyncio
async def test_on_twitch_chat_message_detects_and_passes_language(twitch_cog):
    msg = TwitchIRCMessage(
        raw="raw",
        command="PRIVMSG",
        params=["#killubysmalivt", "@orionxnbot wie gehts dir?"],
        user="swiss_lisa",
        channel="#killubysmalivt",
        text="@orionxnbot wie gehts dir?",
    )

    twitch_cog.brain.evaluate = AsyncMock(return_value="Mir geht es gut, danke!")
    twitch_cog.irc_client.send_message = AsyncMock()

    await twitch_cog.on_twitch_chat_message(msg)
    if twitch_cog._mention_worker_task:
        await twitch_cog._mention_worker_task
    twitch_cog.brain.evaluate.assert_called_once()
    kwargs = twitch_cog.brain.evaluate.call_args.kwargs
    assert kwargs.get("target_user") == "swiss_lisa"
    assert kwargs.get("target_language") == "alemán"
    twitch_cog.irc_client.send_message.assert_called_once_with("Mir geht es gut, danke!")


def test_is_whisper_hallucination():
    from cogs.twitch_observer import is_whisper_hallucination

    assert is_whisper_hallucination("Killu en directo Twitch, Orion, La Pesca, VTuber. Contexto reciente.") is True
    assert is_whisper_hallucination("Twitch, Orion, La Pecerita, VTuber. Contexto reciente.") is True
    assert is_whisper_hallucination("¡Suscríbete al canal!") is True
    assert is_whisper_hallucination("Sous-titrage ST' 501") is True
    assert is_whisper_hallucination("Subtítulos realizados por Amara.org") is True
    assert is_whisper_hallucination("pookyTamadance pookyTamadance pookyTamadance") is True
    assert is_whisper_hallucination("Orion, ¿qué opinas de este juego?") is False
    assert is_whisper_hallucination("oye orion ayúdame con este bicho") is False


@pytest.mark.asyncio
async def test_chat_reply_cooldown_controla_la_pausa_entre_respuestas(twitch_cog):
    """La pausa entre respuestas de chat debe salir de chat_reply_cooldown, no de un literal."""
    import time

    assert twitch_cog.chat_reply_cooldown == 1.5  # valor vigente en producción

    msg = TwitchIRCMessage(
        raw="raw",
        command="PRIVMSG",
        params=["#killubysmalivt", "@orionxnbot hola"],
        user="viewer1",
        channel="#killubysmalivt",
        text="@orionxnbot hola",
    )
    twitch_cog.pending_chat_mentions = [msg]
    twitch_cog.chat_reply_cooldown = 4.0
    twitch_cog._last_chat_reply_time = time.monotonic()
    twitch_cog.brain.evaluate = AsyncMock(return_value=None)

    with patch("cogs.twitch_observer.asyncio.sleep", new=AsyncMock()) as fake_sleep:
        await twitch_cog.process_pending_mentions()

    pausas = [c.args[0] for c in fake_sleep.await_args_list]
    assert any(p > 3.0 for p in pausas), f"pausas observadas: {pausas}"
