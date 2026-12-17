import hashlib
import hmac
import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from another_auto_reviewer import queue as q
from another_auto_reviewer.forge import ReviewJob
from another_auto_reviewer.triggers.post_receive import ZERO, hook_script, jobs_from_push
from another_auto_reviewer.triggers.webhook import (
    create_app,
    event_type,
    job_allowed,
    job_from_pull_request,
    verify_signature,
)
from tests.conftest import FIXTURES

SECRET = "s3cret"
FORGE_URL = "https://codeberg.org"


def sig(body: bytes) -> str:
    return hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


@pytest.fixture
def payload() -> dict:
    return json.loads((FIXTURES / "gitea_pull_request_event.json").read_text())


def test_verify_signature_variants():
    body = b"{}"
    assert verify_signature(SECRET, body, {"X-Gitea-Signature": sig(body)})
    assert verify_signature(SECRET, body, {"X-Forgejo-Signature": sig(body)})
    assert verify_signature(SECRET, body, {"X-Hub-Signature-256": "sha256=" + sig(body)})
    assert not verify_signature(SECRET, body, {"X-Gitea-Signature": "00"})
    assert not verify_signature(SECRET, body, {})


def test_event_type_prefers_specific_header():
    assert (
        event_type(
            {"X-Forgejo-Event": "issue_comment", "X-Forgejo-Event-Type": "pull_request_comment"}
        )
        == "pull_request_comment"
    )
    assert event_type({"X-GitHub-Event": "pull_request"}) == "pull_request"


def test_job_from_pull_request(payload):
    job = job_from_pull_request(payload, "gitea")
    assert job is not None
    assert (job.owner, job.repo, job.number) == ("acme", "shop", 3)
    assert job.api_url == "https://codeberg.org/api/v1"
    assert job.clone_url.endswith("acme/shop.git")
    assert job.dedup_key == "gitea:acme/shop:#3"
    pr = job.to_pull_request()
    assert pr.head_sha == "b" * 40 and pr.forge == "gitea"


def test_job_ignores_closed_draft_and_fork(payload):
    assert job_from_pull_request({**payload, "action": "closed"}, "gitea") is None
    draft = json.loads(json.dumps(payload))
    draft["pull_request"]["draft"] = True
    assert job_from_pull_request(draft, "gitea") is None
    fork = json.loads(json.dumps(payload))
    fork["pull_request"]["head"]["repo"]["full_name"] = "other/shop"
    assert job_from_pull_request(fork, "gitea") is None


def test_job_allowed(payload):
    job = job_from_pull_request(payload, "gitea")
    assert job is not None
    assert job_allowed(job, FORGE_URL)
    assert job_allowed(job, "https://CODEBERG.org/")
    assert not job_allowed(job, "https://example.org")
    assert not job_allowed(job, "")
    assert not job_allowed(job, "codeberg.org")
    # A signed payload may still carry a downgraded or foreign clone URL.
    downgraded = job.model_copy(update={"clone_url": "http://codeberg.org/acme/shop.git"})
    assert not job_allowed(downgraded, FORGE_URL)
    foreign_api = job.model_copy(update={"api_url": "https://evil.example/api/v1"})
    assert not job_allowed(foreign_api, FORGE_URL)
    # Same host on another port is another server; an explicit default port is the same one.
    other_port = job.model_copy(update={"clone_url": "https://codeberg.org:8443/acme/shop.git"})
    assert not job_allowed(other_port, FORGE_URL)
    explicit = job.model_copy(update={"clone_url": "https://codeberg.org:443/acme/shop.git"})
    assert job_allowed(explicit, FORGE_URL)
    assert not job_allowed(job, "https://codeberg.org:8443")
    assert not job_allowed(job, "https://codeberg.org:notaport")
    # Local Forgejo recipe: plain http is fine only when the forge itself is http.
    local = job.model_copy(
        update={
            "clone_url": "http://127.0.0.1:3999/acme/shop.git",
            "api_url": "http://127.0.0.1:3999/api/v1",
        }
    )
    assert job_allowed(local, "http://127.0.0.1:3999")
    assert not job_allowed(local, "https://127.0.0.1:3999")
    assert not job_allowed(local, "http://127.0.0.1:3000")
    # GitHub's api_url is always api.github.com; only the clone host is compared.
    gh_payload = json.loads((FIXTURES / "github_pull_request_event.json").read_text())
    gh = job_from_pull_request(gh_payload, "github")
    assert gh is not None and gh.api_url == "https://api.github.com"
    assert job_allowed(gh, "https://github.com")
    assert not job_allowed(gh, "https://ghe.example.com")


