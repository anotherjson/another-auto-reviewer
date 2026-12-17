"""The one composition point: changeset -> engine -> policy -> review -> sink."""

from __future__ import annotations

from pathlib import Path

from .config import Config
from .engine.base import Engine
from .git import build_changeset
from .model import NOTHING_POSTED, ChangeSet, EngineResult, Existing, PublishResult, Review
from .policy import apply_policy, prune_changeset, should_skip
from .sinks.base import Sink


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


def review_and_publish(
    repo_dir: Path,
    base: str,
    head: str,
    config: Config,
    engine: Engine,
    sink: Sink,
    context: str = "",
) -> tuple[Review, PublishResult]:
    changeset = build_changeset(repo_dir, base, head)
    review = review_changeset(changeset, config, engine, sink.existing(), context)
    return review, sink.publish(review)
