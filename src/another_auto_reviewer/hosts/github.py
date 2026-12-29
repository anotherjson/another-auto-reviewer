"""GitHub: the spec, its inline-comment payload, how it lists review comments, the
merge base from the compare API, and the pull request from an Actions run."""

from __future__ import annotations

import json
from collections.abc import Mapping
from functools import partial
from pathlib import Path
from typing import Any

import httpx

from ..model import Finding
from ..tool.render import render_inline_body
from . import base

API_URL = "https://api.github.com"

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
    client: httpx.Client, spec: base.HostSpec, pr: base.PullRequestRef
) -> list[dict[str, Any]]:
    """GitHub lists every inline comment of a pull request from one endpoint."""
    return list(base.paginate(client, spec, base.repo_path(pr, f"pulls/{pr.number}/comments")))


GITHUB = base.HostSpec(
    name="github",
    display_name="GitHub",
    auth_scheme="Bearer",
    headers=(("Accept", "application/vnd.github+json"), ("X-GitHub-Api-Version", "2022-11-28")),
    page_param="per_page",
    page_size=100,
    existing_line_key="line",
    inline_payload=inline_comment_payload,
    review_comments=review_comments,
    place_singly_on_422=True,
    token_vars=("GITHUB_TOKEN", "GH_TOKEN"),
)


def merge_base_via_api(client: httpx.Client, pr: base.PullRequestRef) -> str:
    """The merge base of base and head from the compare endpoint, so a shallow Actions
    checkout never has to be deepened."""
    resp = client.get(base.repo_path(pr, f"compare/{pr.base_sha}...{pr.head_sha}"))
    resp.raise_for_status()
    return resp.json()["merge_base_commit"]["sha"]


def pull_request_from_actions_env(env: Mapping[str, str]) -> base.PullRequestRef:
    """The pull request of a GitHub Actions run: the event file GITHUB_EVENT_PATH names,
    against the API GITHUB_API_URL names (github.com when unset)."""
    path = env.get("GITHUB_EVENT_PATH")
    if not path:
        raise base.HostError("GITHUB_EVENT_PATH is not set; not running inside GitHub Actions")
    api_url = env.get("GITHUB_API_URL", API_URL)
    return base.pull_request_from_payload(json.loads(Path(path).read_text()), "github", api_url)


def GitHubSink(
    pr: base.PullRequestRef, token: str, client: httpx.Client | None = None
) -> base.ForgeSink:
    return base.ForgeSink(GITHUB, pr, base.client_for(GITHUB, pr.api_url, token, client))


review_payload = partial(base.review_payload, GITHUB)
