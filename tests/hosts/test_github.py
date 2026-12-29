import json

import httpx
import pytest

from another_auto_reviewer.hosts.base import HostError, PullRequestRef
from another_auto_reviewer.hosts.github import (
    API_URL,
    GitHubSink,
    inline_comment_payload,
    merge_base_via_api,
    pull_request_from_actions_env,
    review_payload,
)
from another_auto_reviewer.hosts.github_actions import (
    TriggerError,
    parse_pr_spec,
    pr_from_event,
)
from another_auto_reviewer.tool.policy import apply_policy, fingerprint
from another_auto_reviewer.tool.render import SUMMARY_MARKER, render_inline_body
from tests.conftest import FIXTURES, finding, result_of


@pytest.fixture
def event() -> dict:
    return json.loads((FIXTURES / "github_pull_request_event.json").read_text())


@pytest.fixture
def pr(event) -> PullRequestRef:
    return pr_from_event(event, "https://api.github.com")


def test_pr_from_event(pr):
    assert (pr.owner, pr.repo, pr.number) == ("acme", "shop", 7)
    assert pr.base_sha.startswith("1111") and pr.head_sha.startswith("2222")
    assert pr.head_ref == "feat/discount" and not pr.from_fork and not pr.draft
    assert pr.context.startswith("Title: Add discount helper")


def test_pr_from_event_detects_fork(event):
    event["pull_request"]["head"]["repo"]["full_name"] = "someone/shop"
    assert pr_from_event(event, "https://api.github.com").from_fork


def test_pr_from_event_requires_pull_request():
    with pytest.raises(TriggerError):
        pr_from_event({"repository": {"full_name": "a/b"}}, "x")


def test_parse_pr_spec():
    assert parse_pr_spec("acme/shop#12") == ("acme", "shop", 12)
    with pytest.raises(TriggerError):
        parse_pr_spec("nonsense")


def test_merge_base_via_api_uses_the_compare_endpoint(pr):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"merge_base_commit": {"sha": "c" * 40}})

    with httpx.Client(transport=httpx.MockTransport(handler), base_url=API_URL) as client:
        assert merge_base_via_api(client, pr) == "c" * 40
    assert seen == [f"/repos/acme/shop/compare/{pr.base_sha}...{pr.head_sha}"]


def test_pull_request_from_actions_env_reads_the_event_file(tmp_path, event):
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event))
    pr = pull_request_from_actions_env({"GITHUB_EVENT_PATH": str(path)})
    assert (pr.forge, pr.api_url, pr.number) == ("github", API_URL, 7)
    ghe = pull_request_from_actions_env(
        {"GITHUB_EVENT_PATH": str(path), "GITHUB_API_URL": "https://ghe.example/api/v3"}
    )
    assert ghe.api_url == "https://ghe.example/api/v3"


def test_pull_request_from_actions_env_requires_the_event_path():
    with pytest.raises(HostError):
        pull_request_from_actions_env({})


def test_inline_payload_single_and_multiline():
    single = inline_comment_payload(finding(start_line=4, end_line=4))
    assert single == {"path": "src/app.py", "body": single["body"], "line": 4, "side": "RIGHT"}
    multi = inline_comment_payload(finding(start_line=2, end_line=5, side="old"))
    assert (multi["start_line"], multi["line"], multi["side"], multi["start_side"]) == (
        2,
        5,
        "LEFT",
        "LEFT",
    )


class FakeGitHub:
    """Minimal in-memory GitHub API for the endpoints the sink uses."""

    def __init__(self, review_comments=(), issue_comments=(), reject_review=False):
        self.review_comments = list(review_comments)
        self.issue_comments = list(issue_comments)
        self.reject_review = reject_review
        self.calls: list[tuple[str, str, dict | None]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, request.url.path, body))
        path = request.url.path
        if request.method == "GET" and path.endswith("/pulls/7/comments"):
            return httpx.Response(200, json=self.review_comments)
        if request.method == "GET" and path.endswith("/issues/7/comments"):
            return httpx.Response(200, json=self.issue_comments)
        if request.method == "POST" and path.endswith("/pulls/7/reviews"):
            if self.reject_review:
                return httpx.Response(422, json={"message": "Validation Failed"})
            return httpx.Response(200, json={"id": 1})
        if request.method == "POST" and path.endswith("/pulls/7/comments"):
            if "Far away" in body["body"]:
                return httpx.Response(422, json={"message": "line not in diff"})
            return httpx.Response(201, json={"id": 2})
        if request.method == "POST" and path.endswith("/issues/7/comments"):
            return httpx.Response(201, json={"id": 3, "html_url": "https://github.com/x/c/3"})
        if request.method == "PATCH" and "/issues/comments/" in path:
            return httpx.Response(200, json={"id": 99, "html_url": "https://github.com/x/c/99"})
        return httpx.Response(404, json={"message": f"unhandled {request.method} {path}"})

    def client(self) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(self.handler), base_url="https://api.github.com"
        )


