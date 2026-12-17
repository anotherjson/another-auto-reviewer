from __future__ import annotations

from typing import Protocol

from ..model import Existing, PublishResult, Review


class Sink(Protocol):
    def existing(self) -> Existing:
        """What is already posted, so policy can skip duplicates."""
        ...

    def publish(self, review: Review) -> PublishResult: ...
