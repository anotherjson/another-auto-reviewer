"""post-receive hook: read 'old new ref' lines from stdin and enqueue one job per
updated branch. Must return immediately; the worker does the slow part."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from pathlib import Path

from ..forge import ReviewJob

ZERO = "0" * 40


def parse_lines(lines: Iterable[str]) -> tuple[tuple[str, str, str], ...]:
    parts = (line.split() for line in lines if line.strip())
    return tuple((old, new, ref) for old, new, ref in parts)


def jobs_from_push(
    lines: Iterable[str], repo_dir: Path, owner: str = "local", name: str | None = None
) -> tuple[ReviewJob, ...]:
    """Pure given its inputs: skip tag updates and deletions; new branches get an empty
    base so the worker compares against the default branch."""
    repo_name = name or repo_dir.name.removesuffix(".git")
    return tuple(
        ReviewJob(
            id=uuid.uuid4().hex,
            kind="push",
            forge="git",
            clone_url=str(repo_dir),
            owner=owner,
            repo=repo_name,
            head_sha=new,
            base_sha="" if old == ZERO else old,
            head_ref=ref.removeprefix("refs/heads/"),
        )
        for old, new, ref in parse_lines(lines)
        if ref.startswith("refs/heads/") and new != ZERO
    )


HOOK_TEMPLATE = """#!/bin/sh
# Installed by another-auto-reviewer. Enqueues a review for each pushed branch.
export AAR_STATE_DIR="{state_dir}"
exec {aar} hook post-receive --repo "$(pwd)" "$@"
"""


def hook_script(state_dir: Path, aar_bin: str = "aar") -> str:
    return HOOK_TEMPLATE.format(state_dir=state_dir, aar=aar_bin)
