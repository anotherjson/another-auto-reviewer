"""Build a PullRequestRef from the GitHub Actions environment, and prepare the
checkout so the diff is the PR's three-dot diff (merge base to head)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx

from ..forge import PullRequestRef
from ..git import run_git, token_env


class TriggerError(RuntimeError):
    pass


def pr_from_event(event: Mapping[str, Any], api_url: str) -> PullRequestRef:
    """Pure: parse a pull_request (or issue_comment on a PR) webhook payload."""
    pr = event.get("pull_request")
    if not pr:
        raise TriggerError("event payload has no pull_request; is the workflow on pull_request?")
    repo = event["repository"]
    owner, name = repo["full_name"].split("/", 1)
    head_repo = (pr.get("head") or {}).get("repo") or {}
    return PullRequestRef(
        forge="github",
        api_url=api_url,
        owner=owner,
        repo=name,
        number=int(pr["number"]),
        base_ref=pr["base"]["ref"],
        base_sha=pr["base"]["sha"],
        head_ref=pr["head"]["ref"],
        head_sha=pr["head"]["sha"],
        title=pr.get("title") or "",
        body=pr.get("body") or "",
        draft=bool(pr.get("draft")),
        from_fork=head_repo.get("full_name") != repo["full_name"],
        html_url=pr.get("html_url") or "",
    )


def pr_from_env(env: Mapping[str, str]) -> PullRequestRef:
    path = env.get("GITHUB_EVENT_PATH")
    if not path:
        raise TriggerError("GITHUB_EVENT_PATH is not set; not running inside GitHub Actions")
    api_url = env.get("GITHUB_API_URL", "https://api.github.com")
    return pr_from_event(json.loads(Path(path).read_text()), api_url)


def pr_from_api(api_url: str, owner: str, repo: str, number: int, token: str) -> PullRequestRef:
    """For manual runs: `aar review --sink github --pr owner/repo#123`."""
    resp = httpx.get(
        f"{api_url.rstrip('/')}/repos/{owner}/{repo}/pulls/{number}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        timeout=30.0,
    )
    resp.raise_for_status()
    return pr_from_event(
        {"pull_request": resp.json(), "repository": {"full_name": f"{owner}/{repo}"}}, api_url
    )


def parse_pr_spec(spec: str) -> tuple[str, str, int]:
    """'owner/repo#123' -> ('owner', 'repo', 123)."""
    try:
        full, num = spec.rsplit("#", 1)
        owner, repo = full.split("/", 1)
        return owner, repo, int(num)
    except ValueError as exc:
        raise TriggerError(f"bad --pr {spec!r}; expected owner/repo#number") from exc


def merge_base_via_api(pr: PullRequestRef, token: str) -> str:
    resp = httpx.get(
        f"{pr.api_url.rstrip('/')}/repos/{pr.owner}/{pr.repo}/compare/{pr.base_sha}...{pr.head_sha}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()["merge_base_commit"]["sha"]


def prepare_checkout(
    repo_dir: Path, pr: PullRequestRef, merge_base: str, token: str | None = None
) -> None:
    """Make both commits available in a shallow clone and check out the PR head so the
    working tree matches the 'new' side of the diff. The token is needed on private
    repositories when the checkout step did not persist credentials."""
    with token_env(token) as env:
        run_git(
            repo_dir, "fetch", "--no-tags", "--depth=1", "origin", merge_base, pr.head_sha, env=env
        )
    run_git(repo_dir, "checkout", "--detach", "--quiet", pr.head_sha)
