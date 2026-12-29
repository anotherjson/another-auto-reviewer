"""GitHub: the spec, its inline-comment payload, and how it lists review comments."""

from __future__ import annotations

from functools import partial
from typing import Any

import httpx

from ..model import Finding
from ..tool.render import render_inline_body
from . import base
from .base import ForgeSink, HostSpec, PullRequestRef

_SIDE = {"new": "RIGHT", "old": "LEFT"}


def inline_comment_payload(f: Finding) -> dict[str, Any]:
    """Pure: one entry of the `comments` array for the create-review endpoint."""
    head = {
        "path": f.path,
        "body": render_inline_body(f),
        "line": f.end_line,
        "side": _SIDE[f.side],
    }
    multi = (
        {"start_line": f.start_line, "start_side": _SIDE[f.side]}
        if f.start_line != f.end_line
        else {}
    )
    return {**head, **multi}


def review_comments(
    client: httpx.Client, spec: HostSpec, pr: PullRequestRef
) -> list[dict[str, Any]]:
    """GitHub lists every inline comment of a pull request from one endpoint."""
    return list(base.paginate(client, spec, base.repo_path(pr, f"pulls/{pr.number}/comments")))


GITHUB = HostSpec(
    name="github",
    display_name="GitHub",
    auth_scheme="Bearer",
    headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
    page_param="per_page",
    page_size=100,
    existing_line_key="line",
    inline_payload=inline_comment_payload,
    review_comments=review_comments,
    place_singly_on_422=True,
    token_vars=("GITHUB_TOKEN", "GH_TOKEN"),
)

review_payload = partial(base.review_payload, GITHUB)


def GitHubSink(pr: PullRequestRef, token: str, client: httpx.Client | None = None) -> ForgeSink:
    return ForgeSink(GITHUB, pr, base.client_for(GITHUB, pr.api_url, token, client))
