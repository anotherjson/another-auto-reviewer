from __future__ import annotations

from typing import Protocol

from ..model import PublishResult, Review


class Sink(Protocol):
    def existing_fingerprints(self) -> frozenset[str]:
        """Fingerprints already posted, so policy can skip duplicates."""
        ...

    def publish(self, review: Review) -> PublishResult: ...
