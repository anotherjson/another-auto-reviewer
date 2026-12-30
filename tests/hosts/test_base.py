"""The shared forge client: the one payload parser, the skip predicate, the host check,
spec selection, payload building, pagination, client setup."""

from __future__ import annotations

import json
from typing import Any, get_args

import httpx
import pytest

from another_auto_reviewer.hosts import SPECS, forge_sink
from another_auto_reviewer.hosts.base import (
    ForgeKind,
    ForgeSink,
    HostError,
    HostSpec,
    PullRequestRef,
    client_for,
    fetch_pull_request,
    in_ci_runner,
    paginate,
    parse_pr_spec,
    pull_request_from_payload,
    review_payload,
    skip_reason,
    token_from_env,
    url_on_host,
)
from another_auto_reviewer.hosts.gitea import GITEA
from another_auto_reviewer.hosts.github import GITHUB
from another_auto_reviewer.tool.engine.claude_code import _FORGE_SECRET_VARS
from another_auto_reviewer.tool.policy import apply_policy
from tests.conftest import FIXTURES, finding, result_of

GITHUB_API = "https://api.github.com"
GITEA_API = "https://codeberg.org/api/v1"


def load_event(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}_pull_request_event.json").read_text())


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
    with pytest.raises(TypeError):
        SPECS[spec.name] = spec  # type: ignore[index]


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


# -- the one payload parser ------------------------------------------------------


def test_parses_the_github_event_payload():
    pr = pull_request_from_payload(load_event("github"), "github", GITHUB_API)
    assert (pr.forge, pr.api_url) == ("github", GITHUB_API)
    assert (pr.owner, pr.repo, pr.number) == ("acme", "shop", 7)
    assert pr.base_sha.startswith("1111") and pr.head_sha.startswith("2222")
    assert (pr.base_ref, pr.head_ref) == ("main", "feat/discount")
    assert not pr.from_fork and not pr.draft
    assert pr.html_url == "https://github.com/acme/shop/pull/7"
    assert pr.context.startswith("Title: Add discount helper")


def test_parses_the_gitea_event_payload():
    pr = pull_request_from_payload(load_event("gitea"), "gitea", GITEA_API)
    assert (pr.forge, pr.api_url) == ("gitea", GITEA_API)
    assert (pr.owner, pr.repo, pr.number) == ("acme", "shop", 3)
    assert pr.base_sha == "a" * 40 and pr.head_sha == "b" * 40
    assert pr.head_ref == "refactor" and not pr.from_fork and not pr.draft
    assert pr.context == "Title: Refactor billing\n\nMoves discount logic."


@pytest.mark.parametrize("name", ["github", "gitea"])
def test_a_differing_head_repository_is_a_fork(name):
    event = load_event(name)
    event["pull_request"]["head"]["repo"]["full_name"] = "someone/shop"
    assert pull_request_from_payload(event, name, "x").from_fork


@pytest.mark.parametrize("name", ["github", "gitea"])
def test_a_deleted_head_repository_is_a_fork(name):
    event = load_event(name)
    event["pull_request"]["head"]["repo"] = None
    assert pull_request_from_payload(event, name, "x").from_fork


def test_fork_check_falls_back_to_the_repository_name_without_a_base_repo():
    event = load_event("gitea")
    del event["pull_request"]["base"]["repo"]
    assert not pull_request_from_payload(event, "gitea", "x").from_fork
    event["pull_request"]["head"]["repo"]["full_name"] = "someone/shop"
    assert pull_request_from_payload(event, "gitea", "x").from_fork


def test_fork_check_prefers_the_base_repository_name():
    # An API object wrapped by fetch_pull_request names the repository the caller asked
    # for; when the PR says its base lives elsewhere, that is what the head is compared to.
    event = load_event("gitea")
    event["pull_request"]["base"]["repo"]["full_name"] = "upstream/shop"
    event["pull_request"]["head"]["repo"]["full_name"] = "upstream/shop"
    assert not pull_request_from_payload(event, "gitea", "x").from_fork


def test_payload_without_a_pull_request_is_an_error():
    with pytest.raises(HostError):
        pull_request_from_payload({"repository": {"full_name": "a/b"}}, "github", "x")
    with pytest.raises(HostError):
        pull_request_from_payload({"action": "opened", "pull_request": None}, "gitea", "x")


def test_skip_reason():
    pr = pull_request_from_payload(load_event("github"), "github", GITHUB_API)
    assert skip_reason(pr) is None
    assert skip_reason(pr.model_copy(update={"from_fork": True})) == "fork"
    assert skip_reason(pr.model_copy(update={"draft": True})) == "draft"
    assert skip_reason(pr.model_copy(update={"from_fork": True, "draft": True})) == "fork"


def test_parse_pr_spec():
    assert parse_pr_spec("acme/shop#12") == ("acme", "shop", 12)
    with pytest.raises(HostError):
        parse_pr_spec("nonsense")
    with pytest.raises(HostError):
        parse_pr_spec("acme/shop#twelve")


# -- the host check -----------------------------------------------------------------


