"""Publish a Review to a Gitea, Forgejo or Codeberg pull request."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx

from ..model import Existing, Finding, PublishResult, Review
from ..tool.render import SUMMARY_MARKER, existing_from_comments, render_inline_body, render_summary
from .base import PullRequestRef


def inline_comment_payload(f: Finding) -> dict[str, Any]:
    """Pure: one CreatePullReviewComment. Positions are file line numbers; Forgejo
    reads extra_lines_count for multi-line comments and Gitea ignores it."""
    line_key = "new_position" if f.side == "new" else "old_position"
    extra = {"extra_lines_count": f.end_line - f.start_line} if f.end_line > f.start_line else {}
    return {"path": f.path, "body": render_inline_body(f), line_key: f.start_line, **extra}


def review_payload(review: Review) -> dict[str, Any]:
    return {
        "commit_id": review.head,
        "event": "COMMENT",
        "body": "",
        "comments": [inline_comment_payload(f) for f in review.inline],
    }


class GiteaSink:
    def __init__(self, pr: PullRequestRef, token: str, client: httpx.Client | None = None) -> None:
        self._pr = pr
        self._client = client or httpx.Client(
            base_url=pr.api_url.rstrip("/"),
            headers={
                "Authorization": f"token {token}",
                "Accept": "application/json",
                "User-Agent": "another-auto-reviewer",
            },
            timeout=30.0,
        )

    def _repo_path(self, suffix: str) -> str:
        return f"/repos/{self._pr.owner}/{self._pr.repo}/{suffix}"

    def _paginate(self, path: str) -> Iterator[dict[str, Any]]:
        page = 1
        while True:
            resp = self._client.get(path, params={"limit": 50, "page": page})
            resp.raise_for_status()
            items = resp.json() or []
            yield from items
            if len(items) < 50:
                return
            page += 1

    def existing(self) -> Existing:
        n = self._pr.number
        reviews = self._paginate(self._repo_path(f"pulls/{n}/reviews"))
        comments = [
            c
            for r in reviews
            if r.get("comments_count", 1)
            for c in self._paginate(self._repo_path(f"pulls/{n}/reviews/{r['id']}/comments"))
        ]
        return existing_from_comments(comments, line_key="position")

    def _previous_summary_id(self) -> int | None:
        comments = self._paginate(self._repo_path(f"issues/{self._pr.number}/comments"))
        return next((c["id"] for c in comments if SUMMARY_MARKER in (c.get("body") or "")), None)

    def _post_review(self, review: Review) -> int:
        if not review.inline:
            return 0
        resp = self._client.post(
            self._repo_path(f"pulls/{self._pr.number}/reviews"), json=review_payload(review)
        )
        resp.raise_for_status()
        return len(review.inline)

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
            posted = self._post_review(review)
            url = self._upsert_summary(render_summary(review))
        except httpx.HTTPStatusError as exc:
            return PublishResult(
                ok=False,
                message=f"Gitea API {exc.response.status_code} on {exc.request.url.path}: "
                f"{exc.response.text[:300]}",
            )
        except httpx.HTTPError as exc:
            return PublishResult(ok=False, message=f"Gitea API error: {exc}")
        return PublishResult(
            ok=True, message=f"posted {posted} inline comments and summary", url=url
        )
