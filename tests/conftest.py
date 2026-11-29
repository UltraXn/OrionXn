from __future__ import annotations

import os
import socket
import sys
import threading
from typing import Any

import pytest
from hypothesis import settings

settings.register_profile("ci", max_examples=30, deadline=None)
settings.register_profile("deep", max_examples=300, deadline=None)
settings.register_profile("mutation", max_examples=5, deadline=None)

_SOCKETPAIR_LOCK = threading.Lock()


def _install_win32_socketpair_guard() -> None:
    """Allow Windows asyncio ProactorEventLoop self-pipe socketpair under --disable-socket."""
    if getattr(socket.socketpair, "_orion_win32_socketpair_patched", False):
        return

    import pytest_socket

    orig_socketpair = socket.socketpair

    def _guarded_socketpair(*args: Any, **kwargs: Any) -> tuple[socket.socket, socket.socket]:
        with _SOCKETPAIR_LOCK:
            prev_socket = socket.socket
            socket.socket = pytest_socket._true_socket  # type: ignore[misc]
            try:
                return orig_socketpair(*args, **kwargs)
            finally:
                socket.socket = prev_socket  # type: ignore[misc]

    _guarded_socketpair._orion_win32_socketpair_patched = True  # type: ignore[attr-defined]
    socket.socketpair = _guarded_socketpair  # type: ignore[assignment]


def pytest_configure(config: pytest.Config) -> None:
    """Load default Hypothesis profile unless overridden on CLI, and guard win32 socketpair."""
    if not config.getoption("--hypothesis-profile", default=None):
        settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))

    if sys.platform == "win32" and config.getoption("--disable-socket", default=False):
        _install_win32_socketpair_guard()
