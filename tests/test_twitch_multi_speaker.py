import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from twitch.irc import TwitchIRCMessage


@pytest.mark.asyncio
async def test_twitch_observer_serializes_and_queues_concurrent_chat_mentions():
    from cogs.twitch_observer import TwitchObserverCog

    bot = MagicMock()
    cog = TwitchObserverCog(bot=bot)
    cog.brain = MagicMock()
    cog.irc_client = MagicMock()
    cog.irc_client.send_message = AsyncMock()

    # Simular evaluación del brain
    responses = {
        "swiss_lisa": "@swiss_lisa Hallo! Alles gut bei dir.",
        "killubysmalivt": "@killubysmalivt ¡Hola Killu! Me parece genial la idea.",
    }

    async def fake_evaluate(*args, **kwargs):
        target_user = kwargs.get("target_user", "")
        await asyncio.sleep(0.05)
        return responses.get(target_user, f"@{target_user} Hola!")

    cog.brain.evaluate = AsyncMock(side_effect=fake_evaluate)

    # Mensaje 1: swiss_lisa en alemán
    msg_1 = TwitchIRCMessage(
        raw=":swiss_lisa!swiss_lisa@swiss_lisa.tmi.twitch.tv PRIVMSG #killubysmalivt :@orionxnbot Hallo wie geht es dir?",
        tags={},
        prefix="swiss_lisa!swiss_lisa@swiss_lisa.tmi.twitch.tv",
        command="PRIVMSG",
        params=["#killubysmalivt", "@orionxnbot Hallo wie geht es dir?"],
        user="swiss_lisa",
        channel="#killubysmalivt",
        text="@orionxnbot Hallo wie geht es dir?",
    )

    # Mensaje 2: killubysmalivt en español (enviado 100ms después)
    msg_2 = TwitchIRCMessage(
        raw=":killubysmalivt!killubysmalivt@killubysmalivt.tmi.twitch.tv PRIVMSG #killubysmalivt :@orionxnbot qué opinas de esto?",
        tags={},
        prefix="killubysmalivt!killubysmalivt@killubysmalivt.tmi.twitch.tv",
        command="PRIVMSG",
        params=["#killubysmalivt", "@orionxnbot qué opinas de esto?"],
        user="killubysmalivt",
        channel="#killubysmalivt",
        text="@orionxnbot qué opinas de esto?",
    )

    # Disparar ambos mensajes concurrentemente
    task1 = asyncio.create_task(cog.on_twitch_chat_message(msg_1))
    await asyncio.sleep(0.02)
    task2 = asyncio.create_task(cog.on_twitch_chat_message(msg_2))

    await asyncio.gather(task1, task2)

    # Esperar a que el worker de cola procese ambas menciones
    if hasattr(cog, "process_pending_mentions"):
        await cog.process_pending_mentions()

    # Ambas personas deben haber recibido respuesta en el chat de IRC
    sent_calls = [call.args[0] for call in cog.irc_client.send_message.call_args_list]
    assert len(sent_calls) >= 2, f"Debería haber respondido a ambos chatters, pero envió: {sent_calls}"
    assert any("swiss_lisa" in s for s in sent_calls)
    assert any("killubysmalivt" in s for s in sent_calls)
