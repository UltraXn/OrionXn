"""
Pruebas con Chromium real (se saltan si no hay navegador): navegador compartido entre
clientes paralelos y espera por estabilidad. Sirve una página local en 127.0.0.1.
"""

import asyncio
import http.server
import threading
import time

import pytest

from navigator.cdp_client import CDPClient, find_browser_executable

pytestmark = pytest.mark.skipif(find_browser_executable() is None, reason="sin Chrome/Chromium")

PORT = 9333
PAGE = b"<!doctype html><html><head><title>Sirius live</title></head><body><h1>Plan</h1><p>In stock</p></body></html>"


@pytest.fixture(scope="module")
def local_url():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGE)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


async def test_closing_one_client_does_not_kill_the_shared_browser(local_url):
    first = CDPClient(port=PORT, allow_localhost=True)
    second = CDPClient(port=PORT, allow_localhost=True)
    await asyncio.gather(first.start(), second.start())
    try:
        await first.close()
        await second.navigate(local_url)
        assert await second.evaluate("document.title") == "Sirius live"
    finally:
        await second.close()


async def test_settle_on_static_page_is_well_under_the_old_fixed_wait(local_url):
    from navigator import sirius_core

    async with CDPClient(port=PORT, allow_localhost=True) as cdp:
        await cdp.navigate(local_url)
        t0 = time.monotonic()
        await sirius_core.settle(cdp, 2.0)
        assert time.monotonic() - t0 < 1.5
        res = await sirius_core.check_stock(cdp, local_url)
        assert res["status"] == "IN_STOCK"
