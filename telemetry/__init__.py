"""
telemetry.py — Seguimiento unificado de OrionXn y Sirius.

Un solo tipo de evento (span) con un trace_id por turno, propagado con contextvars:
    turno (Discord / API / MCP) -> llamadas al LLM -> herramientas -> Sirius / CDP.

Solo usa la biblioteca estándar, para que lo importen tanto el bot (OCI) como el
servidor MCP de Sirius (PC / Rigel) sin arrastrar dependencias del bot.

Destinos de cada span:
  - Log: una línea JSON (si se usó setup_logging) que Dozzle sigue mostrando.
  - SQLite `data/telemetry.db` (WAL, timeout 30s), escrito por un hilo en segundo plano
    para no bloquear el event loop.

DLP: nunca guardar prompts, argumentos completos ni URLs completas. Usar host_of() y hash_id().

Variables de entorno:
  ORION_NODE                       Nombre del nodo (por defecto, el hostname).
  ORION_TELEMETRY=0                Desactiva la escritura en SQLite (el contexto sigue funcionando).
  ORION_TELEMETRY_DB               Ruta explícita de la base (por defecto DATA_DIR/telemetry.db).
  ORION_TELEMETRY_RETENTION_DAYS   Días que se conservan los spans (por defecto 14).
  ORION_LOG_FORMAT=text            Logs en texto plano en vez de JSON.
  ORION_TELEMETRY_INGEST_URL       (Opcional, PC) URL de /api/telemetry/ingest para reenviar spans a OCI
                                   en segundo plano; sin ella se envían con `python sync_oci.py telemetry`.
"""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import contextvars
import functools
import hashlib
import inspect
import logging
import os
import queue
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union
from urllib.parse import urlparse

try:
    import orjson
except ImportError:
    import json as orjson  # type: ignore

try:
    import structlog
except ImportError:
    structlog = None  # type: ignore

logger = logging.getLogger("orionXn.telemetry")

_ROOT_DIR = Path(__file__).resolve().parent.parent
NODE = os.environ.get("ORION_NODE") or socket.gethostname()
MAX_ERROR_CHARS = 300
_QUEUE_MAX = 10_000
_BATCH_MAX = 200
_PURGE_EVERY_S = 3600.0
# Spans muy frecuentes que solo se loguean si fallan (siempre se guardan en SQLite)
_QUIET_KINDS = frozenset({"cdp"})
_URL_ARG_NAMES = ("url", "page_url", "url_or_selector", "start_url")

CallerSpec = Union[str, Callable[[], Optional[str]], None]

_SPAN_COLUMNS = (
    "span_id",
    "trace_id",
    "parent_id",
    "node",
    "caller",
    "kind",
    "name",
    "status",
    "ts",
    "duration_ms",
    "error_type",
    "error_msg",
    "attrs",
)
# Constante: las columnas son fijas, la consulta no se arma con datos de entrada
_PENDING_SQL = "SELECT " + ", ".join(_SPAN_COLUMNS) + " FROM spans WHERE forwarded = 0 ORDER BY ts LIMIT ?"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _env_enabled() -> bool:
    return os.environ.get("ORION_TELEMETRY", "1").strip().lower() not in ("0", "false", "off", "no")


def _default_db_path() -> Path:
    explicit = os.environ.get("ORION_TELEMETRY_DB")
    if explicit:
        return Path(explicit)
    data_dir = os.environ.get("DATA_DIR")
    if data_dir:
        return Path(data_dir) / "telemetry.db"
    # Misma carpeta por defecto que config.DATA_DIR (sin importar config: el MCP no debe cargar el bot)
    if os.name == "nt" or not os.path.exists("/root"):
        return _ROOT_DIR / "data" / "telemetry.db"
    return Path("/root/data") / "telemetry.db"


# =========================================================================
# DLP
# =========================================================================
def host_of(url: Optional[str]) -> Optional[str]:
    """Devuelve solo el host de una URL (nunca la ruta ni la query)."""
    if not url or not isinstance(url, str):
        return None
    try:
        return urlparse(url).hostname or None
    except ValueError:
        return None


_URL_RE = re.compile(r"https?://[^\s'\"<>]+")
_BEARER_RE = re.compile(r"(?i)\b(bearer|token|key|secret|password)([=:\s]+)\S+")


def scrub(text: str) -> str:
    """Reduce las URLs a su host y oculta valores tipo token en mensajes de error."""
    text = _URL_RE.sub(lambda m: f"https://{host_of(m.group(0)) or '?'}/…", text)
    return _BEARER_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)


