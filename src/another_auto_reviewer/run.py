"""The one orchestration: commit range -> ChangeSet -> tool -> publish."""

from __future__ import annotations

from pathlib import Path

from .config import Config
from .git import build_changeset
from .hosts.base import Sink
from .model import PublishResult, Review
from .tool import review_changeset
from .tool.engine.base import Engine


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
