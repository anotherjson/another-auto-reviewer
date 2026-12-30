"""Shared forge client: functions over a frozen `HostSpec` (decision 11).

`HostSpec` holds exactly what differs between GitHub and the Gitea family. Everything
else about talking to a forge (parsing a pull request payload, fetching a pull request,
pagination, listing what we already posted, the summary comment edited in place, the
review post and its error mapping) is written once here and takes the spec as a
parameter. `ForgeSink` binds a spec, a pull request and an HTTP client into the `Sink`
protocol the tool calls.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlparse

import httpx

from ..model import Existing, Finding, Frozen, PublishResult, Review
from ..tool.render import SUMMARY_MARKER, existing_from_comments, render_summary

USER_AGENT = "another-auto-reviewer"
HTTP_TIMEOUT_SECONDS = 30.0
ERROR_EXCERPT_CHARS = 300


class HostError(RuntimeError):
    """A host's input could not be understood: a payload without a pull request, a
    missing Actions variable, a malformed `--pr` spec."""


class Sink(Protocol):
    def existing(self) -> Existing:
        """What is already posted, so policy can skip duplicates."""
        ...

    def publish(self, review: Review) -> PublishResult: ...


ForgeKind = Literal["github", "gitea"]


class PullRequestRef(Frozen):
    forge: ForgeKind
    api_url: str
    owner: str
    repo: str
    number: int
    base_ref: str
    base_sha: str
    head_ref: str
    head_sha: str
    title: str = ""
    body: str = ""
    draft: bool = False
    from_fork: bool = False
    html_url: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repo}"

    @property
    def context(self) -> str:
        return pr_context(self)


@dataclass(frozen=True)
class HostSpec:
    """What varies per forge. Everything else in this module is shared.

    name: the `ForgeKind` this spec serves; `forge_sink` picks a spec by `pr.forge`.
    display_name: human name for error messages ("GitHub API 403 on ...").
    auth_scheme: the word before the token in the Authorization header. GitHub takes
        "Bearer"; Gitea and Forgejo take "token".
    headers: fixed extra request headers as (name, value) pairs, so the spec stays
        hashable. GitHub wants its vendor Accept type and an
        X-GitHub-Api-Version; Gitea only wants plain JSON.
    page_param: the page-size query parameter. GitHub names it "per_page", Gitea
        "limit". Both use "page" for the page number.
    page_size: items requested per page. GitHub allows 100; Gitea's default cap is 50
        and clips larger requests silently, which would break short-page detection.
    existing_line_key: the key holding the live line number on an existing inline
        comment: GitHub's review comments carry "line", Gitea's carry "position".
    inline_payload: pure `Finding -> dict`, one entry of the `comments` array sent to the
        create-review endpoint. GitHub addresses lines with line/side (plus start_line for
        a range); Gitea with new_position/old_position (plus extra_lines_count on Forgejo).
    review_comments: how to list the existing inline comments on a pull request. GitHub
        has one endpoint; Gitea nests comments under each review, so two listings.
    place_singly_on_422: GitHub rejects a whole review with 422 when any one comment is
        outside the diff, and allows posting comments one at a time instead. Gitea has no
        such fallback, so a 422 there is an ordinary failure.
    token_vars: environment variables an operator sets to carry this forge's token, in
        order of preference. The one table for the CLI and the worker.
    ci_token_var: the variable the forge's own Actions runner fills with the job token,
        when it is not already in `token_vars`: Gitea and Forgejo runners name theirs
        GITHUB_TOKEN. Read only inside a CI runner (`token_from_env(..., ci=True)`), so
        a long-running worker never sends a GitHub token to a Gitea host.
    """

    name: ForgeKind
    display_name: str
    auth_scheme: str
    headers: tuple[tuple[str, str], ...]
    page_param: str
    page_size: int
    existing_line_key: str
    inline_payload: Callable[[Finding], dict[str, Any]]
    review_comments: Callable[[httpx.Client, HostSpec, PullRequestRef], list[dict[str, Any]]]
    place_singly_on_422: bool
    token_vars: tuple[str, ...]
    ci_token_var: str | None = None


# -- pure -----------------------------------------------------------------------


def pull_request_from_payload(
    payload: Mapping[str, Any], forge: ForgeKind, api_url: str
) -> PullRequestRef:
    """Parse a `pull_request` webhook payload, or an API PR object wrapped as
    `{"pull_request": ..., "repository": {"full_name": ...}}`. One parser for both forges.

    A pull request is from a fork when its head repository is not the base repository:
    `head.repo.full_name` is compared with `base.repo.full_name` when the payload carries
    it, else with `repository.full_name`. A null `head.repo` (deleted fork) counts as a
    fork: its commits are still fetchable through refs/pull/N/head, so unknown is foreign."""
    pr = payload.get("pull_request")
    if not pr:
        raise HostError("event payload has no pull_request; is the workflow on pull_request?")
    full_name = payload["repository"]["full_name"]
    owner, repo = full_name.split("/", 1)
    base_name = ((pr.get("base") or {}).get("repo") or {}).get("full_name") or full_name
    head_repo = (pr.get("head") or {}).get("repo")
    return PullRequestRef(
        forge=forge,
        api_url=api_url,
        owner=owner,
        repo=repo,
        number=int(pr["number"]),
        base_ref=pr["base"]["ref"],
        base_sha=pr["base"]["sha"],
        head_ref=pr["head"]["ref"],
        head_sha=pr["head"]["sha"],
        title=pr.get("title") or "",
        body=pr.get("body") or "",
        draft=bool(pr.get("draft")),
        from_fork=head_repo is None or head_repo.get("full_name") != base_name,
        html_url=pr.get("html_url") or "",
    )


def skip_reason(pr: PullRequestRef) -> str | None:
    """Why this pull request must not be reviewed: "fork" (secrets must not run on foreign
    code), "draft", or None when it may be."""
    if pr.from_fork:
        return "fork"
    if pr.draft:
        return "draft"
    return None


def pr_context(pr: PullRequestRef) -> str:
    """The untrusted title and description handed to the engine as context."""
    return f"Title: {pr.title}\n\n{pr.body}".strip()


def parse_pr_spec(spec: str) -> tuple[str, str, int]:
    """'owner/repo#123' -> ('owner', 'repo', 123)."""
    try:
        full, num = spec.rsplit("#", 1)
        owner, repo = full.split("/", 1)
        return owner, repo, int(num)
    except ValueError as exc:
        raise HostError(f"bad --pr {spec!r}; expected owner/repo#number") from exc


def in_ci_runner(env: Mapping[str, str]) -> bool:
    """Pure: the process runs inside a GitHub, Gitea or Forgejo Actions job."""
    return any(env.get(v) == "true" for v in ("GITHUB_ACTIONS", "GITEA_ACTIONS", "FORGEJO_ACTIONS"))


def token_from_env(spec: HostSpec, env: Mapping[str, str], *, ci: bool = False) -> str:
    """The forge's token: the first non-empty of `spec.token_vars`, then, only inside a CI
    runner, the runner's own job token variable; "" when none is set."""
    names = (*spec.token_vars, *((spec.ci_token_var,) if ci and spec.ci_token_var else ()))
    return next((env[name] for name in names if env.get(name)), "")


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(url: str) -> tuple[str, str, int] | None:
    """Pure: (scheme, lowercased host, effective port) or None for anything that is not a
    well-formed http(s) URL. Default ports are filled in so `https://h` == `https://h:443`."""
    parts = urlparse(url)
    try:
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
        return None
    return parts.scheme, parts.hostname.lower(), port or _DEFAULT_PORTS[parts.scheme]


