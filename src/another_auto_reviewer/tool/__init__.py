"""The tool: a changeset and context in, a Review out. Host-agnostic."""

from __future__ import annotations

from ..config import Config
from ..model import NOTHING_POSTED, ChangeSet, EngineResult, Existing, Review
from .engine.base import Engine
from .policy import apply_policy, prune_changeset, should_skip


def review_changeset(
    changeset: ChangeSet,
    config: Config,
    engine: Engine,
    existing: Existing = NOTHING_POSTED,
    context: str = "",
) -> Review:
    pruned = prune_changeset(changeset, config)
    if not pruned.files:
        result = EngineResult(output=None, error="no reviewable files after exclusions")
    elif should_skip(context, config):
        result = EngineResult(output=None, error="skip marker present")
    else:
        result = engine.run(pruned, config, context)
    return apply_policy(pruned, result, config, existing)