def test_url_on_host_compares_scheme_host_and_port():
    forge = "https://codeberg.org"
    clone = "https://codeberg.org/acme/shop.git"
    assert url_on_host(clone, forge)
    assert url_on_host(clone, "https://CODEBERG.org/")
    assert not url_on_host(clone, "https://example.org")
    assert not url_on_host(clone, "")
    assert not url_on_host(clone, "codeberg.org")
    # A signed payload may still carry a downgraded or foreign URL.
    assert not url_on_host("http://codeberg.org/acme/shop.git", forge)
    assert not url_on_host("https://evil.example/api/v1", forge)
    # Same host on another port is another server; an explicit default port is the same one.
    assert not url_on_host("https://codeberg.org:8443/acme/shop.git", forge)
    assert url_on_host("https://codeberg.org:443/acme/shop.git", forge)
    assert not url_on_host(clone, "https://codeberg.org:8443")
    assert not url_on_host(clone, "https://codeberg.org:notaport")


def test_url_on_host_tolerates_http_only_for_an_http_forge():
    local = "http://127.0.0.1:3999/acme/shop.git"
    assert url_on_host(local, "http://127.0.0.1:3999")
    assert not url_on_host(local, "https://127.0.0.1:3999")
    assert not url_on_host(local, "http://127.0.0.1:3000")


# -- credentials ---------------------------------------------------------------------


def test_token_from_env_follows_the_spec_order_and_skips_empty_values():
    assert token_from_env(GITHUB, {"GITHUB_TOKEN": "gh", "GH_TOKEN": "cli"}) == "gh"
    assert token_from_env(GITHUB, {"GITHUB_TOKEN": "", "GH_TOKEN": "cli"}) == "cli"
    assert token_from_env(GITHUB, {"GITEA_TOKEN": "x"}) == ""
    assert token_from_env(GITEA, {"GITEA_TOKEN": "g", "GITHUB_TOKEN": "gh"}) == "g"
    assert token_from_env(GITEA, {"FORGEJO_TOKEN": "f"}) == "f"
    assert token_from_env(GITEA, {}) == ""


def test_gitea_reads_the_runner_job_token_only_inside_ci():
    # Gitea and Forgejo Actions expose the job token as GITHUB_TOKEN. Outside a runner that
    # variable is somebody's GitHub token and must not be sent to a Gitea host (ruling g).
    env = {"GITHUB_TOKEN": "gh"}
    assert token_from_env(GITEA, env) == ""
    assert token_from_env(GITEA, env, ci=True) == "gh"
    assert token_from_env(GITEA, {"GITEA_TOKEN": "g", **env}, ci=True) == "g"
    assert GITHUB.ci_token_var is None
    assert token_from_env(GITHUB, {"GH_TOKEN": "cli"}, ci=True) == "cli"


def test_in_ci_runner():
    assert in_ci_runner({"GITHUB_ACTIONS": "true"})
    assert in_ci_runner({"GITEA_ACTIONS": "true"})
    assert in_ci_runner({"FORGEJO_ACTIONS": "true"})
    assert not in_ci_runner({"GITHUB_ACTIONS": "false"})
    assert not in_ci_runner({"CI": "true"})


@pytest.mark.parametrize("spec", list(SPECS.values()), ids=list(SPECS))
def test_every_token_variable_is_scrubbed_from_the_engine_environment(spec: HostSpec):
    # Ruling (e): the engine's scrub list is a fixed security list that may not import
    # hosts, so it must cover every variable a spec may read a token from.
    readable = {*spec.token_vars, *((spec.ci_token_var,) if spec.ci_token_var else ())}
    assert readable <= set(_FORGE_SECRET_VARS)


# -- fetching a pull request ---------------------------------------------------------


def pr_api_object(head_repo: dict[str, str] | None) -> dict[str, Any]:
    return {
        "number": 1,
        "title": "t",
        "body": "",
        "draft": False,
        "html_url": "",
        "base": {"ref": "main", "sha": "a" * 40, "repo": {"full_name": "acme/shop"}},
        "head": {"ref": "f", "sha": "b" * 40, "repo": head_repo},
    }


@pytest.mark.parametrize(
    ("spec", "api"), [(GITHUB, GITHUB_API), (GITEA, GITEA_API)], ids=["github", "gitea"]
)
def test_fetch_pull_request_builds_the_ref_from_the_api_object(spec: HostSpec, api: str):
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json=pr_api_object({"full_name": "acme/shop"}))

    with httpx.Client(transport=httpx.MockTransport(handler), base_url=api) as client:
        pr = fetch_pull_request(client, spec, "acme", "shop", 1)
    assert paths == [httpx.URL(api).path.rstrip("/") + "/repos/acme/shop/pulls/1"]
    assert (pr.forge, pr.api_url) == (spec.name, api)
    assert (pr.owner, pr.repo, pr.number) == ("acme", "shop", 1)
    assert pr.head_sha == "b" * 40 and not pr.from_fork


def test_fetch_pull_request_treats_a_null_head_repo_as_a_fork():
    transport = httpx.MockTransport(lambda _r: httpx.Response(200, json=pr_api_object(None)))
    with httpx.Client(transport=transport, base_url=GITEA_API) as client:
        assert fetch_pull_request(client, GITEA, "acme", "shop", 1).from_fork


def test_fetch_pull_request_raises_on_http_errors():
    transport = httpx.MockTransport(lambda _r: httpx.Response(404, json={"message": "no"}))
    with (
        httpx.Client(transport=transport, base_url=GITHUB_API) as client,
        pytest.raises(httpx.HTTPStatusError),
    ):
        fetch_pull_request(client, GITHUB, "acme", "shop", 1)
