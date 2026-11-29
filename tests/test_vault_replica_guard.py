"""
Las herramientas de Orion que escriben en el Vault no deben tocar la réplica del vault
principal (Vault/90-Vault-Principal): es de solo lectura y la regenera cada push.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

import tools

REPLICA = "90-Vault-Principal"


@pytest.fixture
def vault(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "VAULT_DIR", tmp_path)
    monkeypatch.setattr(tools.memory_engine, "index_vault", lambda *a, **k: 0)
    note = tmp_path / REPLICA / "40 - Projects" / "CrystalCore.md"
    note.parent.mkdir(parents=True)
    note.write_text("# CrystalCore\nUsa Redis Streams.\n", encoding="utf-8")
    other = tmp_path / "10-Proyectos" / "Redis Streams.md"
    other.parent.mkdir(parents=True)
    other.write_text("# Redis Streams\n", encoding="utf-8")
    return tmp_path, note


def test_write_note_rechaza_la_replica(vault):
    root, note = vault
    before = note.read_text(encoding="utf-8")
    out = tools.tool_obsidian_write_note(f"{REPLICA}/40 - Projects", "CrystalCore", "pisado")
    assert "solo lectura" in out
    assert note.read_text(encoding="utf-8") == before


def test_write_note_rechaza_rutas_que_escapan_hacia_la_replica(vault):
    root, note = vault
    out = tools.tool_obsidian_write_note(f"10-Proyectos/../{REPLICA}", "Nueva", "x")
    assert "solo lectura" in out
    assert not (root / REPLICA / "Nueva.md").exists()


def test_write_note_sigue_funcionando_fuera_de_la_replica(vault):
    root, _ = vault
    out = tools.tool_obsidian_write_note("10-Proyectos", "Nota de Orion", "hola")
    assert out.startswith("✅")
    assert (root / "10-Proyectos" / "Nota de Orion.md").exists()


def test_autolink_no_edita_notas_de_la_replica(vault):
    root, note = vault
    before = note.read_text(encoding="utf-8")
    out = tools.tool_obsidian_autolink("CrystalCore")
    assert "solo lectura" in out
    assert note.read_text(encoding="utf-8") == before


def test_generate_moc_rechaza_la_replica(vault):
    root, _ = vault
    out = tools.tool_obsidian_generate_moc("Redis", folder=REPLICA)
    assert "solo lectura" in out
    assert not list((root / REPLICA).glob("MOC_*.md"))
