import asyncio
import inspect
import io
import json
import logging
import sqlite3

import pytest

import telemetry


@pytest.fixture()
def tdb(tmp_path):
    db = tmp_path / "telemetry.db"
    telemetry.configure(db_path=db, enabled=True)
    yield db
    telemetry.flush(5.0)
    telemetry.configure(db_path=None)


def _rows(db):
    assert telemetry.flush(5.0)
    conn = sqlite3.connect(str(db), timeout=30.0)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM spans ORDER BY ts")]
    conn.close()
    for r in rows:
        r["attrs"] = json.loads(r["attrs"] or "{}")
    return rows


async def test_nested_spans_share_trace_and_parent(tdb):
    async with telemetry.span("turn", "agent_loop", caller="discord", perm_level=0) as turn:
        async with telemetry.span("tool", "web_search", caller="api") as tool:
            assert telemetry.current_span() is tool
        assert telemetry.current_span() is turn
    assert telemetry.current_span() is None

    rows = {r["name"]: r for r in _rows(tdb)}
    assert rows["web_search"]["trace_id"] == rows["agent_loop"]["trace_id"]
    assert rows["web_search"]["parent_id"] == rows["agent_loop"]["span_id"]
    # El caller solo lo fija la raíz; los hijos lo heredan
    assert rows["web_search"]["caller"] == "discord"
    assert rows["agent_loop"]["attrs"] == {"perm_level": 0}
    assert rows["agent_loop"]["duration_ms"] >= rows["web_search"]["duration_ms"]


async def test_parallel_tasks_keep_their_own_span(tdb):
    async def tool(name, delay):
        async with telemetry.span("tool", name):
            await asyncio.sleep(delay)
            return telemetry.current_span().name

    async with telemetry.span("turn", "agent_loop", caller="discord"):
        names = await asyncio.gather(tool("a", 0.02), tool("b", 0.01))
    assert names == ["a", "b"]

    rows = {r["name"]: r for r in _rows(tdb)}
    assert rows["a"]["parent_id"] == rows["agent_loop"]["span_id"]
    assert rows["b"]["parent_id"] == rows["agent_loop"]["span_id"]


async def test_exception_marks_error_and_propagates(tdb):
    with pytest.raises(ImportError):
        async with telemetry.span("tool", "sirius_audit"):
            raise ImportError("No module named 'mcp'")
    (row,) = _rows(tdb)
    assert row["status"] == "error"
    assert row["error_type"] == "ImportError"
    assert row["error_msg"] == "No module named 'mcp'"


async def test_timeout_status(tdb):
    with pytest.raises(asyncio.TimeoutError):
        async with telemetry.span("tool", "sirius_hunt"):
            await asyncio.wait_for(asyncio.sleep(1), timeout=0.01)
    (row,) = _rows(tdb)
    assert row["status"] == "timeout"


def test_error_message_is_truncated(tdb):
    with telemetry.span("tool", "x") as s:
        s.fail("e" * 1000)
    (row,) = _rows(tdb)
    assert len(row["error_msg"]) == telemetry.MAX_ERROR_CHARS


def test_start_span_without_activation(tdb):
    with telemetry.span("turn", "loop", caller="discord") as turn:
        s1 = telemetry.start_span("llm", "omniroute/m", attempt=1)
        assert telemetry.current_span() is turn
        s1.end(error=RuntimeError("rate limit"))
        s2 = telemetry.start_span("llm", "groq/m", attempt=2, fallback_from="omniroute")
        s2.set(tokens_in=10)
        s2.end()
        s2.end()  # cerrar dos veces no duplica
    rows = {r["name"]: r for r in _rows(tdb)}
    assert len(rows) == 3
    assert rows["omniroute/m"]["status"] == "error"
    assert rows["groq/m"]["attrs"] == {"attempt": 2, "fallback_from": "omniroute", "tokens_in": 10}
    assert rows["groq/m"]["parent_id"] == turn.span_id


async def test_traced_keeps_signature_and_records_host(tdb):
    async def check_stock(url: str, keywords: str | None = None) -> str:
        """Doc original."""
        return "IN_STOCK"

    wrapped = telemetry.traced("sirius", caller="mcp")(check_stock)
    assert wrapped.__name__ == "check_stock"
    assert wrapped.__doc__ == "Doc original."
    assert inspect.signature(wrapped) == inspect.signature(check_stock)
    assert inspect.iscoroutinefunction(wrapped)

    assert await wrapped(url="https://www.ovh.com/es/servers?x=secreto") == "IN_STOCK"
    (row,) = _rows(tdb)
    assert row["caller"] == "mcp"
    assert row["kind"] == "sirius"
    assert row["attrs"] == {"host": "www.ovh.com", "output_chars": 8}
    # DLP: nunca la URL completa
    assert "secreto" not in json.dumps(row)


