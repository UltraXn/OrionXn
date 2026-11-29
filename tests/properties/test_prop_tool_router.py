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
