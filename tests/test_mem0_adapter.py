from memory.mem0_adapter import Mem0MemoryAdapter


def test_mem0_adapter_saves_and_retrieves_facts():
    adapter = Mem0MemoryAdapter(db_path=":memory:")
    res = adapter.add_fact("user_123", "Prefiere jugar en idioma espanol")
    assert res is True
    facts = adapter.get_relevant_memories("user_123", "idioma")
    assert len(facts) > 0
    assert any("espanol" in f.lower() for f in facts)


def test_mem0_adapter_filters_by_user():
    adapter = Mem0MemoryAdapter(db_path=":memory:")
    adapter.add_fact("user_a", "Le gusta el cafe")
    adapter.add_fact("user_b", "Le gusta el te")
    facts_a = adapter.get_relevant_memories("user_a", "gusta")
    assert any("cafe" in f.lower() for f in facts_a)
    assert not any("te" in f.lower() for f in facts_a)


def test_memory_engine_wires_mem0_lifecycle(tmp_path):
    from memory_engine import GraphAwareMemoryEngine

    eng = GraphAwareMemoryEngine(db_path=tmp_path / "hermes_test.db")
    try:
        assert eng.mem0 is not None
        assert eng.save_fact("user_123", "stack_preferido", "GPUI y Rust") is True
        assert eng.save_fact("user_123", "viaje_pasado", "Temuco", valid_until="2020-01-01 00:00:00") is True

        mem0_hits = eng.mem0.get_relevant_memories("user_123", "GPUI")
        assert any("stack_preferido: GPUI y Rust" in h for h in mem0_hits)
        assert not any("Temuco" in h for h in eng.mem0.get_relevant_memories("user_123", "Temuco"))

        assert eng.mem0.add_fact("user_123", "Prefiere respuestas concisas en terminal") is True
        facts = eng.get_relevant_active_facts(user_id=123, query="terminal GPUI", limit=8)
        assert any("Prefiere respuestas concisas en terminal" in f["object"] for f in facts)
        assert not any("Temuco" in f["object"] for f in facts)

        assert eng.delete_user_memories("user_123") is True
        assert eng.get_facts_for_subject("user_123", only_current=False) == []
        assert eng.mem0.get_relevant_memories("user_123", "GPUI") == []
    finally:
        eng.close()
