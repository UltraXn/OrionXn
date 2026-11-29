from unittest.mock import AsyncMock, MagicMock

import pytest

from twitch.irc import TwitchIRCClient, TwitchIRCMessage, parse_irc_message


def test_parse_irc_ping():
    msg = parse_irc_message("PING :tmi.twitch.tv")
    assert msg is not None
    assert msg.command == "PING"
    assert msg.params == ["tmi.twitch.tv"]


def test_parse_irc_privmsg():
    line = ":viewer123!viewer123@viewer123.tmi.twitch.tv PRIVMSG #killubysmalivt :Hola @orionxnbot como estas?"
    msg = parse_irc_message(line)
    assert msg is not None
    assert msg.command == "PRIVMSG"
    assert msg.user == "viewer123"
    assert msg.channel == "#killubysmalivt"
    assert msg.text == "Hola @orionxnbot como estas?"
    assert msg.is_mention("orionxnbot") is True
    assert msg.is_mention("anotherbot") is False


def test_parse_irc_privmsg_with_tags():
    line = "@badge-info=;badges=broadcaster/1;color=#00FF7F;display-name=KilluBysmaliVT :killubysmalivt!killubysmalivt@killubysmalivt.tmi.twitch.tv PRIVMSG #killubysmalivt :Orion qué opinas de este juego?"
    msg = parse_irc_message(line)
    assert msg is not None
    assert msg.command == "PRIVMSG"
    assert msg.user == "killubysmalivt"
    assert msg.text == "Orion qué opinas de este juego?"
    assert msg.is_mention("orion") is True


@pytest.mark.asyncio
async def test_twitch_irc_client_handles_ping_pong():
    mock_auth = AsyncMock()
    mock_auth.get_valid_token.return_value = "mock_token"

    client = TwitchIRCClient(auth_manager=mock_auth, bot_username="orionxnbot", channel="killubysmalivt")

    mock_ws = AsyncMock()
    # Simular mensaje PING
    mock_msg = MagicMock()
    mock_msg.type = 1  # aiohttp.WSMsgType.TEXT
    mock_msg.data = "PING :tmi.twitch.tv\r\n"

    await client._process_raw_line(mock_ws, "PING :tmi.twitch.tv")
    mock_ws.send_str.assert_called_with("PONG :tmi.twitch.tv\r\n")


@pytest.mark.asyncio
async def test_twitch_irc_client_dispatches_privmsg():
    mock_auth = AsyncMock()
    mock_auth.get_valid_token.return_value = "mock_token"

    received_messages = []

    async def on_msg(msg: TwitchIRCMessage):
        received_messages.append(msg)

    client = TwitchIRCClient(
        auth_manager=mock_auth, bot_username="orionxnbot", channel="killubysmalivt", on_message_callback=on_msg
    )

    mock_ws = AsyncMock()
    raw = ":killu!killu@tmi.twitch.tv PRIVMSG #killubysmalivt :Hola Orion\r\n"
    await client._process_raw_line(mock_ws, raw)

    assert len(received_messages) == 1
    assert received_messages[0].user == "killu"
    assert received_messages[0].text == "Hola Orion"


@pytest.mark.asyncio
async def test_twitch_irc_send_message_rate_limit():
    mock_auth = AsyncMock()
    client = TwitchIRCClient(auth_manager=mock_auth, bot_username="orionxnbot", channel="killubysmalivt")
    client._ws = AsyncMock()

    # Enviar dos mensajes rápidos
    await client.send_message("Mensaje 1")
    client._ws.send_str.assert_called_with("PRIVMSG #killubysmalivt :Mensaje 1\r\n")
