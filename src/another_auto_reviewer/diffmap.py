"""Pure parsing of unified diffs into per-file commentable line sets."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Iterator
from itertools import groupby

from .model import FileDiff, FileStatus, Finding

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DEV_NULL = "/dev/null"


def unquote_path(raw: str) -> str:
    """Git C-quotes paths with special or non-ASCII characters: "docs/caf\303\251.md".
    The escapes are byte escapes, so evaluate as a bytes literal and decode UTF-8."""
    text = raw.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        try:
            return ast.literal_eval("b" + text).decode("utf-8", "replace")
        except (SyntaxError, ValueError):
            return text[1:-1]
    return text


def _strip_prefix(path: str) -> str:
    return path[2:] if path[:2] in {"a/", "b/"} else path


def _header_paths(header: str) -> tuple[str, str]:
    """Parse `diff --git a/X b/Y`. Unquoted paths may contain spaces, so prefer the split
    where both halves name the same path; otherwise take the first ` b/` boundary."""
    rest = header[len("diff --git ") :]
    if rest.startswith('"'):
        parts = re.findall(r'"(?:[^"\\]|\\.)*"|\S+', rest)
        if len(parts) >= 2:
            return _strip_prefix(unquote_path(parts[0])), _strip_prefix(unquote_path(parts[1]))
    splits = [m.start() for m in re.finditer(r" b/", rest)]
    same = next((i for i in splits if rest[:i] == "a/" + rest[i + 3 :]), None)
    cut = same if same is not None else (splits[0] if splits else len(rest))
    return _strip_prefix(rest[:cut]), _strip_prefix(rest[cut + 1 :])


def _marker_path(chunk: list[str], marker: str) -> str | None:
    """Path from a `--- a/X` or `+++ b/Y` line, if present (binary diffs have none)."""
    line = next((ln for ln in chunk[:12] if ln.startswith(marker)), None)
    if line is None:
        return None
    raw = line[len(marker) :].split("\t", 1)[0]
    path = unquote_path(raw)
    return None if path == _DEV_NULL else _strip_prefix(path)


def _rename_paths(chunk: list[str]) -> tuple[str | None, str | None]:
    old = next(
        (ln[len("rename from ") :] for ln in chunk[:12] if ln.startswith("rename from ")), None
    )
    new = next((ln[len("rename to ") :] for ln in chunk[:12] if ln.startswith("rename to ")), None)
    return (unquote_path(old) if old else None, unquote_path(new) if new else None)


def file_paths(chunk: list[str]) -> tuple[str, str]:
    """Pure: (old_path, new_path) using the most reliable source available: rename
    lines, then ---/+++ markers, then the diff --git header."""
    h_old, h_new = _header_paths(chunk[0])
    r_old, r_new = _rename_paths(chunk)
    m_old, m_new = _marker_path(chunk, "--- "), _marker_path(chunk, "+++ ")
    return (r_old or m_old or h_old), (r_new or m_new or h_new)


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
    old, new = file_paths(chunk)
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
