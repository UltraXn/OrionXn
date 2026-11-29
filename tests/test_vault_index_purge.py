"""index_vault debe purgar del índice las notas que ya no existen en disco."""

import sqlite3

import pytest

from memory_engine import GraphAwareMemoryEngine


@pytest.fixture
def engine(tmp_path):
    eng = GraphAwareMemoryEngine(db_path=tmp_path / "vault_index.db")
    eng._embed_batch = lambda texts: [None] * len(texts)  # sin modelos: determinista y rápido
    yield eng
    eng.close()


@pytest.fixture
def vault(tmp_path):
    v = tmp_path / "Vault"
    (v / "10-Notas").mkdir(parents=True)
    (v / "90-Vault-Principal").mkdir()
    (v / "10-Notas" / "Vieja.md").write_text("# Vieja\nTexto obsoleto que enlaza a [[Destino]].\n", encoding="utf-8")
    (v / "10-Notas" / "Fija.md").write_text("# Fija\nNota que sigue existiendo.\n", encoding="utf-8")
    return v


def _rows(eng, file_path):
    conn = sqlite3.connect(str(eng.db_path), timeout=30.0)
    try:
        return {
            "vault_nodes": conn.execute(
                "SELECT COUNT(*) FROM vault_nodes WHERE file_path = ?", (file_path,)
            ).fetchone()[0],
            "vault_chunks": conn.execute(
                "SELECT COUNT(*) FROM vault_chunks WHERE file_path = ?", (file_path,)
            ).fetchone()[0],
            "vault_chunks_fts": conn.execute(
                "SELECT COUNT(*) FROM vault_chunks_fts WHERE file_path = ?", (file_path,)
            ).fetchone()[0],
        }
    finally:
        conn.close()


def _edges_from(eng, title):
    conn = sqlite3.connect(str(eng.db_path), timeout=30.0)
    try:
        return {r[0] for r in conn.execute("SELECT target_title FROM vault_edges WHERE source_title = ?", (title,))}
    finally:
        conn.close()


def test_nota_borrada_desaparece_de_todas_las_tablas(engine, vault):
    engine.index_vault(vault)
    assert _rows(engine, "10-Notas/Vieja.md") == {"vault_nodes": 1, "vault_chunks": 1, "vault_chunks_fts": 1}
    assert _edges_from(engine, "Vieja") == {"Destino"}

    (vault / "10-Notas" / "Vieja.md").unlink()
    engine.index_vault(vault)

    assert _rows(engine, "10-Notas/Vieja.md") == {"vault_nodes": 0, "vault_chunks": 0, "vault_chunks_fts": 0}
    assert _edges_from(engine, "Vieja") == set()
    assert _rows(engine, "10-Notas/Fija.md") == {"vault_nodes": 1, "vault_chunks": 1, "vault_chunks_fts": 1}


def test_aristas_de_otra_nota_con_el_mismo_titulo_sobreviven(engine, vault):
    """Caso réplica: se borra la copia vieja pero queda otra nota con el mismo título."""
    (vault / "90-Vault-Principal" / "Vieja.md").write_text("# Vieja\nVersión actual: [[Destino]].\n", encoding="utf-8")
    engine.index_vault(vault)

    (vault / "10-Notas" / "Vieja.md").unlink()
    engine.index_vault(vault)

    assert _rows(engine, "10-Notas/Vieja.md")["vault_nodes"] == 0
    assert _rows(engine, "90-Vault-Principal/Vieja.md") == {"vault_nodes": 1, "vault_chunks": 1, "vault_chunks_fts": 1}
    assert _edges_from(engine, "Vieja") == {"Destino"}


def test_nota_en_carpeta_excluida_se_purga(engine, vault):
    """Si una nota indexada pasa a una carpeta excluida, deja de pertenecer al índice."""
    engine.index_vault(vault)
    (vault / "Logs").mkdir()
    (vault / "10-Notas" / "Vieja.md").rename(vault / "Logs" / "Vieja.md")
    engine.index_vault(vault)

    assert _rows(engine, "10-Notas/Vieja.md")["vault_nodes"] == 0
    assert _rows(engine, "Logs/Vieja.md")["vault_nodes"] == 0


def test_vault_vacio_no_borra_el_indice(engine, vault, tmp_path):
    """Salvaguarda: un Vault sin notas (montaje vacío) no debe vaciar el índice entero."""
    engine.index_vault(vault)
    vacio = tmp_path / "VaultVacio"
    vacio.mkdir()
    engine.index_vault(vacio)

    assert _rows(engine, "10-Notas/Fija.md")["vault_nodes"] == 1
