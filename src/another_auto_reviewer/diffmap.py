"""Pure parsing of unified diffs into per-file commentable line sets."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from itertools import groupby

from .model import FileDiff, FileStatus, Finding

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DIFF_HEADER = re.compile(r'^diff --git (?:a/|")?(.*?)"? (?:b/|")?(.*?)"?$')


def _split_files(text: str) -> Iterator[list[str]]:
    lines = text.splitlines()
    is_header = (line.startswith("diff --git ") for line in lines)
    # groupby on a running count of headers yields one chunk per file.
    counts = _running_count(is_header)
    for key, group in groupby(zip(counts, lines, strict=True), key=lambda t: t[0]):
        chunk = [line for _, line in group]
        if key > 0:
            yield chunk


def _running_count(flags: Iterable[bool]) -> list[int]:
    out: list[int] = []
    n = 0
    for flag in flags:
        n += int(flag)
        out.append(n)
    return out


def _status(chunk: list[str], old: str, new: str) -> FileStatus:
    joined = "\n".join(chunk[:8])
    if any(line.startswith("Binary files") for line in chunk):
        return "binary"
    if "new file mode" in joined:
        return "added"
    if "deleted file mode" in joined:
        return "deleted"
    if "rename from" in joined or old != new:
        return "renamed"
    return "modified"


def _hunk_lines(chunk: list[str]) -> tuple[frozenset[int], frozenset[int]]:
    """Walk hunks; '+'/' ' lines are commentable on the new side, '-'/' ' on the old."""
    new_lines: set[int] = set()
    old_lines: set[int] = set()
    new_no = old_no = 0
    in_hunk = False
    for line in chunk:
        m = _HUNK.match(line)
        if m:
            old_no, new_no = int(m.group(1)), int(m.group(3))
            in_hunk = True
            continue
        if not in_hunk or line.startswith("\\"):
            continue
        if line.startswith("+"):
            new_lines.add(new_no)
            new_no += 1
        elif line.startswith("-"):
            old_lines.add(old_no)
            old_no += 1
        elif line.startswith(" ") or line == "":
            new_lines.add(new_no)
            old_lines.add(old_no)
            new_no += 1
            old_no += 1
    return frozenset(new_lines), frozenset(old_lines)


def _parse_file(chunk: list[str]) -> FileDiff:
    m = _DIFF_HEADER.match(chunk[0])
    old, new = (m.group(1), m.group(2)) if m else ("", "")
    status = _status(chunk, old, new)
    path = old if status == "deleted" else new
    new_lines, old_lines = _hunk_lines(chunk)
    return FileDiff(
        path=path,
        old_path=old if old != new else None,
        status=status,
        new_lines=new_lines,
        old_lines=old_lines,
        patch="\n".join(chunk) + "\n",
    )


def parse_unified_diff(text: str) -> tuple[FileDiff, ...]:
    return tuple(_parse_file(chunk) for chunk in _split_files(text))


def commentable_lines(file: FileDiff, side: str) -> frozenset[int]:
    return file.new_lines if side == "new" else file.old_lines


def is_commentable(files: tuple[FileDiff, ...], finding: Finding) -> bool:
    """True when every line of the finding is visible in the diff for that file."""
    by_path = {f.path: f for f in files}
    file = by_path.get(finding.path)
    if file is None or file.status == "binary":
        return False
    lines = commentable_lines(file, finding.side)
    return all(n in lines for n in range(finding.start_line, finding.end_line + 1))


def diff_position(file: FileDiff, line: int, side: str = "new") -> int | None:
    """Legacy 'position' (1-based index of the line within the file patch after
    the first hunk header). Needed by forges that do not accept file line numbers."""
    pos = 0
    new_no = old_no = 0
    started = False
    for raw in file.patch.splitlines():
        m = _HUNK.match(raw)
        if m:
            old_no, new_no = int(m.group(1)), int(m.group(3))
            started = True
            if pos:
                pos += 1
            continue
        if not started:
            continue
        pos += 1
        if raw.startswith("+"):
            if side == "new" and new_no == line:
                return pos
            new_no += 1
        elif raw.startswith("-"):
            if side == "old" and old_no == line:
                return pos
            old_no += 1
        elif not raw.startswith("\\"):
            if (side == "new" and new_no == line) or (side == "old" and old_no == line):
                return pos
            new_no += 1
            old_no += 1
    return None
