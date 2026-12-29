"""Local output: the rendered review as markdown on stdout or in a file."""

from __future__ import annotations

import sys
from pathlib import Path

from ..model import Existing, PublishResult, Review
from ..tool.render import render_markdown


def write_output(text: str, path: Path | None) -> PublishResult:
    """Write rendered output to `path`, creating its folder, or to stdout when None."""
    if path is None:
        sys.stdout.write(text)
        return PublishResult(ok=True, message="written to stdout")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return PublishResult(ok=True, message=f"written to {path}", url=path.as_uri())


class MarkdownSink:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path

    def existing(self) -> Existing:
        return Existing()

    def publish(self, review: Review) -> PublishResult:
        return write_output(render_markdown(review), self._path)
