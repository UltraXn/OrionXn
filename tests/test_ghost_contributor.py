from initiative.ghost_contributor import GhostContributor


def test_ghost_contributor_generates_branch_name():
    gc = GhostContributor()
    branch = gc.generate_fix_branch_name("ruff_unused_import")
    assert branch.startswith("fix/auto-ruff-")


def test_ghost_contributor_rejects_empty_patch():
    gc = GhostContributor()
    res = gc.prepare_auto_fix_branch(repo_path=".", issue_slug="test_fix", patch_diff="")
    assert res is None


def test_ghost_contributor_validates_in_sandbox():
    gc = GhostContributor()
    valid = gc.validate_patch_code("def add(a, b): return a + b\nassert add(1, 2) == 3")
    assert valid is True
    invalid = gc.validate_patch_code("assert 1 == 2")
    assert invalid is False
