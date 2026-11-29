"""
Cliente CDP (Chrome DevTools Protocol) Asíncrono Nativo para OrionXn.
Se comunica vía WebSockets sobre aiohttp directamente con Chromium/Chrome sin drivers intermedios (Zero-Playwright).
"""

import asyncio
import base64
import contextlib
import json
import logging
import os
import platform
import shutil
import subprocess
import tempfile
import time
from typing import Any, Dict, Optional

import aiohttp

import telemetry
from navigator.browser_pool import DEFAULT_PORT, POOL
from navigator.guard import cdp_blocked_patterns

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(CURRENT_DIR)
DEFAULT_DOWNLOADS_DIR = os.path.join(PROJECT_ROOT, "downloads")
logger = logging.getLogger("orionXn.sirius.cdp")


def find_browser_executable() -> Optional[str]:
    """Localiza el binario de Chrome, Edge o Chromium en Windows o Linux."""
    system = platform.system()
    if system == "Windows":
        paths = [
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        ]
        for p in paths:
            if os.path.exists(p):
                return p
    else:
        # Linux (OCI VPS / Debian / Kali)
        for binary in ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]:
            if found := shutil.which(binary):
                return found
    return None


class CDPClient:
    """Administra una conexión directa CDP sobre WebSocket con el navegador."""

    def __init__(
        self, port: Optional[int] = None, headless: bool = True, use_gpu: bool = False, allow_localhost: bool = True
    ):
        self.port = port or DEFAULT_PORT
        self.headless = headless
        # Flags D3D11 solo existen en Windows; en Linux (OCI) siempre --disable-gpu.
        self.use_gpu = use_gpu and platform.system() == "Windows"
        self.allow_localhost = allow_localhost
        # El proceso del navegador pertenece a BrowserPool; se conserva el atributo por compatibilidad.
        self.process: Optional[subprocess.Popen] = None
        self._pooled = False
        self.session: Optional[aiohttp.ClientSession] = None
        self.ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._msg_id = 0
        self._pending_calls: Dict[int, asyncio.Future] = {}
        self._listener_task: Optional[asyncio.Task] = None
        self.target_id: Optional[str] = None
        self.session_id: Optional[str] = None

    @telemetry.traced("cdp", "launch")
    async def start(self) -> None:
        """Lanza el navegador (si no está ya corriendo) y abre la sesión CDP."""
        self.session = aiohttp.ClientSession()

        # 1. Reutilizar el navegador del pool en este puerto (o lanzarlo una sola vez)
        try:
            ws_url, launched = await POOL.acquire(self.port, self._get_debugger_ws_url, self._launch_browser)
        except BaseException:
            await self.session.close()
            raise
        self._pooled = True
        telemetry.annotate(launched=launched, port=self.port, gpu=self.use_gpu)

        # Si algo falla al abrir la pestaña, liberar la referencia del pool antes de propagar.
        try:
            await self._open_tab(ws_url)
        except BaseException:
            await self.close()
            raise
        return True

    async def _open_tab(self, ws_url: str) -> None:
        """Conecta al navegador, crea una pestaña propia y aplica el blindaje de Sirius."""
        # 2. Conectar WebSocket al browser
        self.ws = await self.session.ws_connect(ws_url, max_msg_size=10 * 1024 * 1024)
        self._listener_task = asyncio.create_task(self._listen_messages())

        # 3. Crear un nuevo target limpio en segundo plano
        target_res = await self.call("Target.createTarget", url="about:blank")
        self.target_id = target_res.get("targetId")
        attach_res = await self.call("Target.attachToTarget", targetId=self.target_id, flatten=True)
        self.session_id = attach_res.get("sessionId")

        # 4. Ajustar Emulation y User Agent para renderizado completo y evitar bloqueos por Headless
        await self.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)
        await self.call("Emulation.setFocusEmulationEnabled", enabled=True)
        user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
        await self.call("Network.setUserAgentOverride", userAgent=user_agent)

        # 5. BLINDAJE DE SEGURIDAD DEFENSIVA (Anti-SSRF, Anti-Cryptomining, Anti-DriveBy)
        await self.call("Network.enable")
        # Metadatos cloud, redes privadas (http y https), file:// y cryptomining; loopback según allow_localhost
        blocked_urls = cdp_blocked_patterns(self.allow_localhost)
        await self.call("Network.setBlockedURLs", urls=blocked_urls)

        # Bloquear descargas arbitrarias de archivos por defecto (Anti Drive-By Malware)
        # Solo se desbloquea temporalmente cuando el usuario ordena extraer un documento o archivo
        await self.set_download_behavior(allow=False)

        # Evasión de detección y mitigación de popups/jailbreaks
        await self.call(
            "Page.addScriptToEvaluateOnNewDocument",
            source="""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            window.chrome = { runtime: {} };
            // Desarmar popups y redirecciones forzadas
            window.open = function() { console.warn('[Sirius Security] window.open bloqueado.'); return null; };
            window.alert = function() {};
            window.confirm = function() { return false; };
            window.prompt = function() { return null; };
            """,
        )
        logger.info(f"✅ [CDPClient] Conexión CDP blindada y establecida. Target ID: {self.target_id}")

    def _launch_browser(self) -> subprocess.Popen:
        """Lanza Chromium/Chrome con el perfil blindado de Sirius. Solo lo invoca BrowserPool."""
        binary = find_browser_executable()
        if not binary:
            raise RuntimeError("No se encontró ningún binario compatible de Chrome/Chromium/Edge.")

        temp_profile = tempfile.mkdtemp(prefix="orion_cdp_profile_")

        # Configuración selectiva de GPU: Solo si use_gpu=True (ej: Sirius MCP en Windows)
        if self.use_gpu:
            gpu_flags = [
                "--enable-gpu-rasterization",
                "--enable-zero-copy",
                "--ignore-gpu-blocklist",
                "--use-gl=angle",
                "--use-angle=d3d11",
            ]
        else:
            gpu_flags = ["--disable-gpu"]

        flags = [
            binary,
            f"--remote-debugging-port={self.port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={temp_profile}",
            *gpu_flags,
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-sync",
            "--disable-extensions",
            "--mute-audio",
            "--disable-blink-features=AutomationControlled",
            "--deny-permission-prompts",
            "--disable-notifications",
            "--disable-geolocation",
            "--disable-camera",
            "--disable-microphone",
            "--disable-popup-blocking=false",
            "--no-pings",
            "--password-store=basic",
            "--disable-default-apps",
            "--disable-domain-reliability",
            "about:blank",
        ]
        if self.headless:
            flags.append("--headless=new")
        if platform.system() != "Windows":
            flags.append("--no-sandbox")

        logger.info(f"🚀 [CDPClient] Iniciando navegador blindado: {binary} en puerto {self.port}...")
        return subprocess.Popen(flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    async def _get_debugger_ws_url(self) -> Optional[str]:
        try:
            async with self.session.get(
                f"http://127.0.0.1:{self.port}/json/version", timeout=aiohttp.ClientTimeout(total=1.0)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return data.get("webSocketDebuggerUrl")
        except Exception:
            return None
        return None

    async def _listen_messages(self) -> None:
        try:
            async for msg in self.ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    msg_id = data.get("id")
                    if msg_id and msg_id in self._pending_calls:
                        fut = self._pending_calls.pop(msg_id)
                        if "error" in data:
                            fut.set_exception(RuntimeError(data["error"].get("message", "CDP Error")))
                        else:
                            fut.set_result(data.get("result", {}))
                elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                    break
        except Exception as e:
            logger.debug(f"[CDPClient] Loop de mensajes cerrado: {e}")

    async def call(self, method: str, **params) -> Dict[str, Any]:
        """Envía un comando JSON-RPC al protocolo CDP y espera la respuesta."""
        if not self.ws or self.ws.closed:
            raise RuntimeError("Conexión WebSocket CDP no está activa.")

        self._msg_id += 1
        call_id = self._msg_id
        payload: Dict[str, Any] = {"id": call_id, "method": method, "params": params}
        if self.session_id and not method.startswith("Target."):
            payload["sessionId"] = self.session_id

        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._pending_calls[call_id] = fut

        await self.ws.send_json(payload)
        return await asyncio.wait_for(fut, timeout=20.0)

    async def send(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Alias compatible con llamadas estilo Puppeteer/CDP send."""
        return await self.call(method, **(params or {}))

    @telemetry.traced("cdp", "evaluate")
    async def evaluate(self, expression: str) -> Any:
        """Evalúa una expresión JavaScript y retorna su valor directo."""
        return await self._evaluate_raw(expression)

    async def _evaluate_raw(self, expression: str) -> Any:
        """evaluate() sin span: para los sondeos internos de navigate()."""
        res = await self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if res.get("exceptionDetails"):
            details = res["exceptionDetails"]
            desc = details.get("exception", {}).get("description") or details.get("text", "JS Evaluation Exception")
            raise RuntimeError(f"Error evaluando JS: {desc}")
        return res.get("result", {}).get("value")

    @telemetry.traced("cdp", "navigate")
    async def navigate(self, url: str, timeout: float = 15.0) -> None:
        """Navega a una URL y espera a que el documento esté en estado complete o interactivo."""
        await self.call("Page.navigate", url=url)
        start = time.time()
        ready = False
        nav_eval_js = "(() => ({state: document.readyState, href: window.location.href}))()"
        while time.time() - start < timeout:
            try:
                res = await self._evaluate_raw(nav_eval_js)
                if isinstance(res, dict):
                    state = res.get("state")
                    current_url = res.get("href")
                    if state in ("interactive", "complete") and current_url and not current_url.startswith("about:"):
                        ready = True
                        break
            except Exception:
                pass
            await asyncio.sleep(0.05)
        telemetry.annotate(ready=ready)
        return True

    async def click(self, x: float, y: float) -> None:
        """Emula un click físico de mouse en las coordenadas indicadas."""
        await self.call("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1)
        fast = os.getenv("SIRIUS_FAST_CLICK", "0").lower() in ("1", "true", "yes")
        await asyncio.sleep(0.005 if fast else 0.03)
        await self.call("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)

    async def insert_text(self, text: str) -> None:
        """Selecciona todo el contenido del campo y escribe el nuevo texto."""
        # Select all previo
        mod = 2  # Control en Windows/Linux
        if platform.system() == "Darwin":
            mod = 4
        await self.call("Input.dispatchKeyEvent", type="keyDown", key="a", code="KeyA", modifiers=mod)
        await self.call("Input.insertText", text=text)

    async def press_enter(self) -> None:
        """Presiona y suelta la tecla Enter en el elemento actualmente enfocado."""
        # keyDown con text="\r" genera también el evento char: sin él Chrome no envía el formulario
        await self.call(
            "Input.dispatchKeyEvent",
            type="keyDown",
            key="Enter",
            code="Enter",
            windowsVirtualKeyCode=13,
            text="\r",
            unmodifiedText="\r",
        )
        fast = os.getenv("SIRIUS_FAST_CLICK", "0").lower() in ("1", "true", "yes")
        await asyncio.sleep(0.005 if fast else 0.03)
        await self.call("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)

    async def scroll(self, delta_y: int) -> None:
        """Emula scroll con la rueda del ratón."""
        await self.call("Input.dispatchMouseEvent", type="mouseWheel", x=500, y=400, deltaX=0, deltaY=delta_y)

    async def set_download_behavior(self, allow: bool = False, download_path: Optional[str] = None) -> bool:
        """
        Configura la política de descargas del navegador.
        Por defecto 'deny' (bloqueado para evitar malware o drive-by downloads encubiertos).
        Solo se activa temporalmente a 'allow' bajo orden explícita para extraer un documento o archivo.
        """
        behavior = "allow" if allow else "deny"
        self._downloads_allowed = allow
        params: Dict[str, Any] = {"behavior": behavior}
        if allow:
            target_dir = download_path or DEFAULT_DOWNLOADS_DIR
            os.makedirs(target_dir, exist_ok=True)
            params["downloadPath"] = os.path.abspath(target_dir)
            params["eventsEnabled"] = True
            self._current_download_dir = os.path.abspath(target_dir)
        else:
            self._current_download_dir = None

        success = False
        try:
            await self.call("Browser.setDownloadBehavior", **params)
            success = True
        except Exception:
            try:
                await self.call("Page.setDownloadBehavior", **params)
                success = True
            except Exception:
                pass
        return success

    @telemetry.traced("cdp", "download")
    async def download_file_or_document(
        self, url_or_selector: str, download_dir: Optional[str] = None, timeout: float = 30.0
    ) -> Dict[str, Any]:
        """
        Descarga explícitamente un documento o archivo cuando el usuario lo ordena (ej: 'descárgame esto').
        1. Desbloquea temporalmente las descargas hacia un directorio seguro.
        2. Dispara la descarga navegando a la URL del archivo o haciendo clic en el selector CSS.
        3. Espera la confirmación de la finalización de la descarga.
        4. Inmediatamente vuelve a bloquear ('deny') las descargas para restaurar el blindaje.
        """
        target_dir = download_dir or DEFAULT_DOWNLOADS_DIR
        os.makedirs(target_dir, exist_ok=True)
        files_before = set(os.listdir(target_dir))

        # Desbloqueo temporal bajo autorización explícita
        await self.set_download_behavior(allow=True, download_path=target_dir)
        try:
            if url_or_selector.startswith(("http://", "https://")):
                await self.call("Page.navigate", url=url_or_selector)
            else:
                escaped_sel = json.dumps(url_or_selector)
                click_js = f"""
                (() => {{
                    const el = document.querySelector({escaped_sel});
                    if (el) {{
                        el.click();
                        return true;
                    }}
                    return false;
                }})()
                """
                clicked = await self.evaluate(click_js)
                if not clicked:
                    return {
                        "status": "ERROR",
                        "message": f"No se encontró el elemento interactivo para descargar con el selector: {url_or_selector}",
                    }

            start_t = time.time()
            downloaded_file = None
            while (time.time() - start_t) < timeout:
                await asyncio.sleep(0.5)
                current_files = set(os.listdir(target_dir))
                new_files = current_files - files_before
                completed = [f for f in new_files if not f.endswith(".crdownload") and not f.endswith(".tmp")]
                if completed:
                    await asyncio.sleep(0.5)
                    downloaded_file = completed[0]
                    break

            if downloaded_file:
                full_path = os.path.join(target_dir, downloaded_file)
                file_size = os.path.getsize(full_path)
                return {
                    "status": "SUCCESS",
                    "filename": downloaded_file,
                    "path": full_path,
                    "size_bytes": file_size,
                    "message": f"Archivo descargado exitosamente bajo orden explícita: {downloaded_file} ({file_size} bytes)",
                }
            else:
                return {
                    "status": "TIMEOUT",
                    "message": "La descarga solicitada no finalizó dentro del tiempo límite establecido.",
                }
        finally:
            # RESTAURAR EL BLOQUEO INMEDIATAMENTE
            await self.set_download_behavior(allow=False)

    @telemetry.traced("cdp", "screenshot")
    async def screenshot(self, output_path: str, full_page: bool = False) -> str:
        """
        Captura una captura de pantalla del viewport o de la página completa y la guarda en output_path.
        Retorna la ruta absoluta del archivo guardado.
        """
        params: Dict[str, Any] = {
            "format": "png",
            "fromSurface": True,
            "captureBeyondViewport": full_page,
        }
        res = await self.call("Page.captureScreenshot", **params)
        data_b64 = res.get("data")
        if not data_b64:
            raise RuntimeError("Page.captureScreenshot no retornó datos válidos.")

        target_path = os.path.abspath(output_path)
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        img_bytes = base64.b64decode(data_b64)
        with open(target_path, "wb") as f:
            f.write(img_bytes)

        logger.info(f"📸 [CDPClient] Screenshot guardado en: {target_path} ({len(img_bytes)} bytes)")
        return target_path

    async def wait_until_stable(self, max_wait: float = 2.0, quiet_ms: int = 500) -> float:
        """
        Espera a que el documento esté 'complete' y el DOM lleve `quiet_ms` sin mutaciones,
        con `max_wait` como tope. Devuelve los segundos esperados. Reemplaza los sleep fijos.
        """
        probe = (
            "(() => {"
            " if (!window.__siriusMut) {"
            "  window.__siriusMut = {t: Date.now()};"
            "  try { new MutationObserver(() => { window.__siriusMut.t = Date.now(); })"
            "   .observe(document.documentElement || document, {subtree: true, childList: true, characterData: true, attributes: true}); } catch (e) {}"
            " }"
            " return {ready: document.readyState, quietMs: Date.now() - window.__siriusMut.t};"
            "})()"
        )
        start = time.monotonic()
        stable = False
        while time.monotonic() - start < max_wait:
            try:
                state = await self._evaluate_raw(probe) or {}
                if state.get("ready") == "complete" and state.get("quietMs", 0) >= quiet_ms:
                    stable = True
                    break
            except Exception:
                pass  # contexto destruido por una redirección: seguir sondeando
            await asyncio.sleep(0.1)
        waited = time.monotonic() - start
        telemetry.annotate(stable=stable, waited_s=round(waited, 3))
        return waited

    async def close(self) -> None:
        """Cierra la pestaña y el WebSocket. El navegador sigue vivo en el pool para la próxima llamada."""
        if self.target_id and self.ws and not self.ws.closed:
            with contextlib.suppress(Exception):
                await self.call("Target.closeTarget", targetId=self.target_id)

        if self._listener_task and not self._listener_task.done():
            self._listener_task.cancel()

        if self.ws and not self.ws.closed:
            await self.ws.close()

        if self.session and not self.session.closed:
            await self.session.close()

        if self._pooled:
            self._pooled = False
            POOL.release(self.port)

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()