def hash_id(value: Any) -> Optional[str]:
    """Hash corto y estable para identificar usuarios sin guardar su ID."""
    if value is None:
        return None
    return hashlib.sha256(f"orionXn:{value}".encode()).hexdigest()[:12]


# =========================================================================
# SPAN
# =========================================================================
class Span:
    """Un tramo de trabajo medido: turno, llamada al LLM, herramienta, acción de Sirius..."""

    def __init__(
        self, kind: str, name: str, *, trace_id: str, parent_id: Optional[str], caller: str, attrs: Dict[str, Any]
    ):
        self.trace_id = trace_id
        self.span_id = secrets.token_hex(8)
        self.parent_id = parent_id
        self.kind = kind
        self.name = name
        self.caller = caller
        self.node = NODE
        self.attrs: Dict[str, Any] = {k: v for k, v in attrs.items() if v is not None}
        self.status = "ok"
        self.error_type: Optional[str] = None
        self.error_msg: Optional[str] = None
        self.ts = _utc_now_iso()
        self.duration_ms: Optional[float] = None
        self._t0 = time.perf_counter()
        self._ended = False

    def set(self, **attrs: Any) -> Span:
        self.attrs.update({k: v for k, v in attrs.items() if v is not None})
        return self

    def fail(self, error: Union[BaseException, str], status: str = "error") -> Span:
        self.status = status
        if isinstance(error, BaseException):
            self.error_type = type(error).__name__
            self.error_msg = scrub(str(error))[:MAX_ERROR_CHARS] or None
        else:
            self.error_msg = scrub(str(error))[:MAX_ERROR_CHARS] or None
        return self

    def end(self, status: Optional[str] = None, error: Union[BaseException, str, None] = None) -> None:
        if self._ended:
            return
        self._ended = True
        if error is not None:
            self.fail(error, status or "error")
        elif status:
            self.status = status
        self.duration_ms = round((time.perf_counter() - self._t0) * 1000, 2)
        _emit(self)

    def to_record(self) -> Dict[str, Any]:
        return {
            "span_id": self.span_id,
            "trace_id": self.trace_id,
            "parent_id": self.parent_id,
            "node": self.node,
            "caller": self.caller,
            "kind": self.kind,
            "name": self.name,
            "status": self.status,
            "ts": self.ts,
            "duration_ms": self.duration_ms,
            "error_type": self.error_type,
            "error_msg": self.error_msg,
            "attrs": self.attrs,
        }


_current_span: contextvars.ContextVar[Optional[Span]] = contextvars.ContextVar("orion_current_span", default=None)
_cv_trace_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("trace_id", default=None)
_cv_node_id: contextvars.ContextVar[str] = contextvars.ContextVar("node_id", default=NODE)
_cv_span_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("span_id", default=None)


def _orjson_serializer(obj: Any, **kw: Any) -> str:
    return orjson.dumps(obj, default=str).decode("utf-8")


def current_span() -> Optional[Span]:
    return _current_span.get()


def current_trace_id() -> Optional[str]:
    s = _current_span.get()
    return s.trace_id if s else None


def annotate(**attrs: Any) -> None:
    """Añade atributos al span activo (si hay uno)."""
    s = _current_span.get()
    if s is not None:
        s.set(**attrs)


def set_caller(caller: str) -> None:
    """Corrige el caller de la traza activa. Solo afecta a la raíz y a los hijos que se creen después."""
    s = _current_span.get()
    if s is not None and s.parent_id is None and caller:
        s.caller = caller


def _resolve_caller(caller: CallerSpec) -> str:
    if callable(caller):
        try:
            caller = caller()
        except Exception:
            caller = None
    return caller or "internal"


def start_span(kind: str, name: str, caller: CallerSpec = None, **attrs: Any) -> Span:
    """
    Crea un span hijo del activo, sin activarlo. Hay que cerrarlo con span.end().
    Útil en bucles con reintentos donde un `with` obligaría a reindentar mucho código.
    `caller` solo se usa si es la raíz de la traza; los hijos heredan el del padre.
    """
    parent = _current_span.get()
    if parent is not None:
        return Span(kind, name, trace_id=parent.trace_id, parent_id=parent.span_id, caller=parent.caller, attrs=attrs)
    return Span(kind, name, trace_id=secrets.token_hex(16), parent_id=None, caller=_resolve_caller(caller), attrs=attrs)


