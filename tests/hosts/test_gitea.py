import json

import httpx
import pytest

from another_auto_reviewer.hosts import forge_sink
from another_auto_reviewer.hosts.base import HostError, PullRequestRef
from another_auto_reviewer.hosts.gitea import (
    api_url_from_payload,
    inline_comment_payload,
    is_gitea_actions,
    pull_request_from_actions_env,
)
from another_auto_reviewer.tool.policy import apply_policy, fingerprint
from another_auto_reviewer.tool.render import SUMMARY_MARKER, render_inline_body
from tests.conftest import FIXTURES, finding, result_of


@pytest.fixture
def pr() -> PullRequestRef:
    return PullRequestRef(
        forge="gitea",
        api_url="https://codeberg.org/api/v1",
        owner="acme",
        repo="shop",
        number=3,
        base_ref="main",
        base_sha="a" * 40,
        head_ref="refactor",
        head_sha="b" * 40,
    )


def test_inline_payload_uses_file_lines():
    single = inline_comment_payload(finding(start_line=7, end_line=7))
    assert single["new_position"] == 7 and "old_position" not in single
    assert "extra_lines_count" not in single
    multi = inline_comment_payload(finding(start_line=3, end_line=6, side="old"))
    assert multi["old_position"] == 3 and multi["extra_lines_count"] == 3


def test_is_gitea_actions():
    assert is_gitea_actions({"GITEA_ACTIONS": "true"})
    assert is_gitea_actions({"FORGEJO_ACTIONS": "true"})
    assert not is_gitea_actions({"GITHUB_ACTIONS": "true"})


def test_api_url_from_payload():
    payload = json.loads((FIXTURES / "gitea_pull_request_event.json").read_text())
    assert api_url_from_payload(payload) == "https://codeberg.org/api/v1"
    nested = {"repository": {"full_name": "acme/shop", "html_url": "https://h/git/acme/shop"}}
    assert api_url_from_payload(nested) == "https://h/git/api/v1"


def test_pull_request_from_actions_env_reads_the_forge_api_from_the_runner(tmp_path):
    path = tmp_path / "event.json"
    path.write_text((FIXTURES / "gitea_pull_request_event.json").read_text())
    pr = pull_request_from_actions_env(
        {"GITHUB_EVENT_PATH": str(path), "GITHUB_API_URL": "https://codeberg.org/api/v1"}
    )
    assert (pr.forge, pr.api_url, pr.number) == ("gitea", "https://codeberg.org/api/v1", 3)
    # There is no sensible default API for the Gitea family (ruling i).
    with pytest.raises(HostError, match="GITHUB_API_URL"):
        pull_request_from_actions_env({"GITHUB_EVENT_PATH": str(path)})
    with pytest.raises(HostError, match="GITHUB_API_URL"):
        pull_request_from_actions_env({"GITHUB_EVENT_PATH": str(path), "GITHUB_API_URL": ""})


class FakeGitea:
    def __init__(self, review_comment_bodies=(), summary_id=None):
        self.bodies = list(review_comment_bodies)
        self.summary_id = summary_id
        self.calls = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        path = request.url.path
        self.calls.append((request.method, path, body))
        if request.method == "GET" and path.endswith("/pulls/3/reviews"):
            return httpx.Response(200, json=[{"id": 11, "comments_count": len(self.bodies)}])
        if request.method == "GET" and path.endswith("/reviews/11/comments"):
            return httpx.Response(
                200, json=[{"body": b, "path": "src/app.py", "position": 2} for b in self.bodies]
            )
        if request.method == "GET" and path.endswith("/issues/3/comments"):
            items = [{"id": self.summary_id, "body": SUMMARY_MARKER}] if self.summary_id else []
            return httpx.Response(200, json=items)
        if request.method == "POST" and path.endswith("/pulls/3/reviews"):
            return httpx.Response(200, json={"id": 12})
        if request.method == "POST" and path.endswith("/issues/3/comments"):
            return httpx.Response(201, json={"id": 5, "html_url": "https://codeberg.org/c/5"})
        if request.method == "PATCH" and "/issues/comments/" in path:
            return httpx.Response(200, json={"id": 5, "html_url": "https://codeberg.org/c/5u"})
        return httpx.Response(404, json={"message": f"unhandled {request.method} {path}"})

    def client(self) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(self.handler), base_url="https://codeberg.org/api/v1"
        )


def test_publish_posts_review_and_summary(pr, mixed_changeset, config):
    fake = FakeGitea()
    sink = forge_sink(pr, "t", fake.client())
    review = apply_policy(mixed_changeset, result_of(finding(start_line=2, end_line=2)), config)
    res = sink.publish(review)
    assert res.ok and res.url.endswith("/5")
    posted = next(b for m, p, b in fake.calls if m == "POST" and p.endswith("/reviews"))
    assert posted["event"] == "COMMENT" and posted["commit_id"] == mixed_changeset.head
    assert posted["comments"][0]["new_position"] == 2


def test_existing_fingerprints_and_summary_update(pr, mixed_changeset, config):
    old = finding(title="Seen before", start_line=2, end_line=2)
    fake = FakeGitea(review_comment_bodies=[render_inline_body(old)], summary_id=77)
    sink = forge_sink(pr, "t", fake.client())
    assert sink.existing().fingerprints == {fingerprint(old)}
    assert sink.existing().locations == {("src/app.py", 2)}
    review = apply_policy(mixed_changeset, result_of(old), config, sink.existing())
    res = sink.publish(review)
    assert res.ok and res.url.endswith("/5u")
    assert any(m == "PATCH" and p.endswith("/issues/comments/77") for m, p, _ in fake.calls)
    assert not any(m == "POST" and p.endswith("/reviews") for m, p, _ in fake.calls)
