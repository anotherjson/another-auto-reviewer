from __future__ import annotations

from pathlib import Path

from ..model import Existing, PublishResult, Review
from ..tool.render import render_rdjsonl
from .local import _emit


class RdjsonlSink:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path

    def existing(self) -> Existing:
        return Existing()

    def publish(self, review: Review) -> PublishResult:
        return _emit(render_rdjsonl(review), self._path)
