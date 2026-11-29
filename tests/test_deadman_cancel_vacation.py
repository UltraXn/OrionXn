"""!deadman cancel: debe existir una forma de salir del modo vacaciones desde Discord."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from cogs.deadman import DeadManCog


def _ctx(user_id=1):
    ctx = MagicMock()
    ctx.interaction = None
    ctx.author.id = user_id
    ctx.send = AsyncMock()
    return ctx


@pytest.mark.asyncio
@pytest.mark.parametrize("accion", ["cancel", "cancelar", "CANCELAR "])
async def test_deadman_cancel_llama_a_cancel_vacation(accion):
    cog = object.__new__(DeadManCog)  # sin __init__: no arranca el tasks.loop
    ctx = _ctx(user_id=77)
    with patch("cogs.deadman.deadman_sentinel") as dms:
        dms.cancel_vacation.return_value = "🟢 cancelado"
        await DeadManCog.deadman.callback(cog, ctx, action=accion)

    dms.cancel_vacation.assert_called_once_with(77)
    ctx.send.assert_awaited_once_with("🟢 cancelado")
    dms.get_status_summary.assert_not_called()