def test_publish_creates_review_and_summary(pr, mixed_changeset, config):
    gh = FakeGitHub()
    sink = GitHubSink(pr, "t", client=gh.client())
    review = apply_policy(mixed_changeset, result_of(finding(start_line=2, end_line=2)), config)
    res = sink.publish(review)
    assert res.ok and res.url.endswith("/3")
    methods = [(m, p.rsplit("/", 2)[-2:]) for m, p, _ in gh.calls]
    assert ("POST", ["7", "reviews"]) in methods
    assert ("POST", ["7", "comments"]) in methods  # issue comment
    posted_review = next(b for m, p, b in gh.calls if p.endswith("/reviews"))
    assert posted_review == review_payload(review)
    assert posted_review["commit_id"] == mixed_changeset.head


def test_publish_updates_previous_summary_and_dedups(pr, mixed_changeset, config):
    old = finding(title="Already there", start_line=2, end_line=2)
    gh = FakeGitHub(
        review_comments=[{"body": render_inline_body(old), "path": "src/app.py", "line": 2}],
        issue_comments=[{"id": 42, "body": f"old summary {SUMMARY_MARKER}"}],
    )
    sink = GitHubSink(pr, "t", client=gh.client())
    assert sink.existing().fingerprints == {fingerprint(old)}
    review = apply_policy(mixed_changeset, result_of(old), config, existing=sink.existing())
    assert review.inline == () and review.skipped[0].reason == "already reported"
    res = sink.publish(review)
    assert res.ok and res.url.endswith("/99")
    assert any(m == "PATCH" and p.endswith("/issues/comments/42") for m, p, _ in gh.calls)
    assert not any(p.endswith("/reviews") for _, p, _ in gh.calls)


def test_publish_falls_back_per_comment_on_422(pr, mixed_changeset, config):
    gh = FakeGitHub(reject_review=True)
    sink = GitHubSink(pr, "t", client=gh.client())
    good = finding(start_line=2, end_line=2)
    bad = finding(title="Far away", start_line=3, end_line=3)
    review = apply_policy(mixed_changeset, result_of(good, bad), config)
    res = sink.publish(review)
    assert res.ok and "posted 1 inline" in res.message
    summary_body = next(
        b for m, p, b in gh.calls if m == "POST" and p.endswith("/issues/7/comments")
    )
    assert "Could not place inline: Far away" in summary_body["body"]


def test_publish_reports_api_failure(pr, mixed_changeset, config):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"message": "Resource not accessible by integration"})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.github.com")
    sink = GitHubSink(pr, "t", client=client)
    review = apply_policy(mixed_changeset, result_of(finding(start_line=2, end_line=2)), config)
    res = sink.publish(review)
    assert not res.ok and "403" in res.message


def test_location_dedup_catches_reworded_finding(pr, mixed_changeset, config):
    old = finding(title="Division by zero when reviews == 0", start_line=2, end_line=2)
    reworded = finding(title="Division by zero when reviews is 0", start_line=2, end_line=3)
    gh = FakeGitHub(
        review_comments=[
            {"body": render_inline_body(old), "path": "src/app.py", "line": 2},
            {"body": "a human comment, not ours", "path": "src/app.py", "line": 4},
            {
                "body": render_inline_body(finding(title="Outdated")),
                "path": "src/app.py",
                "line": None,
            },
        ]
    )
    sink = GitHubSink(pr, "t", client=gh.client())
    existing = sink.existing()
    assert existing.locations == {("src/app.py", 2)}
    assert len(existing.fingerprints) == 2
    review = apply_policy(mixed_changeset, result_of(reworded), config, existing)
    assert review.inline == ()
    assert review.skipped[0].reason == "already reported at this location"
    # A finding on a different line still goes through.
    other = finding(title="Something new", start_line=4, end_line=4)
    assert apply_policy(mixed_changeset, result_of(other), config, existing).inline == (other,)