def _status_for_exception(exc: BaseException) -> str:
    if isinstance(exc, asyncio.TimeoutError | TimeoutError):
        return "timeout"
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    return "error"


class _SpanScope:
    """Context manager (sync y async) que activa el span mientras dura el bloque."""

    def __init__(self, kind: str, name: str, caller: CallerSpec, attrs: Dict[str, Any]):
        self._kind = kind
        self._name = name
        self._caller = caller
        self._attrs = attrs
        self._token: Optional[contextvars.Token] = None
        self.span: Optional[Span] = None

    def __enter__(self) -> Span:
        self.span = start_span(self._kind, self._name, self._caller, **self._attrs)
        self._token = _current_span.set(self.span)
        _cv_trace_id.set(self.span.trace_id)
        _cv_node_id.set(self.span.node)
        _cv_span_id.set(self.span.span_id)
        if structlog is not None:
            structlog.contextvars.bind_contextvars(
                trace_id=self.span.trace_id,
                node_id=self.span.node,
                span_id=self.span.span_id,
            )
        return self.span

    def __exit__(self, exc_type, exc, tb) -> bool:
        assert self.span is not None
        try:
            if exc is not None:
                self.span.fail(exc, _status_for_exception(exc))
        finally:
            if self._token is not None:
                try:
                    _current_span.reset(self._token)
                except ValueError:
                    # El token se creó en otro contexto (p. ej. generador cerrado desde otra tarea)
                    _current_span.set(None)
            parent = current_span()
            if parent is not None:
                _cv_trace_id.set(parent.trace_id)
                _cv_node_id.set(parent.node)
                _cv_span_id.set(parent.span_id)
                if structlog is not None:
                    structlog.contextvars.bind_contextvars(
                        trace_id=parent.trace_id,
                        node_id=parent.node,
                        span_id=parent.span_id,
                    )
            else:
                _cv_trace_id.set(None)
                _cv_span_id.set(None)
                if structlog is not None:
                    structlog.contextvars.unbind_contextvars("trace_id", "span_id")
            self.span.end()
        return False

    async def __aenter__(self) -> Span:
        return self.__enter__()

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return self.__exit__(exc_type, exc, tb)


def span(kind: str, name: str, caller: CallerSpec = None, **attrs: Any) -> _SpanScope:
    """
    Abre un span y lo deja activo durante el bloque (`with` o `async with`).
    Si el bloque lanza una excepción, el span queda en error/timeout y la excepción se propaga.
    """
    return _SpanScope(kind, name, caller, attrs)


def _url_attrs(sig: inspect.Signature, args: tuple, kwargs: dict) -> Dict[str, Any]:
    try:
        bound = sig.bind_partial(*args, **kwargs)
    except TypeError:
        return {}
    for arg_name in _URL_ARG_NAMES:
        val = bound.arguments.get(arg_name)
        if isinstance(val, str) and val.startswith(("http://", "https://")):
            return {"host": host_of(val)}
    return {}


def traced(kind: str, name: Optional[str] = None, *, caller: CallerSpec = None, **static_attrs: Any) -> Callable:
    """
    Decorador que envuelve una función (sync o async) en un span.
    Conserva nombre, firma y anotaciones (functools.wraps), así que los esquemas que
    genera el SDK de MCP a partir de la firma no cambian.
    Registra el host de los argumentos `url`/`page_url`/`url_or_selector` y el tamaño de la salida.
    """

    def decorator(fn: Callable) -> Callable:
        span_name = name or fn.__name__
        sig = inspect.signature(fn)

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                async with span(kind, span_name, caller, **static_attrs, **_url_attrs(sig, args, kwargs)) as s:
                    result = await fn(*args, **kwargs)
                    if isinstance(result, str):
                        s.set(output_chars=len(result))
                    return result

            return async_wrapper

        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            with span(kind, span_name, caller, **static_attrs, **_url_attrs(sig, args, kwargs)) as s:
                result = fn(*args, **kwargs)
                if isinstance(result, str):
                    s.set(output_chars=len(result))
                return result

        return sync_wrapper

    return decorator


