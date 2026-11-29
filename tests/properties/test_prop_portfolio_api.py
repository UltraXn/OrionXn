from __future__ import annotations

import re

import pytest
from aiohttp.test_utils import make_mocked_request
from hypothesis import assume, given
from hypothesis import strategies as st

from api.portfolio_api import (
    MAX_DRAFT_LEN,
    MAX_MESSAGE_LEN,
    MAX_NAME_LEN,
    MAX_SUMMARY_LEN,
    VALID_CATEGORIES,
    PortfolioContact,
    heuristic_classify_and_draft,
    sanitize_discord_text,
    validate_contact_payload,
    verify_contact_token,
)

_MENTION_PATTERN = re.compile(r"<(@[!&]?|#)\d+>")
_FORBIDDEN_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_SAFE_SINGLE_LINE = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N", "Zs"), blacklist_characters="\r\n\t\x00"),
    min_size=1,
    max_size=40,
).filter(lambda s: bool(s.strip()) and len(s.strip()) <= MAX_NAME_LEN)

_LOCAL_EMAIL_PART = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789._-", min_size=1, max_size=16).filter(
    lambda s: not s.startswith(".") and not s.endswith(".")
)


@given(text=st.text(), max_len=st.integers(min_value=0, max_value=400))
def test_sanitize_discord_text_bounds_escaping_and_idempotence(text: str, max_len: int):
    sanitized = sanitize_discord_text(text, max_len=max_len)
    assert len(sanitized) <= max_len
    assert "@everyone" not in sanitized
    assert "@here" not in sanitized
    assert "```" not in sanitized
    assert _MENTION_PATTERN.search(sanitized) is None
    assert _FORBIDDEN_CONTROL_CHARS.search(sanitized) is None
    assert sanitize_discord_text(sanitized, max_len=max_len) == sanitized


def test_sanitize_discord_text_exact_small_max_len_boundaries():
    assert sanitize_discord_text("hola mundo", max_len=0) == ""
    assert sanitize_discord_text("", max_len=0) == ""
    assert sanitize_discord_text("hola", max_len=1) == "…"
    assert sanitize_discord_text("a", max_len=1) == "a"
    assert sanitize_discord_text("hola", max_len=2) == "h…"


@given(
    raw=st.one_of(
        st.none(),
        st.booleans(),
        st.integers(),
        st.floats(allow_nan=True),
        st.text(),
        st.lists(st.text()),
    )
)
def test_validate_contact_payload_rejects_non_dict_fail_closed(raw):
    with pytest.raises(ValueError, match="invalid_payload"):
        validate_contact_payload(raw)


@given(
    name=_SAFE_SINGLE_LINE,
    local_part=_LOCAL_EMAIL_PART,
    domain=_LOCAL_EMAIL_PART,
    message=st.text(
        alphabet=st.characters(whitelist_categories=("L", "N", "P", "Zs"), blacklist_characters="\x00"),
        min_size=1,
        max_size=400,
    ).filter(lambda s: bool(s.strip()) and len(s.strip()) <= MAX_MESSAGE_LEN),
    lang=st.sampled_from(["es", "en"]),
)
def test_validate_contact_payload_and_heuristic_draft_invariants(
    name: str,
    local_part: str,
    domain: str,
    message: str,
    lang: str,
):
    payload = {
        "name": name,
        "email": f"{local_part}@{domain}.dev",
        "message": message,
        "lang": lang,
    }
    contact = validate_contact_payload(payload)
    assert isinstance(contact, PortfolioContact)
    assert contact.contact_id.startswith("pc_")
    assert contact.lang == lang
    assert 1 <= len(contact.name) <= MAX_NAME_LEN
    assert 1 <= len(contact.message) <= MAX_MESSAGE_LEN

    draft_res = heuristic_classify_and_draft(contact)
    assert draft_res["category"] in VALID_CATEGORIES
    assert len(draft_res["summary"]) <= MAX_SUMMARY_LEN
    assert len(draft_res["draft_reply"]) <= MAX_DRAFT_LEN


@given(header_val=st.text(), expected=st.text())
def test_verify_contact_token_fail_closed(header_val: str, expected: str):
    exp = expected.strip()
    parts = header_val.split(None, 1)
    is_valid_shape = (
        bool(exp)
        and len(parts) == 2
        and parts[0] == "Bearer"
        and parts[1].strip() == exp
        and not any(ch.isspace() for ch in parts[1].strip())
    )
    assume(not is_valid_shape)
    req = make_mocked_request("POST", "/internal/portfolio/contact", headers={"Authorization": header_val})
    assert verify_contact_token(req, expected) is False

    sample_auth = "-".join(("unit", "test", "bearer", "val"))
    ok_req = make_mocked_request(
        "POST", "/internal/portfolio/contact", headers={"Authorization": f"Bearer {sample_auth}"}
    )
    assert verify_contact_token(ok_req, sample_auth) is True
