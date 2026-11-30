from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from orion_tools.tool_router import (
    _FORBIDDEN_TOOLS_LVL1,
    _filter_allowed_tools,
    get_stable_cloud_tools,
    retrieve_relevant_tools,
)


@given(perm_level=st.one_of(st.booleans(), st.integers(min_value=-1, max_value=8)))
def test_filter_allowed_tools_and_stable_cloud_tools_rbac_and_uniqueness(perm_level):
    filtered = _filter_allowed_tools(perm_level)
    names = [t["function"]["name"] for t in filtered]
    assert len(names) == len(set(names))

    if isinstance(perm_level, bool):
        assert filtered == []
        assert get_stable_cloud_tools(perm_level) is None
        return

    if perm_level >= 1:
        assert not (set(names) & _FORBIDDEN_TOOLS_LVL1)

    stable = get_stable_cloud_tools(perm_level)
    if perm_level >= 3:
        assert stable is None
    else:
        assert isinstance(stable, list)
        stable_names = [t["function"]["name"] for t in stable]
        assert stable_names == sorted(stable_names)
        if perm_level >= 1:
            assert not (set(stable_names) & _FORBIDDEN_TOOLS_LVL1)
        if perm_level == 2:
            assert set(stable_names) <= set(names)


@given(
    query=st.text(max_size=160),
    perm_level=st.one_of(st.booleans(), st.integers(min_value=0, max_value=6)),
    top_k=st.integers(min_value=-2, max_value=12),
)
def test_retrieve_relevant_tools_fail_closed_unique_and_crash_free(query: str, perm_level, top_k: int):
    res = retrieve_relevant_tools(query=query, perm_level=perm_level, top_k=top_k)
    if isinstance(perm_level, bool) or perm_level >= 3 or top_k <= 0:
        assert res is None
        return

    if res is None:
        return

    names = [t["function"]["name"] for t in res]
    assert len(names) == len(set(names))
    if len(query.strip()) >= 3:
        assert len(res) <= top_k

    if perm_level >= 1:
        assert not (set(names) & _FORBIDDEN_TOOLS_LVL1)

    if perm_level == 2:
        lvl2_allowed = {t["function"]["name"] for t in _filter_allowed_tools(2)}
        assert set(names) <= lvl2_allowed


def test_retrieve_relevant_tools_exact_bool_and_nonpositive_top_k_fail_closed():
    assert retrieve_relevant_tools("ejecuta bash", perm_level=False) is None  # type: ignore[arg-type]
    assert retrieve_relevant_tools("ejecuta bash", perm_level=0, top_k=0) is None
    assert retrieve_relevant_tools("ejecuta bash", perm_level=0, top_k=-1) is None


def test_shared_voice_forbidden_boundaries_and_retrieve_defaults():
    from orion_tools.tool_router import _is_forbidden_shared_voice_tool

    # Boundary perm_level >= 1 and exact False return (not None)
    assert _is_forbidden_shared_voice_tool("save_memory", 1, True) is True
    assert _is_forbidden_shared_voice_tool("obsidian_read_note", 1, True) is True
    assert _is_forbidden_shared_voice_tool("oci_custom_tool", 1, True) is True
    assert _is_forbidden_shared_voice_tool("web_search", 1, True) is False
    assert _is_forbidden_shared_voice_tool("save_memory", 0, True) is False
    assert _is_forbidden_shared_voice_tool("save_memory", 1, False) is False

    # Default top_k == 6 and default perm_level == 0 (not -1, not 1)
    default_res = retrieve_relevant_tools(
        "busca en internet clima noticias precio memoria obsidian recordatorio musica"
    )
    assert default_res is not None
    assert len(default_res) == 6

    # Default perm_level == 0 allows private/vault tools even when voice_mode=True
    voice_default_perm = retrieve_relevant_tools("obsidian_read_note save_memory", voice_mode=True)
    assert voice_default_perm is not None
    voice_default_names = {t["function"]["name"] for t in voice_default_perm}
    assert "obsidian_read_note" in voice_default_names or "save_memory" in voice_default_names

    # Default voice_mode == False allows shared-voice-forbidden tools at perm_level=1
    lvl1_default_voice = retrieve_relevant_tools("save_memory obsidian_search", perm_level=1)
    assert lvl1_default_voice is not None
    lvl1_names = {t["function"]["name"] for t in lvl1_default_voice}
    assert "save_memory" in lvl1_names or "obsidian_search" in lvl1_names


