"""The shared forge client: spec selection, payload building, pagination, client setup."""

from __future__ import annotations

from typing import get_args

import httpx
import pytest

from another_auto_reviewer.hosts import SPECS, forge_sink
from another_auto_reviewer.hosts.base import (
    ForgeKind,
    ForgeSink,
    HostSpec,
    PullRequestRef,
    client_for,
    paginate,
    review_payload,
)
from another_auto_reviewer.hosts.gitea import GITEA
from another_auto_reviewer.hosts.github import GITHUB
from another_auto_reviewer.tool.policy import apply_policy
from tests.conftest import finding, result_of


def pr_on(forge: ForgeKind) -> PullRequestRef:
    return PullRequestRef(
        forge=forge,
        api_url="https://forge.example/api/",
        owner="acme",
        repo="shop",
        number=9,
        base_ref="main",
        base_sha="a" * 40,
        head_ref="topic",
        head_sha="b" * 40,
    )


def test_every_forge_kind_has_a_spec_of_the_same_name():
    assert set(SPECS) == set(get_args(ForgeKind))
    assert all(spec.name == kind for kind, spec in SPECS.items())


@pytest.mark.parametrize("spec", [GITHUB, GITEA], ids=["github", "gitea"])
def test_specs_are_immutable_values(spec: HostSpec):
    assert hash(spec)
    with pytest.raises(TypeError):
        spec.headers[0] = ("Accept", "text/plain")  # type: ignore[index]


@pytest.mark.parametrize("kind", get_args(ForgeKind))
def test_forge_sink_binds_the_spec_for_the_forge(kind):
    with httpx.Client(base_url="https://forge.example/api") as client:
        sink = forge_sink(pr_on(kind), "t", client=client)
        assert isinstance(sink, ForgeSink)
        assert sink.spec is SPECS[kind] and sink.pr.forge == kind and sink.client is client


def test_client_for_sets_auth_scheme_and_fixed_headers():
    with client_for(GITHUB, "https://api.github.com/", "tok") as gh:
        assert gh.headers["Authorization"] == "Bearer tok"
        assert gh.headers["Accept"] == "application/vnd.github+json"
        assert gh.headers["X-GitHub-Api-Version"] == "2022-11-28"
        assert gh.headers["User-Agent"] == "another-auto-reviewer"
        assert str(gh.base_url).rstrip("/") == "https://api.github.com"
        assert gh.timeout == httpx.Timeout(30.0)
    with client_for(GITEA, "https://codeberg.org/api/v1", "tok") as gt:
        assert gt.headers["Authorization"] == "token tok"
        assert gt.headers["Accept"] == "application/json"
        assert gt.timeout == httpx.Timeout(30.0)


@pytest.mark.parametrize(
    ("spec", "line_keys"),
    [(GITHUB, {"line", "side"}), (GITEA, {"new_position"})],
    ids=["github", "gitea"],
)
def test_review_payload_uses_the_spec_inline_builder(spec, line_keys, mixed_changeset, config):
    review = apply_policy(mixed_changeset, result_of(finding(start_line=2, end_line=2)), config)
    payload = review_payload(spec, review)
    assert payload["commit_id"] == mixed_changeset.head
    assert payload["event"] == "COMMENT" and payload["body"] == ""
    assert len(payload["comments"]) == 1
    assert line_keys <= set(payload["comments"][0])
    assert payload["comments"][0] == spec.inline_payload(review.inline[0])


@pytest.mark.parametrize("spec", [GITHUB, GITEA], ids=["github", "gitea"])
def test_paginate_stops_on_a_short_page(spec: HostSpec):
    pages: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pages.append(dict(request.url.params))
        page = int(request.url.params["page"])
        size = spec.page_size if page == 1 else spec.page_size - 1
        return httpx.Response(200, json=[{"id": page * 1000 + i} for i in range(size)])

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="https://x.test") as client:
        items = list(paginate(client, spec, "/repos/a/b/issues/1/comments"))
    assert len(items) == 2 * spec.page_size - 1
    assert [p["page"] for p in pages] == ["1", "2"]
    assert all(p[spec.page_param] == str(spec.page_size) for p in pages)


def test_paginate_treats_null_body_as_empty():
    with httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=b"null")),
        base_url="https://x.test",
    ) as client:
        assert list(paginate(client, GITEA, "/repos/a/b/pulls/1/reviews")) == []