# =========================================================================
# ESCRITURA EN SQLITE (hilo en segundo plano)
# =========================================================================
def _open_db(db_path: Path) -> sqlite3.Connection:
    """Abre (y crea si falta) la base de spans con WAL."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS spans (
            span_id TEXT PRIMARY KEY,
            trace_id TEXT NOT NULL,
            parent_id TEXT,
            node TEXT,
            caller TEXT,
            kind TEXT,
            name TEXT,
            status TEXT,
            ts TEXT,
            duration_ms REAL,
            error_type TEXT,
            error_msg TEXT,
            attrs TEXT,
            forwarded INTEGER DEFAULT 0
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_spans_trace ON spans(trace_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_spans_kind_ts ON spans(kind, ts)")
    conn.commit()
    return conn


class _SpanWriter:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.queue: queue.Queue[Dict[str, Any]] = queue.Queue(maxsize=_QUEUE_MAX)
        self.dropped = 0
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def put(self, record: Dict[str, Any]) -> None:
        self._ensure_started()
        try:
            self.queue.put_nowait(record)
        except queue.Full:
            self.dropped += 1

    def _ensure_started(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="orion-telemetry-writer", daemon=True)
                self._thread.start()

    def _connect(self) -> sqlite3.Connection:
        return _open_db(self.db_path)

    def _insert(self, conn: sqlite3.Connection, batch: List[Dict[str, Any]]) -> None:
        rows = [
            tuple(
                orjson.dumps(rec.get("attrs") or {}, default=str).decode("utf-8") if col == "attrs" else rec.get(col)
                for col in _SPAN_COLUMNS
            )
            for rec in batch
        ]
        placeholders = ", ".join("?" for _ in _SPAN_COLUMNS)
        conn.executemany(  # safe-sql: columnas de _SPAN_COLUMNS (constante), valores con ?
            f"INSERT OR IGNORE INTO spans ({', '.join(_SPAN_COLUMNS)}) VALUES ({placeholders})",
            rows,
        )
        conn.commit()

    def _purge(self, conn: sqlite3.Connection) -> None:
        try:
            days = int(os.environ.get("ORION_TELEMETRY_RETENTION_DAYS", "14"))
        except ValueError:
            days = 14
        cutoff = (
            (datetime.now(timezone.utc) - timedelta(days=days))
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        conn.execute("DELETE FROM spans WHERE ts < ?", (cutoff,))
        conn.commit()

    def _run(self) -> None:
        conn: Optional[sqlite3.Connection] = None
        last_purge = 0.0
        while not self._stop.is_set():
            try:
                first = self.queue.get(timeout=1.0)
            except queue.Empty:
                continue
            batch = [first]
            while len(batch) < _BATCH_MAX and not self.queue.empty():
                with contextlib.suppress(queue.Empty):
                    batch.append(self.queue.get_nowait())
            try:
                if conn is None:
                    conn = self._connect()
                self._insert(conn, batch)
                if time.monotonic() - last_purge > _PURGE_EVERY_S:
                    self._purge(conn)
                    last_purge = time.monotonic()
            except Exception as e:
                logger.warning("⚠️ [Telemetry] No se pudieron guardar %d spans en %s: %s", len(batch), self.db_path, e)
                if conn is not None:
                    with contextlib.suppress(Exception):
                        conn.close()
                conn = None
            finally:
                for _ in batch:
                    self.queue.task_done()
        if conn is not None:
            conn.close()

    def flush(self, timeout: float = 5.0) -> bool:
        """Espera a que se escriban los spans pendientes. Devuelve True si quedó vacía."""
        deadline = time.monotonic() + timeout
        while self.queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.02)
        return self.queue.unfinished_tasks == 0

    def stop(self) -> None:
        self._stop.set()


_writer: Optional[_SpanWriter] = None
_writer_lock = threading.Lock()
_db_enabled = _env_enabled()


def _get_writer() -> _SpanWriter:
    global _writer
    if _writer is None:
        with _writer_lock:
            if _writer is None:
                _writer = _SpanWriter(_default_db_path())
    return _writer


def configure(db_path: Union[str, Path, None] = None, enabled: Optional[bool] = None) -> None:
    """Cambia la base de destino o activa/desactiva la escritura (tests, scripts)."""
    global _writer, _db_enabled
    with _writer_lock:
        if _writer is not None:
            _writer.flush(2.0)
            _writer.stop()
        _writer = _SpanWriter(Path(db_path)) if db_path else None
    if enabled is not None:
        _db_enabled = enabled


def flush(timeout: float = 5.0) -> bool:
    if _writer is None:
        return True
    return _writer.flush(timeout)


def db_path() -> Path:
    return _get_writer().db_path


atexit.register(lambda: flush(2.0))


def _emit(s: Span) -> None:
    record = s.to_record()
    if s.status in ("ok", "fallback"):
        level = logging.DEBUG if s.kind in _QUIET_KINDS else logging.INFO
    else:
        level = logging.WARNING
    if logger.isEnabledFor(level):
        err = (
            f" | {s.error_type or 'error'}: {s.error_msg}"
            if s.status not in ("ok", "fallback") and (s.error_msg or s.error_type)
            else ""
        )
        logger.log(
            level, "[%s] %s %s %.1fms%s", s.kind, s.name, s.status, s.duration_ms or 0.0, err, extra={"span": record}
        )
    if _db_enabled:
        with contextlib.suppress(Exception):
            _get_writer().put(record)


# =========================================================================
# REENVÍO ENTRE NODOS (Rigel en el PC -> OCI)
# =========================================================================
_INGEST_MAX_ATTRS = 4000
FORWARD_BATCH = 500


def _row_to_record(row: sqlite3.Row) -> Dict[str, Any]:
    rec = {col: row[col] for col in _SPAN_COLUMNS}
    try:
        rec["attrs"] = orjson.loads(rec["attrs"] or "{}")
    except Exception:
        rec["attrs"] = {}
    return rec


def pending_spans(limit: int = FORWARD_BATCH, path: Union[str, Path, None] = None) -> List[Dict[str, Any]]:
    """Spans de este nodo que aún no se enviaron a OCI (forwarded=0), los más antiguos primero."""
    flush(2.0)
    conn = _open_db(Path(path) if path else db_path())
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(_PENDING_SQL, (limit,)).fetchall()
    finally:
        conn.close()
    return [_row_to_record(r) for r in rows]


def mark_forwarded(span_ids: List[str], path: Union[str, Path, None] = None) -> None:
    if not span_ids:
        return
    conn = _open_db(Path(path) if path else db_path())
    try:
        conn.executemany("UPDATE spans SET forwarded = 1 WHERE span_id = ?", [(sid,) for sid in span_ids])
        conn.commit()
    finally:
        conn.close()


def _clean_record(rec: Any) -> Optional[tuple]:
    """Valida un span recibido de otro nodo. Devuelve la fila a insertar o None si no sirve."""
    if not isinstance(rec, dict):
        return None
    if not all(isinstance(rec.get(k), str) and rec.get(k) for k in ("span_id", "trace_id", "kind", "name", "ts")):
        return None
    attrs = rec.get("attrs") if isinstance(rec.get("attrs"), dict) else {}
    attrs_json = orjson.dumps(attrs, default=str).decode("utf-8")
    if len(attrs_json) > _INGEST_MAX_ATTRS:
        attrs_json = '{"truncated": true}'
    try:
        duration = float(rec["duration_ms"]) if rec.get("duration_ms") is not None else None
    except (TypeError, ValueError):
        duration = None
    short = lambda v, n=120: str(v)[:n] if v is not None else None  # noqa: E731
    return (
        short(rec["span_id"], 64),
        short(rec["trace_id"], 64),
        short(rec.get("parent_id"), 64),
        short(rec.get("node"), 80),
        short(rec.get("caller"), 80),
        short(rec["kind"], 40),
        short(rec["name"], 200),
        short(rec.get("status") or "ok", 20),
        short(rec["ts"], 40),
        duration,
        short(rec.get("error_type"), 80),
        short(rec.get("error_msg"), MAX_ERROR_CHARS),
        attrs_json,
    )


def ingest(records: List[Any], path: Union[str, Path, None] = None) -> int:
    """
    Guarda spans enviados por otro nodo (POST /api/telemetry/ingest). Quedan con forwarded=1
    para no reenviarlos. Ignora duplicados (mismo span_id) y filas mal formadas. Devuelve las nuevas.
    """
    rows = [r for r in (_clean_record(rec) for rec in records or []) if r is not None]
    if not rows:
        return 0
    conn = _open_db(Path(path) if path else db_path())
    try:
        before = conn.total_changes
        conn.executemany(  # safe-sql: columnas de _SPAN_COLUMNS (constante), valores con ?
            f"INSERT OR IGNORE INTO spans ({', '.join(_SPAN_COLUMNS)}, forwarded) "
            f"VALUES ({', '.join('?' for _ in _SPAN_COLUMNS)}, 1)",
            rows,
        )
        conn.commit()
        return conn.total_changes - before
    finally:
        conn.close()


def forward_pending(
    send: Callable[[List[Dict[str, Any]]], Any],
    batch: int = FORWARD_BATCH,
    max_batches: int = 50,
    path: Union[str, Path, None] = None,
) -> int:
    """
    Envía los spans pendientes por lotes con `send(records)` (HTTP o SSH, lo decide el llamador)
    y los marca como enviados solo si `send` no lanza. Devuelve cuántos se enviaron.
    """
    sent = 0
    for _ in range(max_batches):
        records = pending_spans(batch, path)
        if not records:
            break
        send(records)
        mark_forwarded([r["span_id"] for r in records], path)
        sent += len(records)
        if len(records) < batch:
            break
    return sent


def http_sender(url: str, token: str, timeout: float = 30.0) -> Callable[[List[Dict[str, Any]]], Any]:
    """Sender para forward_pending que hace POST directo (p. ej. por Tailscale)."""
    import urllib.request

    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError(f"URL de ingesta no válida: {url}")

    def send(records: List[Dict[str, Any]]) -> Any:
        body = orjson.dumps({"spans": records, "origin_node": NODE}, default=str)
        req = urllib.request.Request(  # noqa: S310
            url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (URL de configuración)
            return orjson.loads(resp.read() or b"{}")

    return send


def start_forwarder(url: Optional[str] = None, token: Optional[str] = None, interval_s: float = 300.0) -> bool:
    """
    Reenvía en segundo plano cada `interval_s` si hay ORION_TELEMETRY_INGEST_URL (y token en
    ORION_TELEMETRY_INGEST_TOKEN o DEADMAN_SECRET_KEY). Sin URL no hace nada: el envío queda
    para `python sync_oci.py telemetry` (por SSH, sin abrir puertos).
    """
    url = url or os.environ.get("ORION_TELEMETRY_INGEST_URL", "").strip()
    token = token or os.environ.get("ORION_TELEMETRY_INGEST_TOKEN") or os.environ.get("DEADMAN_SECRET_KEY", "")
    if not url or not token or not _db_enabled:
        return False
    send = http_sender(url, token)

    def loop() -> None:
        while True:
            time.sleep(interval_s)
            try:
                n = forward_pending(send)
                if n:
                    logger.info("📤 [Telemetry] %d spans enviados a %s", n, host_of(url))
            except Exception as e:
                logger.warning("⚠️ [Telemetry] No se pudieron enviar spans a %s: %s", host_of(url), e)

    threading.Thread(target=loop, name="orion-telemetry-forwarder", daemon=True).start()
    return True


# =========================================================================
# LOGGING
# =========================================================================
class JsonFormatter(logging.Formatter):
    """Una línea JSON por registro. Los registros de span incluyen todos sus campos."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        span_record = getattr(record, "span", None)
        if isinstance(span_record, dict):
            for key, val in span_record.items():
                payload["span_start" if key == "ts" else key] = val
        else:
            trace_id = current_trace_id()
            if trace_id:
                payload["trace_id"] = trace_id
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return orjson.dumps(payload, default=str).decode("utf-8")


