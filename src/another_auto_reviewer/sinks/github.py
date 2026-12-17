"""Publish a Review to a GitHub pull request: inline review comments plus one
summary comment that is edited in place on later runs."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx

from ..forge import PullRequestRef
from ..model import Finding, PublishResult, Review
from ..render import SUMMARY_MARKER, extract_fingerprints, render_inline_body, render_summary

_SIDE = {"new": "RIGHT", "old": "LEFT"}


def inline_comment_payload(f: Finding) -> dict[str, Any]:
    """Pure: one entry of the `comments` array for the create-review endpoint."""
    base = {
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
    return {**base, **multi}


def review_payload(review: Review) -> dict[str, Any]:
    return {
        "commit_id": review.head,
        "event": "COMMENT",
        "body": "",
        "comments": [inline_comment_payload(f) for f in review.inline],
    }


class GitHubSink:
    def __init__(self, pr: PullRequestRef, token: str, client: httpx.Client | None = None) -> None:
        self._pr = pr
        self._client = client or httpx.Client(
            base_url=pr.api_url.rstrip("/"),
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "another-auto-reviewer",
            },
            timeout=30.0,
        )

    # -- reads --------------------------------------------------------------

    def _paginate(self, path: str) -> Iterator[dict[str, Any]]:
        page = 1
        while True:
            resp = self._client.get(path, params={"per_page": 100, "page": page})
            resp.raise_for_status()
            items = resp.json()
            yield from items
            if len(items) < 100:
                return
            page += 1

    def _repo_path(self, suffix: str) -> str:
        return f"/repos/{self._pr.owner}/{self._pr.repo}/{suffix}"

    def existing_fingerprints(self) -> frozenset[str]:
        bodies = [
            c.get("body", "")
            for c in self._paginate(self._repo_path(f"pulls/{self._pr.number}/comments"))
        ]
        return extract_fingerprints(bodies)

    def _previous_summary_id(self) -> int | None:
        comments = self._paginate(self._repo_path(f"issues/{self._pr.number}/comments"))
        return next((c["id"] for c in comments if SUMMARY_MARKER in (c.get("body") or "")), None)

    # -- writes -------------------------------------------------------------

    def _post_review(self, review: Review) -> tuple[int, list[str]]:
        """Create the review; on a 422 (a comment the API will not place) fall back to
        posting comments one at a time and report the ones that failed."""
        if not review.inline:
            return 0, []
        resp = self._client.post(
            self._repo_path(f"pulls/{self._pr.number}/reviews"), json=review_payload(review)
        )
        if resp.status_code != 422:
            resp.raise_for_status()
            return len(review.inline), []
        failed: list[str] = []
        posted = 0
        for f in review.inline:
            single = {**inline_comment_payload(f), "commit_id": review.head}
            r = self._client.post(self._repo_path(f"pulls/{self._pr.number}/comments"), json=single)
            if r.status_code == 422:
                failed.append(f.title)
            else:
                r.raise_for_status()
                posted += 1
        return posted, failed

    def _upsert_summary(self, body: str) -> str:
        prev = self._previous_summary_id()
        if prev is None:
            resp = self._client.post(
                self._repo_path(f"issues/{self._pr.number}/comments"), json={"body": body}
            )
        else:
            resp = self._client.patch(
                self._repo_path(f"issues/comments/{prev}"), json={"body": body}
            )
        resp.raise_for_status()
        return resp.json().get("html_url", "")

    def publish(self, review: Review) -> PublishResult:
        try:
            posted, failed = self._post_review(review)
            note = (
                "\n\n<sub>Could not place inline: " + ", ".join(failed) + "</sub>\n"
                if failed
                else ""
            )
            url = self._upsert_summary(
                render_summary(review).replace(SUMMARY_MARKER, note + SUMMARY_MARKER)
            )
        except httpx.HTTPStatusError as exc:
            return PublishResult(
                ok=False,
                message=f"GitHub API {exc.response.status_code} on {exc.request.url.path}: "
                f"{exc.response.text[:300]}",
            )
        except httpx.HTTPError as exc:
            return PublishResult(ok=False, message=f"GitHub API error: {exc}")
        return PublishResult(
            ok=True, message=f"posted {posted} inline comments and summary", url=url
        )
