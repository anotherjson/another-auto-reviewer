from __future__ import annotations

from typing import Literal, Protocol

from ..model import Existing, Frozen, PublishResult, Review


class Sink(Protocol):
    def existing(self) -> Existing:
        """What is already posted, so policy can skip duplicates."""
        ...

    def publish(self, review: Review) -> PublishResult: ...


ForgeKind = Literal["github", "gitea"]


class PullRequestRef(Frozen):
    forge: ForgeKind
    api_url: str
    owner: str
    repo: str
    number: int
    base_ref: str
    base_sha: str
    head_ref: str
    head_sha: str
    title: str = ""
    body: str = ""
    draft: bool = False
    from_fork: bool = False
    html_url: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repo}"

    @property
    def context(self) -> str:
        return f"Title: {self.title}\n\n{self.body}".strip()
