"""Refuerzo por uso del Vault: cada chunk devuelto por search() debe sumar un acceso."""

import sqlite3

import pytest

from memory_engine import GraphAwareMemoryEngine


@pytest.fixture
def engine(tmp_path):
    eng = GraphAwareMemoryEngine(db_path=tmp_path / "vault_test.db")
    conn = sqlite3.connect(str(eng.db_path), timeout=30.0)
    conn.executemany(
        "INSERT INTO vault_chunks (id, file_path, title, chunk_index, content, mtime, embedding, access_count) "
        "VALUES (?, ?, ?, 0, ?, strftime('%s','now'), NULL, 0)",
        [
            ("c1", "Vault/a.md", "Alfa", "contenido alfa"),
            ("c2", "Vault/b.md", "Beta", "contenido beta"),
            ("c3", "Vault/c.md", "Gamma", "contenido gamma"),
        ],
    )
    conn.commit()
    conn.close()
    # Búsqueda determinista sin modelos.
    eng._embed_text = lambda text: None
    eng._fetch_fts_rankings = lambda cur, query: {}
    eng.reranker = None
    yield eng
    eng.close()


def _access_counts(eng):
    conn = sqlite3.connect(str(eng.db_path), timeout=30.0)
    out = dict(conn.execute("SELECT id, access_count FROM vault_chunks").fetchall())
    conn.close()
    return out


def test_search_registra_acceso_solo_en_los_chunks_devueltos(engine, monkeypatch):
    sims = {"c1": 0.9, "c2": 0.8, "c3": 0.7}
    order = iter(sims.values())  # mismo orden en que SELECT devuelve c1, c2, c3
    monkeypatch.setattr(engine, "_compute_chunk_vector_similarity", lambda blob, qv, hv: next(order))

    res = engine.search("alfa", top_k=2, expand_graph=False, use_hyde=False, rerank=False)

    assert [r["id"] for r in res] == ["c1", "c2"]
    assert _access_counts(engine) == {"c1": 1, "c2": 1, "c3": 0}
