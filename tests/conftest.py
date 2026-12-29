from __future__ import annotations

import json
from pathlib import Path

import pytest

from another_auto_reviewer.config import Config
from another_auto_reviewer.model import ChangeSet, EngineResult, Finding, ReviewOutput, Verdict
from another_auto_reviewer.tool.changes import parse_unified_diff

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def mixed_patch() -> str:
    return (FIXTURES / "mixed.patch").read_text()


@pytest.fixture
def mixed_changeset(mixed_patch: str) -> ChangeSet:
    return ChangeSet(
        repo_dir=Path("/nonexistent"),
        base="a" * 40,
        head="b" * 40,
        files=parse_unified_diff(mixed_patch),
        diff_text=mixed_patch,
    )


@pytest.fixture
def config() -> Config:
    return Config()


@pytest.fixture
def claude_result_json() -> str:
    return (FIXTURES / "claude_result.json").read_text()


@pytest.fixture
def recorded_output(claude_result_json: str) -> ReviewOutput:
    return ReviewOutput.model_validate(json.loads(claude_result_json)["structured_output"])


def finding(**overrides) -> Finding:
    base = dict(
        path="src/app.py",
        start_line=2,
        end_line=2,
        severity="high",
        category="correctness",
        title="Unused import",
        body="sys is imported and used, fine.",
        confidence=0.9,
    )
    return Finding(**{**base, **overrides})


def result_of(
    *findings: Finding, summary: str = "ok", verdict: Verdict = "comment"
) -> EngineResult:
    return EngineResult(
        output=ReviewOutput(summary=summary, verdict=verdict, findings=tuple(findings)),
        cost_usd=0.01,
        turns=1,
    )
