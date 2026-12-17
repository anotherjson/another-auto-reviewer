from __future__ import annotations

import sys
from pathlib import Path

from ..model import PublishResult, Review
from ..render import render_markdown, render_rdjsonl


def _emit(text: str, path: Path | None) -> PublishResult:
    if path is None:
        sys.stdout.write(text)
        return PublishResult(ok=True, message="written to stdout")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return PublishResult(ok=True, message=f"written to {path}", url=path.as_uri())


class MarkdownSink:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path

    def existing_fingerprints(self) -> frozenset[str]:
        return frozenset()

    def publish(self, review: Review) -> PublishResult:
        return _emit(render_markdown(review), self._path)


class RdjsonlSink:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path

    def existing_fingerprints(self) -> frozenset[str]:
        return frozenset()

    def publish(self, review: Review) -> PublishResult:
        return _emit(render_rdjsonl(review), self._path)
