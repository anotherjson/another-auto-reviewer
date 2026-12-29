"""Pure decisions about which findings to publish, and how."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from fnmatch import fnmatch

from ..config import Config
from ..model import (
    NOTHING_POSTED,
    SEVERITY_RANK,
    ChangeSet,
    EngineResult,
    Existing,
    FileDiff,
    Finding,
    Review,
    Skipped,
)
from .changes import is_commentable

_WS = re.compile(r"\W+")


def fingerprint(finding: Finding) -> str:
    """Stable id across pushes: same file, category and normalised title."""
    key = f"{finding.path}|{finding.category.lower()}|{_WS.sub(' ', finding.title.lower()).strip()}"
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def path_excluded(path: str, patterns: Iterable[str]) -> bool:
    return any(
        fnmatch(path, p) or (p.endswith("/**") and path.startswith(p[:-2])) for p in patterns
    )


def filter_files(files: tuple[FileDiff, ...], config: Config) -> tuple[FileDiff, ...]:
    return tuple(f for f in files if not path_excluded(f.path, config.exclude_paths))


def prune_changeset(changeset: ChangeSet, config: Config) -> ChangeSet:
    """Drop excluded files from both the file list and the diff text sent to the model."""
    kept = filter_files(changeset.files, config)
    return changeset.model_copy(update={"files": kept, "diff_text": "".join(f.patch for f in kept)})


def should_skip(text: str, config: Config) -> bool:
    lowered = text.lower()
    return any(marker.lower() in lowered for marker in config.skip_markers)


def _sort_key(f: Finding) -> tuple[int, float, str, int]:
    return (-SEVERITY_RANK[f.severity], -f.confidence, f.path, f.start_line)


def covers_existing(finding: Finding, existing: Existing) -> bool:
    return any(
        path == finding.path and finding.start_line <= line <= finding.end_line
        for path, line in existing.locations
    )


def _classify(
    finding: Finding,
    changeset: ChangeSet,
    config: Config,
    existing: Existing,
) -> str:
    """Return 'inline', 'summary', or a skip reason."""
    if SEVERITY_RANK[finding.severity] < SEVERITY_RANK[config.severity_threshold]:
        return f"below severity threshold {config.severity_threshold}"
    if finding.confidence < config.min_confidence:
        return f"below confidence {config.min_confidence}"
    if path_excluded(finding.path, config.exclude_paths):
        return "path excluded"
    if fingerprint(finding) in existing.fingerprints:
        return "already reported"
    if covers_existing(finding, existing):
        return "already reported at this location"
    if finding.end_line < finding.start_line:
        return "invalid line range"
    return "inline" if is_commentable(changeset.files, finding) else "summary"


def apply_policy(
    changeset: ChangeSet,
    result: EngineResult,
    config: Config,
    existing: Existing = NOTHING_POSTED,
) -> Review:
    output = result.output
    findings = sorted(output.findings, key=_sort_key) if output else ()
    labelled = tuple((f, _classify(f, changeset, config, existing)) for f in findings)
    inline = tuple(f for f, kind in labelled if kind == "inline")
    overflow = inline[config.max_inline_findings :]
    return Review(
        base=changeset.base,
        head=changeset.head,
        summary=output.summary if output else "",
        verdict=output.verdict if output else "comment",
        inline=inline[: config.max_inline_findings],
        summary_only=tuple(f for f, kind in labelled if kind == "summary") + overflow,
        skipped=tuple(
            Skipped(finding=f, reason=kind)
            for f, kind in labelled
            if kind not in {"inline", "summary"}
        ),
        cost_usd=result.cost_usd,
        turns=result.turns,
        duration_ms=result.duration_ms,
        session_id=result.session_id,
        engine_error=result.error,
    )
