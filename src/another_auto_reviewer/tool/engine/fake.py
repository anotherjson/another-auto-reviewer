"""Deterministic engine for tests and dry runs. Never calls a model."""

from __future__ import annotations

import json
from pathlib import Path

from ...config import Config
from ...model import ChangeSet, EngineResult, Finding, ReviewOutput


def _first_added_line(changeset: ChangeSet) -> tuple[str, int] | None:
    candidates = ((f.path, min(f.new_lines)) for f in changeset.files if f.new_lines)
    return next(iter(candidates), None)


class FakeEngine:
    """Returns the ReviewOutput stored in `fixture` if given, else one synthetic finding
    on the first commentable line so the whole pipeline can be exercised offline."""

    def __init__(self, fixture: Path | None = None) -> None:
        self._fixture = fixture

    def run(self, changeset: ChangeSet, config: Config, context: str = "") -> EngineResult:
        if self._fixture is not None:
            data = json.loads(self._fixture.read_text())
            return EngineResult(output=ReviewOutput.model_validate(data), cost_usd=0.0, turns=0)
        hit = _first_added_line(changeset)
        findings = (
            (
                Finding(
                    path=hit[0],
                    start_line=hit[1],
                    end_line=hit[1],
                    severity="low",
                    category="fake",
                    title="Synthetic finding from the fake engine",
                    body="This is a placeholder produced without calling a model.",
                    confidence=1.0,
                ),
            )
            if hit
            else ()
        )
        return EngineResult(
            output=ReviewOutput(
                summary="Fake engine run.",
                verdict="comment" if hit else "approve",
                findings=findings,
            ),
            cost_usd=0.0,
            turns=0,
            duration_ms=0,
        )
