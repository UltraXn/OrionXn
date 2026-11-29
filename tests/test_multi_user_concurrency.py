import time
from unittest.mock import MagicMock

import discord

from inference import engine
from orion_bot import (
    CHANNEL_RECENT_BUFFER,
    _get_user_turn_lock,
    _is_bot_channel,
    _is_third_party_public_interruption,
    is_conversation_active,
    mark_conversation_active,
)


def test_is_third_party_interruption_bypassed_in_bot_channel():
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = 999111
    channel.name = "orion-y-bots"

    user_a = 1001
    user_b = 1002

    now = time.time()
    # Simular que User B envió mensajes después de User A
    CHANNEL_RECENT_BUFFER[channel.id] = [
        {"id": 1, "user_id": user_a, "is_bot": False, "timestamp": now - 10, "content": "hola orion"},
        {"id": 2, "user_id": user_b, "is_bot": False, "timestamp": now - 5, "content": "que tal"},
    ]

    # En un canal de bot como #orion-y-bots, los mensajes de User B NO deben romper la conversación de User A
    assert _is_bot_channel(channel) is True
    interrupted = _is_third_party_public_interruption(channel, "como estas", user_a, now - 10, 3)
    assert interrupted is False


def test_active_conversation_preserved_with_multiple_speakers_in_bot_channel():
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = 999222
    channel.name = "orion-y-bots"

    user_a = 2001
    user_b = 2002

    # Activar conversación de User A
    mark_conversation_active(channel, user_a)

    # Simular mensaje intermedio de User B en buffer
    now = time.time()
    CHANNEL_RECENT_BUFFER[channel.id] = [
        {"id": 10, "user_id": user_b, "is_bot": False, "timestamp": now, "content": "orion que hora es"},
    ]

    msg = MagicMock(spec=discord.Message)
    msg.id = 11
    msg.reference = None
    msg.mentions = []

    # La conversación de User A debe seguir activa aunque User B haya hablado
    active = is_conversation_active(channel, user_a, "continua explicando", msg)
    assert active is True


def test_user_turn_locks_are_isolated_per_user():
    channel_id = 888777
    user_1 = 5001
    user_2 = 5002

    lock_u1 = _get_user_turn_lock(channel_id, user_1)
    lock_u2 = _get_user_turn_lock(channel_id, user_2)

    # Usuarios distintos en el mismo canal deben tener locks independientes para no bloquearse
    assert lock_u1 is not lock_u2
    # El mismo usuario en el mismo canal debe compartir su propio lock
    assert _get_user_turn_lock(channel_id, user_1) is lock_u1


def test_cloud_inference_timeout_is_fast():
    # El timeout base para APIs cloud no debe superar el tope configurado de 35s
    timeout_cfg = engine._get_cloud_timeout_seconds()
    assert 10.0 <= timeout_cfg <= 35.0
