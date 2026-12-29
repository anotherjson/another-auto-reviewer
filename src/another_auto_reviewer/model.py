"""Immutable data model shared by triggers, engine, policy and sinks."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Severity = Literal["critical", "high", "medium", "low", "nit"]
Side = Literal["new", "old"]
FileStatus = Literal["added", "modified", "deleted", "renamed", "binary"]
Verdict = Literal["approve", "comment", "request_changes"]

SEVERITY_RANK: dict[str, int] = {"critical": 4, "high": 3, "medium": 2, "low": 1, "nit": 0}


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Finding(Frozen):
    """One review finding, as produced by the engine and consumed by sinks."""

    path: str = Field(description="Path of the file relative to the repository root")
    start_line: int = Field(ge=1, description="First line of the finding")
    end_line: int = Field(ge=1, description="Last line of the finding, >= start_line")
    side: Side = Field(
        default="new",
        description="'new' if lines refer to the new file, 'old' for deleted lines",
    )
    severity: Severity
    category: str = Field(description="Short category such as correctness, security, style")
    title: str = Field(description="One-line title of the problem")
    body: str = Field(description="Explanation of the problem and why it matters, in markdown")
    suggestion: str | None = Field(
        default=None,
        description="Replacement code for the given line range, if a concrete fix exists",
    )
    confidence: float = Field(ge=0.0, le=1.0, description="Confidence that this is a real issue")


class ReviewOutput(Frozen):
    """The structured output requested from the engine."""

    summary: str = Field(description="Two or three sentences summarising the change and risks")
    verdict: Verdict = Field(
        description=(
            "Advisory overall verdict: approve (nothing needs attention), comment (worth a "
            "look, nothing blocks), or request_changes (at least one finding to fix first)"
        )
    )
    findings: tuple[Finding, ...] = Field(default=())


class FileDiff(Frozen):
    path: str
    old_path: str | None = None
    status: FileStatus
    new_lines: frozenset[int] = frozenset()
    old_lines: frozenset[int] = frozenset()
    patch: str = ""


class ChangeSet(Frozen):
    repo_dir: Path
    base: str
    head: str
    files: tuple[FileDiff, ...]
    diff_text: str

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(f.path for f in self.files)


class EngineResult(Frozen):
    output: ReviewOutput | None
    cost_usd: float | None = None
    turns: int | None = None
    duration_ms: int | None = None
    session_id: str | None = None
    error: str | None = None


class Skipped(Frozen):
    finding: Finding
    reason: str


class Review(Frozen):
    """Findings after policy, ready to publish."""

    base: str
    head: str
    summary: str
    verdict: Verdict
    inline: tuple[Finding, ...]
    summary_only: tuple[Finding, ...]
    skipped: tuple[Skipped, ...] = ()
    cost_usd: float | None = None
    turns: int | None = None
    duration_ms: int | None = None
    session_id: str | None = None
    engine_error: str | None = None

    @property
    def all_findings(self) -> tuple[Finding, ...]:
        return self.inline + self.summary_only


class Existing(Frozen):
    """What the bot has already posted on this target: stable fingerprints, and the live
    (path, line) of each inline comment so reworded findings are not posted twice."""

    fingerprints: frozenset[str] = frozenset()
    locations: frozenset[tuple[str, int]] = frozenset()


NOTHING_POSTED = Existing()


class PublishResult(Frozen):
    ok: bool
    message: str
    url: str | None = None
