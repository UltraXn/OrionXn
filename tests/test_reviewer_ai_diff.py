"""F0 de Judgment Day AI: parseo de `git diff` unificado (reviewer/ai/diff.py).

La fixture REAL_GIT_DIFF es salida literal de `git diff --cached -M` (git 2.x en Windows) sobre un repo con
renombres, binarios, CRLF, archivo nuevo/borrado, nombres con espacios y no-ASCII. Los `\\t` tras los nombres
con espacios y las comillas con escapes octales son exactamente lo que emite git.
"""

from reviewer.ai.diff import parse_diff

REAL_GIT_DIFF = (
    "diff --git a/bin.dat b/bin.dat\n"
    "index bdc955b..8835708 100644\n"
    "Binary files a/bin.dat and b/bin.dat differ\n"
    'diff --git "a/caf\\303\\251.py" "b/caf\\303\\251.py"\n'
    "index b68fde2..f2cdb2c 100644\n"
    '--- "a/caf\\303\\251.py"\n'
    '+++ "b/caf\\303\\251.py"\n'
    "@@ -1 +1,2 @@\n"
    " k\n"
    "+z\n"
    "\\ No newline at end of file\n"
    "diff --git a/crlf.py b/crlf.py\n"
    "index 0aa0f34..a092d71 100644\n"
    "--- a/crlf.py\n"
    "+++ b/crlf.py\n"
    "@@ -1,2 +1,2 @@\n"
    " x\r\n"
    "-y\r\n"
    "+Y\r\n"
    "diff --git a/del.py b/del.py\n"
    "deleted file mode 100644\n"
    "index 286c5f5..0000000\n"
    "--- a/del.py\n"
    "+++ /dev/null\n"
    "@@ -1 +0,0 @@\n"
    "-gone\n"
    "diff --git a/new file.py b/new file.py\n"
    "new file mode 100644\n"
    "index 0000000..2fe4df4\n"
    "--- /dev/null\n"
    "+++ b/new file.py\t\n"
    "@@ -0,0 +1,2 @@\n"
    "+n1\n"
    "+n2\n"
    "diff --git a/old name.py b/new name.py\n"
    "similarity index 66%\n"
    "rename from old name.py\n"
    "rename to new name.py\n"
    "index de98044..7be73ce 100644\n"
    "--- a/old name.py\t\n"
    "+++ b/new name.py\t\n"
    "@@ -1,3 +1,3 @@\n"
    " a\n"
    "-b\n"
    "+B\n"
    " c\n"
    "diff --git a/pure.py b/pure2.py\n"
    "similarity index 100%\n"
    "rename from pure.py\n"
    "rename to pure2.py\n"
)


def _by_path(files):
    return {f.path: f for f in files}


def test_parses_every_file_in_order():
    files = parse_diff(REAL_GIT_DIFF)
    assert [f.path for f in files] == [
        "bin.dat",
        "café.py",
        "crlf.py",
        "del.py",
        "new file.py",
        "new name.py",
        "pure2.py",
    ]


def test_binary_file_is_flagged_without_hunks():
    f = _by_path(parse_diff(REAL_GIT_DIFF))["bin.dat"]
    assert f.is_binary is True
    assert f.status == "modified"
    assert f.hunks == []


def test_quoted_non_ascii_name_is_unquoted_and_no_newline_marker_is_not_a_line():
    f = _by_path(parse_diff(REAL_GIT_DIFF))["café.py"]
    assert f.old_path == "café.py"
    (hunk,) = f.hunks
    assert (hunk.old_start, hunk.old_count, hunk.new_start, hunk.new_count) == (1, 1, 1, 2)
    assert [(ln.kind, ln.text, ln.old_no, ln.new_no) for ln in hunk.lines] == [
        (" ", "k", 1, 1),
        ("+", "z", None, 2),
    ]


def test_crlf_content_is_stripped_of_carriage_return():
    f = _by_path(parse_diff(REAL_GIT_DIFF))["crlf.py"]
    (hunk,) = f.hunks
    assert [ln.text for ln in hunk.lines] == ["x", "y", "Y"]
    assert [ln.new_no for ln in hunk.lines] == [1, None, 2]
    assert [ln.old_no for ln in hunk.lines] == [1, 2, None]


def test_whole_diff_with_crlf_line_endings_parses_the_same():
    """Salida capturada en modo texto en Windows: TODAS las líneas terminan en CRLF."""
    lf = parse_diff(REAL_GIT_DIFF)
    crlf = parse_diff(REAL_GIT_DIFF.replace("\r\n", "\n").replace("\n", "\r\n"))
    assert [(f.path, f.status, len(f.hunks)) for f in crlf] == [(f.path, f.status, len(f.hunks)) for f in lf]
    assert _by_path(crlf)["new name.py"].hunks[0].lines[2].text == "B"


