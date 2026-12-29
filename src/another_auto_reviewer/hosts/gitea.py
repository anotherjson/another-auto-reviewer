"""Gitea, Forgejo and Codeberg: the spec, its inline-comment payload, and how it lists
review comments."""

from __future__ import annotations

from functools import partial
from typing import Any

import httpx

from ..model import Finding
from ..tool.render import render_inline_body
from . import base
from .base import ForgeSink, HostSpec, PullRequestRef


def inline_comment_payload(f: Finding) -> dict[str, Any]:
    """Pure: one CreatePullReviewComment. Positions are file line numbers; Forgejo
    reads extra_lines_count for multi-line comments and Gitea ignores it."""
    line_key = "new_position" if f.side == "new" else "old_position"
    extra = {"extra_lines_count": f.end_line - f.start_line} if f.end_line > f.start_line else {}
    return {"path": f.path, "body": render_inline_body(f), line_key: f.start_line, **extra}


def review_comments(
    client: httpx.Client, spec: HostSpec, pr: PullRequestRef
) -> list[dict[str, Any]]:
    """Gitea nests inline comments under each review, so list reviews, then their comments."""
    n = pr.number
    reviews = base.paginate(client, spec, base.repo_path(pr, f"pulls/{n}/reviews"))
    return [
        c
        for r in reviews
        if r.get("comments_count", 1)
        for c in base.paginate(
            client, spec, base.repo_path(pr, f"pulls/{n}/reviews/{r['id']}/comments")
        )
    ]


GITEA = HostSpec(
    name="gitea",
    display_name="Gitea",
    auth_scheme="token",
    headers={"Accept": "application/json"},
    page_param="limit",
    page_size=50,
    existing_line_key="position",
    inline_payload=inline_comment_payload,
    review_comments=review_comments,
    place_singly_on_422=False,
    token_vars=("GITEA_TOKEN", "FORGEJO_TOKEN", "GITHUB_TOKEN"),
)

review_payload = partial(base.review_payload, GITEA)


def GiteaSink(pr: PullRequestRef, token: str, client: httpx.Client | None = None) -> ForgeSink:
    return ForgeSink(GITEA, pr, base.client_for(GITEA, pr.api_url, token, client))
