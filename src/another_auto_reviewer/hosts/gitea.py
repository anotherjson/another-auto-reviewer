"""Gitea, Forgejo and Codeberg: the spec, its inline-comment payload, how it lists
review comments, and the pull request from an Actions run.

Gitea and Forgejo Actions expose a GitHub-compatible environment, with the forge's own
webhook payload in GITHUB_EVENT_PATH and GITHUB_API_URL pointing at /api/v1."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx

from ..model import Finding
from ..tool.render import render_inline_body
from . import base, github


def inline_comment_payload(f: Finding) -> dict[str, Any]:
    """Pure: one CreatePullReviewComment. Positions are file line numbers; Forgejo
    reads extra_lines_count for multi-line comments and Gitea ignores it."""
    line_key = "new_position" if f.side == "new" else "old_position"
    extra = {"extra_lines_count": f.end_line - f.start_line} if f.end_line > f.start_line else {}
    return {"path": f.path, "body": render_inline_body(f), line_key: f.start_line, **extra}


def review_comments(
    client: httpx.Client, spec: base.HostSpec, pr: base.PullRequestRef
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


GITEA = base.HostSpec(
    name="gitea",
    display_name="Gitea",
    auth_scheme="token",
    headers=(("Accept", "application/json"),),
    page_param="limit",
    page_size=50,
    existing_line_key="position",
    inline_payload=inline_comment_payload,
    review_comments=review_comments,
    place_singly_on_422=False,
    token_vars=("GITEA_TOKEN", "FORGEJO_TOKEN", "GITHUB_TOKEN"),
)


def is_gitea_actions(env: Mapping[str, str]) -> bool:
    return env.get("GITEA_ACTIONS") == "true" or env.get("FORGEJO_ACTIONS") == "true"


def pull_request_from_actions_env(env: Mapping[str, str]) -> base.PullRequestRef:
    """GitHub's Actions environment, read as this forge's."""
    return github.pull_request_from_actions_env(env).model_copy(update={"forge": "gitea"})


def api_url_from_payload(payload: Mapping[str, Any]) -> str:
    """Pure: the API base of the forge a webhook payload came from, derived from the
    repository's html_url (`https://host/owner/repo` -> `https://host/api/v1`)."""
    html = payload["repository"].get("html_url", "")
    full = payload["repository"]["full_name"]
    root = html[: -len(full) - 1] if html.endswith("/" + full) else html.rsplit("/", 2)[0]
    return f"{root.rstrip('/')}/api/v1"


def GiteaSink(
    pr: base.PullRequestRef, token: str, client: httpx.Client | None = None
) -> base.ForgeSink:
    return base.ForgeSink(GITEA, pr, base.client_for(GITEA, pr.api_url, token, client))