def test_deleted_file():
    f = _by_path(parse_diff(REAL_GIT_DIFF))["del.py"]
    assert f.status == "deleted"
    assert (f.old_path, f.new_path) == ("del.py", None)
    (hunk,) = f.hunks
    assert (hunk.new_start, hunk.new_count) == (0, 0)
    assert [(ln.kind, ln.old_no, ln.new_no) for ln in hunk.lines] == [("-", 1, None)]


def test_new_file_with_space_and_trailing_tab_in_header():
    f = _by_path(parse_diff(REAL_GIT_DIFF))["new file.py"]
    assert f.status == "added"
    assert (f.old_path, f.new_path) == (None, "new file.py")
    assert [ln.new_no for ln in f.hunks[0].lines] == [1, 2]


def test_rename_with_changes_and_spaces():
    f = _by_path(parse_diff(REAL_GIT_DIFF))["new name.py"]
    assert f.status == "renamed"
    assert (f.old_path, f.new_path) == ("old name.py", "new name.py")
    assert [(ln.kind, ln.text, ln.old_no, ln.new_no) for ln in f.hunks[0].lines] == [
        (" ", "a", 1, 1),
        ("-", "b", 2, None),
        ("+", "B", None, 2),
        (" ", "c", 3, 3),
    ]


def test_pure_rename_without_hunks():
    f = _by_path(parse_diff(REAL_GIT_DIFF))["pure2.py"]
    assert f.status == "renamed"
    assert (f.old_path, f.new_path) == ("pure.py", "pure2.py")
    assert f.hunks == []
    assert f.is_binary is False


def test_multiple_hunks_and_section_header():
    diff = (
        "diff --git a/m.py b/m.py\n"
        "--- a/m.py\n"
        "+++ b/m.py\n"
        "@@ -10,2 +10,3 @@ def foo():\n"
        " x\n"
        "+y\n"
        " z\n"
        "@@ -40 +41 @@ class Bar:\n"
        "-old\n"
        "+new\n"
    )
    (f,) = parse_diff(diff)
    h1, h2 = f.hunks
    assert h1.section == "def foo():"
    assert [ln.new_no for ln in h1.lines] == [10, 11, 12]
    assert (h2.old_start, h2.old_count, h2.new_start, h2.new_count) == (40, 1, 41, 1)
    assert h1.added_lines() == {11}
    assert h2.added_lines() == {41}


def test_edge_removed_line_that_looks_like_a_file_header_stays_in_hunk():
    """Una línea borrada cuyo contenido es `-- a/x` se ve como `--- a/x`; no debe abrir otro archivo."""
    diff = "diff --git a/doc.md b/doc.md\n--- a/doc.md\n+++ b/doc.md\n@@ -1,3 +1,2 @@\n uno\n--- a/x\n+++ b/y\n-dos\n"
    (f,) = parse_diff(diff)
    assert f.path == "doc.md"
    assert [(ln.kind, ln.text) for ln in f.hunks[0].lines] == [
        (" ", "uno"),
        ("-", "-- a/x"),
        ("+", "++ b/y"),
        ("-", "dos"),
    ]


def test_edge_no_newline_marker_in_the_middle_of_a_hunk():
    """Cambia la última línea de un archivo sin salto final: el marcador aparece entre `-` y `+`."""
    diff = (
        "diff --git a/f.txt b/f.txt\n"
        "--- a/f.txt\n"
        "+++ b/f.txt\n"
        "@@ -1 +1 @@\n"
        "-old\n"
        "\\ No newline at end of file\n"
        "+new\n"
        "\\ No newline at end of file\n"
    )
    (f,) = parse_diff(diff)
    assert [(ln.kind, ln.text, ln.old_no, ln.new_no) for ln in f.hunks[0].lines] == [
        ("-", "old", 1, None),
        ("+", "new", None, 1),
    ]


def test_edge_content_with_unicode_line_separators_is_not_split():
    """`str.splitlines()` cortaría en \\x0c, \\x1c o \\u2028; un diff solo se corta en \\n."""
    diff = "diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n@@ -0,0 +1,2 @@\n+a\x0cb c\n+d\n"
    (f,) = parse_diff(diff)
    assert [ln.text for ln in f.hunks[0].lines] == ["a\x0cb c", "d"]
    assert [ln.new_no for ln in f.hunks[0].lines] == [1, 2]


def test_edge_plain_unified_diff_without_git_header():
    """El `suggestion` del §5 es un diff unificado sin `diff --git`."""
    diff = (
        "--- a/cogs/deals.py\n"
        "+++ b/cogs/deals.py\n"
        "@@ -369,2 +369,2 @@\n"
        "-    old1\n"
        "-    old2\n"
        "+    new1\n"
        "+    new2\n"
        "--- a/other.py\n"
        "+++ b/other.py\n"
        "@@ -1 +1 @@\n"
        "-p\n"
        "+q\n"
    )
    files = parse_diff(diff)
    assert [f.path for f in files] == ["cogs/deals.py", "other.py"]
    assert files[0].hunks[0].added_lines() == {369, 370}


def test_edge_empty_and_garbage_input():
    assert parse_diff("") == []
    assert parse_diff("commit abc\nAuthor: x\n\n    mensaje\n") == []
