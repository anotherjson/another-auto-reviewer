"""Gitea and Forgejo Actions expose a GitHub-compatible environment, with the forge's
own webhook payload in GITHUB_EVENT_PATH and GITHUB_API_URL pointing at /api/v1."""

from __future__ import annotations

from collections.abc import Mapping

import httpx

from ..forge import PullRequestRef
from .github_actions import pr_from_env as _github_pr_from_env


def is_gitea_actions(env: Mapping[str, str]) -> bool:
    return env.get("GITEA_ACTIONS") == "true" or env.get("FORGEJO_ACTIONS") == "true"


def pr_from_env(env: Mapping[str, str]) -> PullRequestRef:
    return _github_pr_from_env(env).model_copy(update={"forge": "gitea"})


def pr_from_api(api_url: str, owner: str, repo: str, number: int, token: str) -> PullRequestRef:
    resp = httpx.get(
        f"{api_url.rstrip('/')}/repos/{owner}/{repo}/pulls/{number}",
        headers={"Authorization": f"token {token}"},
        timeout=30.0,
    )
    resp.raise_for_status()
    pr = resp.json()
    base_repo = (pr.get("base") or {}).get("repo") or {}
    head_repo = (pr.get("head") or {}).get("repo") or {}
    return PullRequestRef(
        forge="gitea",
        api_url=api_url,
        owner=owner,
        repo=repo,
        number=number,
        base_ref=pr["base"]["ref"],
        base_sha=pr["base"]["sha"],
        head_ref=pr["head"]["ref"],
        head_sha=pr["head"]["sha"],
        title=pr.get("title") or "",
        body=pr.get("body") or "",
        draft=bool(pr.get("draft")),
        from_fork=head_repo.get("full_name") != (base_repo.get("full_name") or f"{owner}/{repo}"),
        html_url=pr.get("html_url") or "",
    )