def test_webhook_app_enqueues(tmp_path: Path, payload):
    app = create_app(SECRET, tmp_path / "q.sqlite", forge_url=FORGE_URL)
    client = TestClient(app)
    body = json.dumps(payload).encode()
    bad = client.post(
        "/webhook",
        content=body,
        headers={"X-Gitea-Signature": "nope", "X-Gitea-Event": "pull_request"},
    )
    assert bad.status_code == 401
    ok = client.post(
        "/webhook",
        content=body,
        headers={
            "X-Gitea-Signature": sig(body),
            "X-Gitea-Event": "pull_request",
            "X-Gitea-Event-Type": "pull_request_sync",
        },
    )
    assert ok.status_code == 202 and ok.json()["target"] == "gitea:acme/shop:#3"
    other = client.post(
        "/webhook", content=body, headers={"X-Gitea-Signature": sig(body), "X-Gitea-Event": "push"}
    )
    assert other.status_code == 202 and other.json() == {"ignored": "push"}
    # Correctly signed, but pointing the clone at a host the operator did not configure:
    # rejected before anything is queued, so the forge token never leaves for evil.example.
    evil = json.loads(json.dumps(payload))
    evil["repository"]["clone_url"] = "https://evil.example/acme/shop.git"
    evil_body = json.dumps(evil).encode()
    rejected = client.post(
        "/webhook",
        content=evil_body,
        headers={"X-Gitea-Signature": sig(evil_body), "X-Gitea-Event": "pull_request"},
    )
    assert rejected.status_code == 403
    assert rejected.json() == {"error": "repository host not allowed"}
    health = client.get("/healthz").json()
    assert health["ok"] and health["jobs"] == {"queued": 1}


def _job(n: int, key_num: int = 1) -> ReviewJob:
    return ReviewJob(
        id=f"j{n}",
        kind="pr",
        forge="gitea",
        clone_url="x",
        owner="o",
        repo="r",
        head_sha=f"{n:040x}",
        number=key_num,
        api_url="u",
    )


def test_queue_supersedes_and_claims_in_order(tmp_path: Path):
    conn = q.connect(tmp_path / "q.sqlite")
    q.enqueue(conn, _job(1, key_num=1))
    q.enqueue(conn, _job(2, key_num=2))
    q.enqueue(conn, _job(3, key_num=1))  # supersedes j1
    assert q.counts(conn) == {"queued": 2, "superseded": 1}
    first = q.claim_next(conn)
    assert first is not None and first.id == "j2"
    second = q.claim_next(conn)
    assert second is not None and second.id == "j3"
    assert q.claim_next(conn) is None
    q.finish(conn, "j2", True, "ok")
    q.finish(conn, "j3", False, "boom")
    assert q.counts(conn) == {"done": 1, "failed": 1, "superseded": 1}
    q.remember_session(conn, "k", "sess", "h")
    assert q.previous_session(conn, "k") == ("sess", "h")


def test_jobs_from_push(tmp_path: Path):
    lines = [
        f"{'1' * 40} {'2' * 40} refs/heads/main",
        f"{ZERO} {'3' * 40} refs/heads/feature",
        f"{'4' * 40} {ZERO} refs/heads/gone",
        f"{'5' * 40} {'6' * 40} refs/tags/v1",
    ]
    jobs = jobs_from_push(lines, tmp_path / "proj.git")
    assert [j.head_ref for j in jobs] == ["main", "feature"]
    assert jobs[0].base_sha == "1" * 40 and jobs[1].base_sha == ""
    assert jobs[0].repo == "proj" and jobs[0].forge == "git" and jobs[0].kind == "push"
    assert jobs[0].dedup_key == f"git:{tmp_path / 'proj.git'}:main"


def test_hook_script():
    script = hook_script(Path("/var/lib/aar"), "/usr/local/bin/aar")
    assert script.startswith("#!/bin/sh") and 'AAR_STATE_DIR="/var/lib/aar"' in script
    assert "/usr/local/bin/aar hook post-receive" in script
