"""
Fase 0–1 de la integración Sirius ↔ Orion: guard único, navegador compartido,
espera por estabilidad y núcleo sin dependencia del paquete `mcp`.
Sin navegador real: los tests de Chrome viven en test_sirius_live.py.
"""

import ast
import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

from navigator import browser_pool
from navigator.browser_pool import BrowserPool
from navigator.guard import BlockedURLError, cdp_blocked_patterns, check_url, ensure_url_allowed

ROOT = Path(__file__).resolve().parent.parent


# --- Guard -------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8080/",
        "http://localhost/admin",
        "https://10.0.0.5/",
        "https://192.168.1.1/",
        "https://172.20.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "https://100.100.1.1/",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "",
    ],
)
def test_public_profile_blocks_internal_targets(url):
    ok, reason = check_url(url, "public", resolve=False)
    assert not ok, f"{url} debería estar bloqueada ({reason})"


def test_public_profile_allows_public_ip():
    assert check_url("https://93.184.215.14/", "public", resolve=False) == (True, "ok")


def test_dev_profile_allows_loopback_and_tailscale_but_not_private_or_metadata():
    assert check_url("http://localhost:3000/?tab=documents", "dev", resolve=False)[0]
    assert check_url("http://127.0.0.1:3000/", "dev", resolve=False)[0]
    assert check_url("http://100.101.2.3/", "dev", resolve=False)[0]
    assert not check_url("https://192.168.1.10/", "dev", resolve=False)[0]
    assert not check_url("http://169.254.169.254/", "dev", resolve=False)[0]


def test_hostname_resolving_to_private_ip_is_blocked(monkeypatch):
    monkeypatch.setattr(
        "navigator.guard.socket.getaddrinfo", lambda host, port: [(None, None, None, "", ("10.1.2.3", 0))]
    )
    ok, reason = check_url("https://intranet.example.com/", "public")
    assert not ok and "10.1.2.3" in reason


async def test_ensure_url_allowed_raises():
    with pytest.raises(BlockedURLError):
        await ensure_url_allowed("https://10.0.0.1/", "public")


def test_cdp_patterns_cover_https_private_ranges():
    patterns = cdp_blocked_patterns(allow_localhost=False)
    for p in ("https://10.*", "https://192.168.*", "https://172.16.*", "https://169.254.*", "https://127.*"):
        assert p in patterns
    dev = cdp_blocked_patterns(allow_localhost=True)
    assert "http://127.*" not in dev and "https://10.*" in dev


# --- BrowserPool ---------------------------------------------------------------


class FakeProc:
    def __init__(self):
        self.terminated = False

    def poll(self):
        return 0 if self.terminated else None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.terminated = True


def _fake_browser():
    state = {"up": False, "launches": 0, "procs": []}

    async def probe():
        await asyncio.sleep(0.01)
        return "ws://fake" if state["up"] else None

    def launch():
        state["launches"] += 1
        state["up"] = True
        proc = FakeProc()
        state["procs"].append(proc)
        return proc

    return state, probe, launch


async def test_parallel_clients_launch_one_browser_and_close_does_not_kill_it(monkeypatch):
    monkeypatch.setattr(browser_pool, "IDLE_SHUTDOWN_S", 60.0)
    pool = BrowserPool()
    state, probe, launch = _fake_browser()

    results = await asyncio.gather(*(pool.acquire(9999, probe, launch) for _ in range(4)))
    assert state["launches"] == 1
    assert sum(1 for _, launched in results if launched) == 1
    assert pool.refs(9999) == 4

    pool.release(9999)  # la primera llamada termina…
    assert not state["procs"][0].terminated  # …y el navegador sigue vivo para las otras tres
    for _ in range(3):
        pool.release(9999)
    assert not state["procs"][0].terminated  # caliente hasta el apagado por inactividad
    pool.shutdown_all()
    assert state["procs"][0].terminated


async def test_idle_shutdown_after_last_release(monkeypatch):
    monkeypatch.setattr(browser_pool, "IDLE_SHUTDOWN_S", 0.05)
    pool = BrowserPool()
    state, probe, launch = _fake_browser()
    await pool.acquire(9998, probe, launch)
    pool.release(9998)
    await asyncio.sleep(0.15)
    assert state["procs"][0].terminated


async def test_reacquire_cancels_idle_shutdown(monkeypatch):
    monkeypatch.setattr(browser_pool, "IDLE_SHUTDOWN_S", 0.05)
    pool = BrowserPool()
    state, probe, launch = _fake_browser()
    await pool.acquire(9997, probe, launch)
    pool.release(9997)
    await pool.acquire(9997, probe, launch)
    await asyncio.sleep(0.15)
    assert not state["procs"][0].terminated and state["launches"] == 1
    pool.shutdown_all()


async def test_foreign_browser_is_reused_and_never_terminated():
    pool = BrowserPool()

    async def probe():
        return "ws://ajeno"

    def launch():
        raise AssertionError("no debe lanzar si ya hay un navegador escuchando")

    ws, launched = await pool.acquire(9996, probe, launch)
    assert ws == "ws://ajeno" and not launched and not pool.owns(9996)
    pool.release(9996)


# --- Espera por estabilidad -------------------------------------------------------


async def test_wait_until_stable_returns_early_on_quiet_page():
    from navigator.cdp_client import CDPClient

    cdp = CDPClient(port=9995)

    async def fake_eval(expr):
        return {"ready": "complete", "quietMs": 900}

    cdp._evaluate_raw = fake_eval
    waited = await cdp.wait_until_stable(max_wait=2.0)
    assert waited < 0.5


async def test_wait_until_stable_caps_at_max_wait_on_busy_page():
    from navigator.cdp_client import CDPClient

    cdp = CDPClient(port=9995)

    async def fake_eval(expr):
        return {"ready": "complete", "quietMs": 10}

    cdp._evaluate_raw = fake_eval
    waited = await cdp.wait_until_stable(max_wait=0.4)
    assert 0.35 <= waited < 1.0


# --- Núcleo sin `mcp` --------------------------------------------------------------


def test_sirius_core_imports_without_mcp_package():
    code = (
        "import sys; sys.modules['mcp'] = None; sys.path.insert(0, %r)\n"
        "import navigator.sirius_core as c\n"
        "assert hasattr(c, 'audit_cart_public')\n"
    ) % str(ROOT)
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT))
    assert res.returncode == 0, res.stderr


@pytest.mark.parametrize("rel", ["tools.py", "navigator/pointer/engine.py"])
def test_bot_paths_do_not_import_the_mcp_server(rel):
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.module != "navigator.sirius_mcp", f"{rel}:{node.lineno} importa el servidor MCP"
