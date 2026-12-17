"""Forge-neutral description of 'the thing under review'. Triggers produce it,
sinks consume it. Pure data."""

from __future__ import annotations

from typing import Literal

from .model import Frozen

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


class ReviewJob(Frozen):
    """Unit of work for the queue: review one head commit of one repository."""

    id: str
    kind: Literal["pr", "push"]
    forge: Literal["github", "gitea", "git"]
    clone_url: str
    owner: str
    repo: str
    head_sha: str
    base_sha: str = ""
    head_ref: str = ""
    base_ref: str = ""
    number: int | None = None
    api_url: str = ""
    title: str = ""
    body: str = ""
    html_url: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repo}"

    @property
    def dedup_key(self) -> str:
        """Jobs sharing this key supersede each other: newest push wins."""
        target = f"#{self.number}" if self.number is not None else self.head_ref
        # Local bare repos are identified by path: two `app.git` must not collide.
        source = self.clone_url if self.forge == "git" else self.full_name
        return f"{self.forge}:{source}:{target}"

    def to_pull_request(self) -> PullRequestRef:
        if self.number is None or self.forge == "git":
            raise ValueError("job is not a pull request")
        return PullRequestRef(
            forge=self.forge,
            api_url=self.api_url,
            owner=self.owner,
            repo=self.repo,
            number=self.number,
            base_ref=self.base_ref,
            base_sha=self.base_sha,
            head_ref=self.head_ref,
            head_sha=self.head_sha,
            title=self.title,
            body=self.body,
            html_url=self.html_url,
        )
