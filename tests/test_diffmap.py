from another_auto_reviewer.diffmap import diff_position, is_commentable, parse_unified_diff
from tests.conftest import finding


def test_parses_every_file_kind(mixed_patch):
    files = {f.path: f for f in parse_unified_diff(mixed_patch)}
    assert set(files) == {"src/app.py", "new.txt", "gone.txt", "new_name.py", "logo.png"}
    assert files["new.txt"].status == "added"
    assert files["gone.txt"].status == "deleted"
    assert files["new_name.py"].status == "renamed"
    assert files["new_name.py"].old_path == "old_name.py"
    assert files["logo.png"].status == "binary"
    assert files["src/app.py"].status == "modified"


def test_new_and_old_line_sets(mixed_patch):
    app = {f.path: f for f in parse_unified_diff(mixed_patch)}["src/app.py"]
    # hunk 1: lines 1-5 new side (1 ctx, 2 added, 3 blank ctx, 4 ctx, 5 added)
    assert {1, 2, 3, 4, 5} <= app.new_lines
    # hunk 2 new side: 21, 22 (changed), 23
    assert {21, 22, 23} <= app.new_lines
    assert 10 not in app.new_lines
    # deleted line "return 0" was old line 4; old hunk 2 line 21 was "b = 2"
    assert {1, 2, 3, 4} <= app.old_lines
    assert 21 in app.old_lines


def test_added_and_deleted_files(mixed_patch):
    files = {f.path: f for f in parse_unified_diff(mixed_patch)}
    assert files["new.txt"].new_lines == {1, 2}
    assert files["new.txt"].old_lines == frozenset()
    assert files["gone.txt"].old_lines == {1, 2}
    assert files["gone.txt"].new_lines == frozenset()


def test_is_commentable(mixed_changeset):
    files = mixed_changeset.files
    assert is_commentable(files, finding(path="src/app.py", start_line=2, end_line=5))
    assert not is_commentable(files, finding(path="src/app.py", start_line=5, end_line=12))
    assert is_commentable(files, finding(path="gone.txt", start_line=1, end_line=2, side="old"))
    assert not is_commentable(files, finding(path="gone.txt", start_line=1, end_line=1))
    assert not is_commentable(files, finding(path="logo.png", start_line=1, end_line=1))
    assert not is_commentable(files, finding(path="missing.py", start_line=1, end_line=1))


def test_diff_position(mixed_patch):
    app = {f.path: f for f in parse_unified_diff(mixed_patch)}["src/app.py"]
    # patch body after first @@: " import os"=1, "+import sys"=2, " "=3, " def main():"=4,
    # "-    return 0"=5, "+    return len(sys.argv)"=6, "@@"=7, " a = 1"=8, "-b=2"=9, "+b=3"=10
    assert diff_position(app, 2) == 2
    assert diff_position(app, 5) == 6
    assert diff_position(app, 22) == 10
    assert diff_position(app, 4, side="old") == 5
    assert diff_position(app, 99) is None