def test_traced_sync_and_callable_caller(tdb):
    @telemetry.traced("decision", "predict_choice", caller=lambda: "mcp:antigravity")
    def predict(x):
        return x * 2

    assert predict(3) == 6
    (row,) = _rows(tdb)
    assert row["caller"] == "mcp:antigravity"


def test_disabled_does_not_write(tmp_path):
    db = tmp_path / "off.db"
    telemetry.configure(db_path=db, enabled=False)
    try:
        with telemetry.span("tool", "x"):
            pass
        telemetry.flush(2.0)
        assert not db.exists()
    finally:
        telemetry.configure(db_path=None, enabled=True)


def test_json_formatter_includes_span_and_trace(tdb):
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(telemetry.JsonFormatter())
    log = logging.getLogger("orionXn.test_json")
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    tel_logger = logging.getLogger("orionXn.telemetry")
    tel_logger.addHandler(handler)
    tel_logger.setLevel(logging.INFO)
    try:
        with telemetry.span("turn", "agent_loop", caller="discord") as s:
            log.info("🔧 mensaje con emoji")
        lines = [json.loads(line) for line in buf.getvalue().splitlines()]
    finally:
        log.removeHandler(handler)
        tel_logger.removeHandler(handler)

    plain, span_line = lines
    assert plain["msg"] == "🔧 mensaje con emoji"
    assert plain["trace_id"] == s.trace_id
    assert span_line["kind"] == "turn"
    assert span_line["span_id"] == s.span_id
    assert "span_start" in span_line


def test_setup_logging_respects_existing_handlers():
    root = logging.getLogger()
    saved = list(root.handlers)
    sentinel = logging.NullHandler()
    try:
        for h in saved:
            root.removeHandler(h)
        root.addHandler(sentinel)
        assert telemetry.setup_logging() is False
        assert root.handlers == [sentinel]
    finally:
        root.removeHandler(sentinel)
        for h in saved:
            root.addHandler(h)


def test_dlp_helpers():
    assert telemetry.host_of("https://user:pw@10.0.0.1:8080/a?b=c") == "10.0.0.1"
    assert telemetry.host_of("no es url") is None
    assert telemetry.host_of(None) is None
    assert telemetry.hash_id(256492108041551873) == telemetry.hash_id("256492108041551873")
    assert "256492108041551873" not in telemetry.hash_id(256492108041551873)
    assert telemetry.hash_id(None) is None


def test_error_messages_are_scrubbed(tdb):
    with telemetry.span("tool", "web_render_dynamic") as s:
        s.fail("❌ Error renderizando en 'https://shop.example.com/cart?session=abc123': Bearer sk-live-XYZ")
    (row,) = _rows(tdb)
    assert "abc123" not in row["error_msg"]
    assert "sk-live-XYZ" not in row["error_msg"]
    assert "shop.example.com" in row["error_msg"]


def test_structlog_contextvars_auto_binding():
    import io

    import orjson

    buf = io.StringIO()
    telemetry.configure_structlog(stream=buf)
    log = telemetry.get_structured_logger("orionXn.test")

    # Outside any span: trace_id and span_id are absent
    log.info("outside_span", metric=1)
    line1 = orjson.loads(buf.getvalue().splitlines()[-1])
    assert line1["event"] == "outside_span"
    assert line1["metric"] == 1
    assert "trace_id" not in line1
    assert line1["node_id"] == telemetry.NODE

    # Inside parent span: trace_id and span_id automatically bound
    with telemetry.span("omniroute", "route_request", caller="test") as parent_span:
        log.info("omniroute_routing", latency_ms=15.4)
        line2 = orjson.loads(buf.getvalue().splitlines()[-1])
        assert line2["event"] == "omniroute_routing"
        assert line2["trace_id"] == parent_span.trace_id
        assert line2["span_id"] == parent_span.span_id
        assert line2["node_id"] == parent_span.node
        assert line2["latency_ms"] == 15.4

        # Inside child nested span: span_id updates, trace_id preserved
        with telemetry.span("llm", "groq_call") as child_span:
            log.info("llm_invoke", tokens=120)
            line3 = orjson.loads(buf.getvalue().splitlines()[-1])
            assert line3["event"] == "llm_invoke"
            assert line3["trace_id"] == parent_span.trace_id
            assert line3["span_id"] == child_span.span_id
            assert line3["tokens"] == 120

        # After child span ends: restored to parent span_id
        log.info("parent_post_child")
        line4 = orjson.loads(buf.getvalue().splitlines()[-1])
        assert line4["event"] == "parent_post_child"
        assert line4["trace_id"] == parent_span.trace_id
        assert line4["span_id"] == parent_span.span_id

    # After parent span ends: unbound
    log.info("after_all_spans")
    line5 = orjson.loads(buf.getvalue().splitlines()[-1])
    assert line5["event"] == "after_all_spans"
    assert "trace_id" not in line5
    assert "span_id" not in line5