def url_on_host(url: str, forge_url: str) -> bool:
    """Pure: `url` points at the operator's forge, host and port, over an acceptable scheme.
    http is tolerated only when the forge itself is configured as http (local test
    instances). Ports count: a different port on the same host is a different server."""
    forge, target = _origin(forge_url), _origin(url)
    if forge is None or target is None:
        return False
    allowed_schemes = {"https"} | ({"http"} if forge[0] == "http" else set())
    return target[0] in allowed_schemes and target[1:] == forge[1:]


def repo_path(pr: PullRequestRef, suffix: str) -> str:
    return f"/repos/{pr.owner}/{pr.repo}/{suffix}"


def review_payload(spec: HostSpec, review: Review) -> dict[str, Any]:
    """The create-review request body: a COMMENT review carrying every inline finding."""
    return {
        "commit_id": review.head,
        "event": "COMMENT",
        "body": "",
        "comments": [spec.inline_payload(f) for f in review.inline],
    }


def _summary_with_note(review: Review, failed: list[str]) -> str:
    note = "\n\n<sub>Could not place inline: " + ", ".join(failed) + "</sub>\n" if failed else ""
    return render_summary(review).replace(SUMMARY_MARKER, note + SUMMARY_MARKER)


def _is_summary(comment: Mapping[str, Any]) -> bool:
    return SUMMARY_MARKER in (comment.get("body") or "")


# -- effectful ------------------------------------------------------------------


def client_for(
    spec: HostSpec, api_url: str, token: str, client: httpx.Client | None = None
) -> httpx.Client:
    """The HTTP client for one forge, unless a prepared one (a test transport) is given."""
    return client or httpx.Client(
        base_url=api_url.rstrip("/"),
        headers={
            "Authorization": f"{spec.auth_scheme} {token}",
            **dict(spec.headers),
            "User-Agent": USER_AGENT,
        },
        timeout=HTTP_TIMEOUT_SECONDS,
    )


def pull_request_from_actions_env(
    env: Mapping[str, str], forge: ForgeKind, default_api_url: str | None = None
) -> PullRequestRef:
    """The pull request of an Actions run: the event file GITHUB_EVENT_PATH names, against
    the API GITHUB_API_URL names. Every runner sets both; a forge may give a default API
    (GitHub: github.com) for runs that mimic the environment by hand."""
    path = env.get("GITHUB_EVENT_PATH")
    if not path:
        raise HostError("GITHUB_EVENT_PATH is not set; not running inside Actions")
    api_url = env.get("GITHUB_API_URL") or default_api_url
    if not api_url:
        raise HostError(
            "GITHUB_API_URL is not set; it names the forge API, e.g. https://codeberg.org/api/v1"
        )
    return pull_request_from_payload(json.loads(Path(path).read_text()), forge, api_url)


