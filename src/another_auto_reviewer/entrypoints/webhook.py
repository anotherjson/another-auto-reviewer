"""Webhook receiver for Gitea, Forgejo, Codeberg and GitHub pull request events.
Verifies the HMAC, turns the payload into a ReviewJob, enqueues it, returns fast."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from typing import Any

from ..hosts import gitea, github
from ..hosts.base import ForgeKind, pull_request_from_payload, skip_reason
from .queue import ReviewJob, job_allowed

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


def job_from_pull_request(payload: Mapping[str, Any], forge: ForgeKind) -> ReviewJob | None:
    """Pure: a ReviewJob for opened/updated PRs, None for everything else (closed,
    labelled, drafts, forks)."""
    if payload.get("action", "") not in PR_ACTIONS or not payload.get("pull_request"):
        return None
    api_url = github.API_URL if forge == "github" else gitea.api_url_from_payload(payload)
    pr = pull_request_from_payload(payload, forge, api_url)
    if skip_reason(pr) is not None:
        return None
    repo = payload["repository"]
    clone_url = repo.get("clone_url") or repo.get("html_url", "") + ".git"
    return ReviewJob.from_pull_request(pr, clone_url)


def forge_from_headers(headers: Mapping[str, str]) -> ForgeKind:
    lowered = {k.lower() for k in headers}
    if "x-github-event" in lowered and "x-gitea-event" not in lowered:
        return "github"
    return "gitea"


def create_app(secret: str, queue_path, forge_url: str, tokens: Mapping[str, str] | None = None):
    """Starlette app. Imported lazily so the core package has no server dependency."""
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    from . import queue as q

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
        if not job_allowed(job, forge_url):
            return JSONResponse({"error": "repository host not allowed"}, status_code=403)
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
