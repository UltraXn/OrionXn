"""Al apagar el bot se debe cerrar el pool HTTP compartido (evita 'Unclosed client session')."""

import ast
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest


def _load_orion_bot_class(orden):
    """Extrae solo la clase OrionBot de orion_bot.py, con un Bot base falso."""
    bot_path = Path(__file__).resolve().parent.parent / "orion_bot.py"
    tree = ast.parse(bot_path.read_text(encoding="utf-8"), filename=str(bot_path))
    nodes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "OrionBot"]
    assert nodes, "orion_bot.py debe definir la clase OrionBot"

    class FakeBot:
        def __init__(self, *args, **kwargs):
            pass

        async def close(self):
            orden.append("discord")

    ns = {"commands": SimpleNamespace(Bot=FakeBot), "logger": logging.getLogger("test")}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(bot_path), "exec"), ns)  # noqa: S102 # nosec
    return ns["OrionBot"]


@pytest.mark.asyncio
async def test_close_cierra_discord_y_luego_el_pool_http():
    orden = []
    OrionBot = _load_orion_bot_class(orden)
    fake_close_pool = AsyncMock(side_effect=lambda: orden.append("http_pool"))
    with patch("orion_tools.http_pool.close_shared_http_session", fake_close_pool):
        await OrionBot().close()
    assert orden == ["discord", "http_pool"]


@pytest.mark.asyncio
async def test_fallo_al_cerrar_pool_no_rompe_el_apagado():
    orden = []
    OrionBot = _load_orion_bot_class(orden)
    with patch("orion_tools.http_pool.close_shared_http_session", AsyncMock(side_effect=RuntimeError("boom"))):
        await OrionBot().close()  # no debe propagar
    assert orden == ["discord"]