def fetch_pull_request(
    client: httpx.Client, spec: HostSpec, owner: str, repo: str, number: int
) -> PullRequestRef:
    """One pull request by number, for runs outside the forge's CI (`--pr owner/repo#N`).
    The ref's `api_url` is the client's base URL, which `client_for` built from it."""
    resp = client.get(f"/repos/{owner}/{repo}/pulls/{number}")
    resp.raise_for_status()
    wrapped = {"pull_request": resp.json(), "repository": {"full_name": f"{owner}/{repo}"}}
    return pull_request_from_payload(wrapped, spec.name, str(client.base_url).rstrip("/"))


def paginate(client: httpx.Client, spec: HostSpec, path: str) -> Iterator[dict[str, Any]]:
    """Every item of a list endpoint, page by page; a short page is the last one."""
    page = 1
    while True:
        resp = client.get(path, params={spec.page_param: spec.page_size, "page": page})
        resp.raise_for_status()
        items = resp.json() or []
        yield from items
        if len(items) < spec.page_size:
            return
        page += 1


def existing_comments(client: httpx.Client, spec: HostSpec, pr: PullRequestRef) -> Existing:
    return existing_from_comments(
        spec.review_comments(client, spec, pr), line_key=spec.existing_line_key
    )


def find_summary(client: httpx.Client, spec: HostSpec, pr: PullRequestRef) -> int | None:
    """The id of our summary comment on the pull request, if an earlier run left one."""
    comments = paginate(client, spec, repo_path(pr, f"issues/{pr.number}/comments"))
    return next((c["id"] for c in comments if _is_summary(c)), None)


def upsert_summary(client: httpx.Client, spec: HostSpec, pr: PullRequestRef, body: str) -> str:
    """Create the summary comment, or edit the one from an earlier run; returns its URL."""
    prev = find_summary(client, spec, pr)
    resp = (
        client.post(repo_path(pr, f"issues/{pr.number}/comments"), json={"body": body})
        if prev is None
        else client.patch(repo_path(pr, f"issues/comments/{prev}"), json={"body": body})
    )
    resp.raise_for_status()
    return resp.json().get("html_url", "")


def _place_singly(
    client: httpx.Client, spec: HostSpec, pr: PullRequestRef, review: Review
) -> tuple[int, list[str]]:
    """Post each inline comment on its own; a 422 means the forge will not place it."""

    def place(f: Finding) -> str | None:
        single = {**spec.inline_payload(f), "commit_id": review.head}
        r = client.post(repo_path(pr, f"pulls/{pr.number}/comments"), json=single)
        if r.status_code == 422:
            return f.title
        r.raise_for_status()
        return None

    outcomes = [place(f) for f in review.inline]
    failed = [title for title in outcomes if title is not None]
    return len(outcomes) - len(failed), failed


def post_review(
    client: httpx.Client, spec: HostSpec, pr: PullRequestRef, review: Review
) -> tuple[int, list[str]]:
    """Create the review with every inline comment. Returns (posted, titles not placed).

    When the spec allows it, a 422 on the whole review falls back to posting the comments
    one at a time; otherwise the failed list is always empty."""
    if not review.inline:
        return 0, []
    resp = client.post(
        repo_path(pr, f"pulls/{pr.number}/reviews"), json=review_payload(spec, review)
    )
    if resp.status_code == 422 and spec.place_singly_on_422:
        return _place_singly(client, spec, pr, review)
    resp.raise_for_status()
    return len(review.inline), []


def publish(
    client: httpx.Client, spec: HostSpec, pr: PullRequestRef, review: Review
) -> PublishResult:
    """Inline comments, then the summary; HTTP failures become a failed PublishResult."""
    try:
        posted, failed = post_review(client, spec, pr, review)
        url = upsert_summary(client, spec, pr, _summary_with_note(review, failed))
    except httpx.HTTPStatusError as exc:
        return PublishResult(
            ok=False,
            message=f"{spec.display_name} API {exc.response.status_code} on "
            f"{exc.request.url.path}: {exc.response.text[:ERROR_EXCERPT_CHARS]}",
        )
    except httpx.HTTPError as exc:
        return PublishResult(ok=False, message=f"{spec.display_name} API error: {exc}")
    return PublishResult(ok=True, message=f"posted {posted} inline comments and summary", url=url)


@dataclass(frozen=True)
class ForgeSink:
    """The `Sink` binding of a spec, a pull request and a client to the functions above.
    One class for every forge; the spec carries the differences."""

    spec: HostSpec
    pr: PullRequestRef
    client: httpx.Client

    def existing(self) -> Existing:
        return existing_comments(self.client, self.spec, self.pr)

    def publish(self, review: Review) -> PublishResult:
        return publish(self.client, self.spec, self.pr, review)
