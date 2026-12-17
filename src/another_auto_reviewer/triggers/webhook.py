"""Webhook receiver for Gitea, Forgejo, Codeberg and GitHub pull request events.
Verifies the HMAC, turns the payload into a ReviewJob, enqueues it, returns fast."""

from __future__ import annotations

import hashlib
import hmac
import uuid
from collections.abc import Mapping
from typing import Any

from ..forge import ReviewJob

PR_ACTIONS = frozenset({"opened", "reopened", "synchronize", "synchronized", "ready_for_review"})


def verify_signature(secret: str, body: bytes, headers: Mapping[str, str]) -> bool:
    """Gitea/Forgejo send hex HMAC-SHA256 in X-Gitea-Signature / X-Forgejo-Signature;
    GitHub sends 'sha256=<hex>' in X-Hub-Signature-256."""
    lowered = {k.lower(): v for k, v in headers.items()}
    provided = (
        lowered.get("x-forgejo-signature")
        or lowered.get("x-gitea-signature")
        or lowered.get("x-hub-signature-256", "").removeprefix("sha256=")
    )
    if not provided:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided)


def event_type(headers: Mapping[str, str]) -> str:
    lowered = {k.lower(): v for k, v in headers.items()}
    return (
        lowered.get("x-forgejo-event-type")
        or lowered.get("x-gitea-event-type")
        or lowered.get("x-forgejo-event")
        or lowered.get("x-gitea-event")
        or lowered.get("x-github-event")
        or ""
    )


def _api_url(payload: Mapping[str, Any], forge: str) -> str:
    if forge == "github":
        return "https://api.github.com"
    html = payload["repository"].get("html_url", "")
    full = payload["repository"]["full_name"]
    base = html[: -len(full) - 1] if html.endswith("/" + full) else html.rsplit("/", 2)[0]
    return f"{base.rstrip('/')}/api/v1"


def job_from_pull_request(payload: Mapping[str, Any], forge: str) -> ReviewJob | None:
    """Pure: a ReviewJob for opened/updated PRs, None for everything else (closed,
    labelled, drafts, forks)."""
    action = payload.get("action", "")
    pr = payload.get("pull_request")
    if not pr or action not in PR_ACTIONS:
        return None
    if pr.get("draft"):
        return None
    repo = payload["repository"]
    head_repo = (pr.get("head") or {}).get("repo") or {}
    # A deleted fork arrives as head.repo == null; its commits are still fetchable
    # through refs/pull/N/head, so treat "unknown" as foreign.
    if head_repo.get("full_name") != repo["full_name"]:
        return None
    owner, name = repo["full_name"].split("/", 1)
    return ReviewJob(
        id=uuid.uuid4().hex,
        kind="pr",
        forge=forge,  # type: ignore[arg-type]
        clone_url=repo.get("clone_url") or repo.get("html_url", "") + ".git",
        owner=owner,
        repo=name,
        number=int(pr["number"]),
        api_url=_api_url(payload, forge),
        base_ref=pr["base"]["ref"],
        base_sha=pr["base"]["sha"],
        head_ref=pr["head"]["ref"],
        head_sha=pr["head"]["sha"],
        title=pr.get("title") or "",
        body=pr.get("body") or "",
        html_url=pr.get("html_url") or "",
    )


def forge_from_headers(headers: Mapping[str, str]) -> str:
    lowered = {k.lower() for k in headers}
    if "x-github-event" in lowered and "x-gitea-event" not in lowered:
        return "github"
    return "gitea"


def create_app(secret: str, queue_path, tokens: Mapping[str, str] | None = None):
    """Starlette app. Imported lazily so the core package has no server dependency."""
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    from .. import queue as q

    async def healthz(request: Request) -> JSONResponse:
        conn = q.connect(queue_path)
        try:
            return JSONResponse({"ok": True, "jobs": q.counts(conn)})
        finally:
            conn.close()

    async def webhook(request: Request) -> JSONResponse:
        body = await request.body()
        if not verify_signature(secret, body, request.headers):
            return JSONResponse({"error": "bad signature"}, status_code=401)
        kind = event_type(request.headers)
        if not kind.startswith("pull_request"):
            return JSONResponse({"ignored": kind}, status_code=202)
        payload = await request.json()
        job = job_from_pull_request(payload, forge_from_headers(request.headers))
        if job is None:
            return JSONResponse({"ignored": payload.get("action")}, status_code=202)
        conn = q.connect(queue_path)
        try:
            q.enqueue(conn, job)
        finally:
            conn.close()
        return JSONResponse({"queued": job.id, "target": job.dedup_key}, status_code=202)

    return Starlette(
        routes=[
            Route("/healthz", healthz, methods=["GET"]),
            Route("/webhook", webhook, methods=["POST"]),
        ]
    )
