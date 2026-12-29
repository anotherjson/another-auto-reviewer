"""Reviewdog output: the review as rdjsonl on stdout or in a file."""

from __future__ import annotations

from pathlib import Path

from ..model import Existing, PublishResult, Review
from ..tool.render import render_rdjsonl
from .local import write_output


class RdjsonlSink:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path

    def existing(self) -> Existing:
        return Existing()

    def publish(self, review: Review) -> PublishResult:
        return write_output(render_rdjsonl(review), self._path)
