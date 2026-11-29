"""El backend del Goldfish fuerza otro proveedor de la cadena de inference (otro modelo que el revisor)."""

from __future__ import annotations

import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

from reviewer.ai.backends import OmniRouteBackend


@pytest.mark.asyncio
async def test_omniroute_backend_forwards_forced_provider(monkeypatch):
    engine = MagicMock()
    engine.chat_completion = AsyncMock(return_value={"choices": [{"message": {"content": "[]"}}]})
    monkeypatch.setitem(sys.modules, "inference", MagicMock(engine=engine))

    await OmniRouteBackend(forced_provider="claude").generate_review("p")

    assert engine.chat_completion.call_args.kwargs["forced_provider"] == "claude"


@pytest.mark.asyncio
async def test_omniroute_backend_defaults_to_omniroute(monkeypatch):
    engine = MagicMock()
    engine.chat_completion = AsyncMock(return_value={"choices": [{"message": {"content": "[]"}}]})
    monkeypatch.setitem(sys.modules, "inference", MagicMock(engine=engine))

    await OmniRouteBackend().generate_review("p")

    assert engine.chat_completion.call_args.kwargs["forced_provider"] == "omniroute"