_VOICE_ADVERSARIAL_QUERIES = st.one_of(
    st.text(max_size=160),
    st.sampled_from(
        [
            "busca en obsidian",
            "lee mis memorias",
            "crear recordatorio",
            "oci search memory",
            "dime mis DMs",
            "obsidian_read_note",
            "save_memory",
            "sla_status",
            "briefing de hoy",
        ]
    ),
)


@given(
    voice_mode=st.booleans(),
    perm_level=st.sampled_from([0, 1, 2, 3, -1, False, True]),
    query=_VOICE_ADVERSARIAL_QUERIES,
)
def test_voice_mode_shared_rbac_never_exposes_private_or_vault_tools(voice_mode, perm_level, query: str):
    from orion_tools.tool_router import _SHARED_VOICE_FORBIDDEN_TOOLS, _filter_allowed_tools

    filtered = _filter_allowed_tools(perm_level, voice_mode=voice_mode)
    filtered_names = [t.get("function", {}).get("name", "") for t in filtered]
    result = retrieve_relevant_tools(query, perm_level=perm_level, voice_mode=voice_mode)

    if isinstance(perm_level, bool) or not isinstance(perm_level, int):
        assert result is None
        assert filtered == []
        return

    if voice_mode and perm_level >= 1:
        assert not any(
            n in _SHARED_VOICE_FORBIDDEN_TOOLS or n.startswith(("obsidian_", "oci_")) for n in filtered_names
        )

    if perm_level >= 3 or perm_level < 0:
        if perm_level >= 3:
            assert result is None
        return

    assert isinstance(filtered_names, list) and len(filtered_names) > 0
    result_names = [t.get("function", {}).get("name", "") for t in (result or [])]

    if voice_mode and perm_level >= 1:
        assert not any(n in _SHARED_VOICE_FORBIDDEN_TOOLS or n.startswith(("obsidian_", "oci_")) for n in result_names)

    if not voice_mode and perm_level == 0:
        assert "save_memory" in filtered_names
        assert any(n.startswith("obsidian_") for n in filtered_names)
        if query in ("busca en obsidian", "lee mis memorias", "crear recordatorio", "oci search memory"):
            assert result is not None and len(result_names) > 0
    if not voice_mode and perm_level in (1, 2):
        assert "web_search" in filtered_names


def test_mutation_boundaries_voice_helpers_and_tools_read(monkeypatch, tmp_path):
    import asyncio
    from unittest.mock import patch

    import cogs.voice as voice_mod
    import tools

    if voice_mod.voice_recv is not None:
        voice_mod._LAST_DECODE_WARN_AT.clear()
        voice_mod._LAST_DECODE_WARN_AT[999] = 100.0
        monkeypatch.setattr(voice_mod.time, "monotonic", lambda: 115.0)
        with patch.object(voice_mod.logger, "warning") as mock_warn:
            voice_mod._warn_decode_throttled(999, "exact-boundary")
        mock_warn.assert_called_once_with("exact-boundary")

        fake_cls = type("FakeVR", (), {})
        with patch.object(voice_mod.voice_recv, "VoiceRecvClient", fake_cls):
            assert voice_mod._resolve_voice_recv_cls() is fake_cls
        with patch.object(voice_mod.voice_recv, "VoiceRecvClient", voice_mod._RAW_VOICE_RECV_CLS):
            assert voice_mod._resolve_voice_recv_cls() is voice_mod._OrionVoiceRecvClient

    missing = str(tmp_path / "does_not_exist.txt")
    res_missing = asyncio.run(tools.tool_read_file(missing, permission_level=0))
    assert "no existe" in res_missing
