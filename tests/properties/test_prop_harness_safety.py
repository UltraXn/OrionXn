from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from coding_harness.safety import (
    SecurityViolationError,
    is_protected_path,
    redact_secrets,
    require_level_zero,
    safe_workspace_path,
    validate_writable_path,
)
from hypothesis import given
from hypothesis import strategies as st

_SAFE_TOKEN_CHARS = st.text(
    alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-",
    min_size=24,
    max_size=40,
)
_ALNUM_CHARS = st.text(
    alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", min_size=24, max_size=36
)
_UPPER_ALNUM = st.text(alphabet="0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=16, max_size=16)


@given(level=st.one_of(st.none(), st.booleans(), st.integers(), st.floats(allow_nan=True), st.text()))
def test_require_level_zero_rejects_all_non_zero_and_booleans(level):
    if isinstance(level, int) and not isinstance(level, bool) and level == 0:
        require_level_zero(level)
    else:
        with pytest.raises(SecurityViolationError):
            require_level_zero(level)


@given(text=st.text())
def test_redact_secrets_is_idempotent_on_arbitrary_unicode(text: str):
    once = redact_secrets(text)
    twice = redact_secrets(once)
    assert isinstance(once, str)
    assert twice == once


@given(
    prefix=st.text(alphabet="abc xyz\n:=- ", min_size=0, max_size=12),
    suffix=st.text(alphabet="abc xyz\n,; ", min_size=0, max_size=12),
    ant_tail=_SAFE_TOKEN_CHARS,
    gh_tail=_ALNUM_CHARS,
    aws_tail=_UPPER_ALNUM,
    bearer_tail=st.text(
        alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-", min_size=16, max_size=28
    ),
)
def test_redact_secrets_erases_synthetic_credentials_without_leaking(
    prefix: str,
    suffix: str,
    ant_tail: str,
    gh_tail: str,
    aws_tail: str,
    bearer_tail: str,
):
    ant_tok = f"sk-ant-{ant_tail}"
    gh_tok = f"ghp_{gh_tail}"
    aws_tok = f"AKIA{aws_tail}"
    bearer_tok = f"Bearer {bearer_tail}"
    dsn = "postgresql://orion:Sup3rS3cretPass@db.internal:5432/prod"

    for secret, raw in (
        (ant_tok, f"{prefix} {ant_tok} {suffix}"),
        (gh_tok, f"{prefix} {gh_tok} {suffix}"),
        (aws_tok, f"{prefix} {aws_tok} {suffix}"),
        (bearer_tail, f"{prefix} {bearer_tok} {suffix}"),
        ("orion:Sup3rS3cretPass", f"{prefix} {dsn} {suffix}"),
    ):
        cleaned = redact_secrets(raw)
        assert secret not in cleaned
        assert "[REDACTED:" in cleaned
        assert redact_secrets(cleaned) == cleaned


@given(rel_candidate=st.text(max_size=80))
def test_safe_workspace_path_enforces_containment_and_never_allows_protected_paths(rel_candidate: str):
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir).resolve()
        try:
            resolved = safe_workspace_path(root, rel_candidate)
        except SecurityViolationError:
            return
        assert resolved.is_relative_to(root)
        assert not is_protected_path(resolved.relative_to(root))


@pytest.mark.parametrize(
    "forbidden",
    [
        ".env",
        ".env.production",
        ".git/config",
        "secrets/api.txt",
        "orion-bridge/client.ts",
        "keys/server.pem",
        "data/orion.db",
        "conftest.py",
        "conftest.py.",
        "sitecustomize.py",
        "docs/locked.md",
        "../outside.py",
        "src/foo.py:ads",
        "src/bad\x00.py",
    ],
)
def test_validate_writable_path_blocks_sensitive_and_traversal_targets(tmp_path: Path, forbidden: str):
    with pytest.raises(SecurityViolationError):
        validate_writable_path(tmp_path, forbidden, readonly_paths=["docs/locked.md"])
