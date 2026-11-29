"""
Paso 6 del seguimiento: los spans de Rigel (PC) viajan a OCI por lotes y no se duplican.
"""

import sqlite3

import pytest

import telemetry


@pytest.fixture
def pc_db(tmp_path):
    path = tmp_path / "pc.db"
    telemetry.configure(path, enabled=True)
    yield path
    telemetry.configure(None)


def _make_spans(n, kind="sirius"):
    for i in range(n):
        with telemetry.span(kind, f"tool_{i}", "mcp:rigel", host="example.com"):
            pass
    assert telemetry.flush(5.0)


def _count(path, where="1=1"):
    conn = sqlite3.connect(str(path))
    try:
        if "forwarded = 1" in where:
            return conn.execute("SELECT COUNT(*) FROM spans WHERE forwarded = 1").fetchone()[0]
        return conn.execute("SELECT COUNT(*) FROM spans").fetchone()[0]
    finally:
        conn.close()


def test_forward_moves_pending_spans_once(pc_db, tmp_path):
    oci_db = tmp_path / "oci.db"
    _make_spans(7)
    batches = []

    def send(records):
        batches.append(len(records))
        return {"inserted": telemetry.ingest(records, path=oci_db)}

    assert telemetry.forward_pending(send, batch=3) == 7
    assert batches == [3, 3, 1]
    assert _count(oci_db) == 7 and _count(oci_db, "forwarded = 1") == 7  # en OCI no se reenvían
    assert telemetry.pending_spans() == []
    assert telemetry.forward_pending(send) == 0  # nada nuevo
    # Reenviar lo mismo (p. ej. tras un fallo de red a mitad) no duplica
    conn = sqlite3.connect(str(pc_db))
    conn.execute("UPDATE spans SET forwarded = 0")
    conn.commit()
    conn.close()
    assert telemetry.forward_pending(send) == 7
    assert _count(oci_db) == 7


def test_failed_send_keeps_spans_pending(pc_db):
    _make_spans(2)

    def send(records):
        raise ConnectionError("sin red")

    with pytest.raises(ConnectionError):
        telemetry.forward_pending(send)
    assert len(telemetry.pending_spans()) == 2


def test_ingest_drops_malformed_and_truncates(tmp_path):
    good = {
        "span_id": "a1",
        "trace_id": "t1",
        "kind": "sirius",
        "name": "x",
        "ts": "2026-10-20T00:00:00.000Z",
        "duration_ms": "12.5",
        "attrs": {"big": "y" * 10_000},
        "error_msg": "e" * 5000,
    }
    rows = [good, {"span_id": "b"}, "basura", None, {**good, "span_id": ""}]
    db = tmp_path / "oci.db"
    assert telemetry.ingest(rows, path=db) == 1
    conn = sqlite3.connect(str(db))
    attrs, msg, dur = conn.execute("SELECT attrs, error_msg, duration_ms FROM spans").fetchone()
    conn.close()
    assert attrs == '{"truncated": true}' and len(msg) == telemetry.MAX_ERROR_CHARS and dur == 12.5


def test_http_sender_rejects_non_http_urls():
    with pytest.raises(ValueError):
        telemetry.http_sender("file:///etc/passwd", "x")


def test_forwarder_stays_off_without_url(monkeypatch):
    monkeypatch.delenv("ORION_TELEMETRY_INGEST_URL", raising=False)
    assert telemetry.start_forwarder() is False