TEXT_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def setup_logging(
    level: int = logging.INFO, stream: Any = None, fmt: Optional[str] = None, force: bool = False
) -> bool:
    """
    Configura el logger raíz con salida JSON (o texto si ORION_LOG_FORMAT=text).
    Igual que logging.basicConfig, no hace nada si el raíz ya tiene handlers (salvo force=True),
    así que importar módulos que lo llaman no pisa la configuración del bot.
    Devuelve True si configuró el logging.
    """
    root = logging.getLogger()
    if root.handlers and not force:
        return False
    if force:
        for h in list(root.handlers):
            root.removeHandler(h)
    chosen = (fmt or os.environ.get("ORION_LOG_FORMAT", "json")).strip().lower()
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter() if chosen == "json" else logging.Formatter(TEXT_FORMAT))
    root.addHandler(handler)
    root.setLevel(level)
    return True


def configure_structlog(stream: Any = None) -> None:
    """Configura structlog para serialización JSON de alto rendimiento con orjson y contextvars."""
    if structlog is None:
        return
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(serializer=_orjson_serializer),
        ],
        logger_factory=structlog.PrintLoggerFactory(file=stream or sys.stdout),
        cache_logger_on_first_use=True,
    )


configure_structlog()


def get_structured_logger(name: str = "orionXn") -> Any:
    """Obtiene un logger estructurado con enlace automático a contextvars (trace_id, node_id, span_id)."""
    if structlog is None:
        return logging.getLogger(name)
    return structlog.get_logger(name)


struct_logger: structlog.BoundLogger = get_structured_logger("orionXn")
