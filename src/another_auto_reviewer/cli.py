"""`aar` command line. Advisory by design: review problems never fail the process."""

from __future__ import annotations

import argparse
import os
import stat
import sys
import threading
from collections.abc import Mapping, Sequence
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _dist_version
from pathlib import Path

import httpx
from pydantic import ValidationError

from . import queue as q
from .config import Config, load_config
from .engine import ClaudeCodeEngine, FakeEngine
from .engine.base import Engine
from .forge import PullRequestRef
from .git import GitError, build_changeset, default_branch, ensure_merge_base
from .pipeline import review_and_publish, review_changeset
from .sinks import MarkdownSink, RdjsonlSink
from .sinks.base import Sink
from .sinks.gitea import GiteaSink
from .sinks.github import GitHubSink
from .triggers import gitea_actions as gta
from .triggers import github_actions as gha
from .triggers import post_receive
from .worker import settings_from_env, work_forever, work_once

EXIT_OK = 0
EXIT_USAGE = 2
FORGE_SINKS = ("github", "gitea", "auto")


def _log(msg: str) -> None:
    print(f"aar: {msg}", file=sys.stderr)


def _version() -> str:
    """Installed distribution version; "unknown" when run from a bare source tree."""
    try:
        return _dist_version("another-auto-reviewer")
    except PackageNotFoundError:
        return "unknown"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="aar", description="Advisory AI code review.")
    p.add_argument("--version", action="version", version=f"aar {_version()}")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("review", help="review a commit range or a pull request")
    r.add_argument("--repo", type=Path, default=Path.cwd(), help="path to the checkout")
    r.add_argument("--base", help="base ref; defaults to the default branch")
    r.add_argument("--head", default="HEAD")
    r.add_argument("--engine", choices=("claude", "fake"), default="claude")
    r.add_argument("--fake-fixture", type=Path, help="ReviewOutput JSON for --engine fake")
    r.add_argument(
        "--sink",
        choices=("markdown", "rdjsonl", *FORGE_SINKS),
        default="markdown",
        help="auto picks github/gitea from the CI environment",
    )
    r.add_argument("--pr", help="owner/repo#N for a forge sink outside of CI")
    r.add_argument("--out", type=Path, help="write markdown/rdjsonl here instead of stdout")
    r.add_argument("--config", type=Path, help="path to aar.toml")
    r.add_argument("--context", default="", help="PR title/description, treated as untrusted")
    r.add_argument("--strict", action="store_true", help="exit 1 if the engine failed")

    s = sub.add_parser(
        "serve",
        help="run the webhook receiver (and worker) for PR events; "
        "needs AAR_WEBHOOK_SECRET and AAR_FORGE_URL",
    )
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8787)
    s.add_argument(
        "--no-worker", action="store_true", help="only receive; run `aar work` elsewhere"
    )
    s.add_argument("--engine", choices=("claude", "fake"), default="claude")

    w = sub.add_parser("work", help="process queued review jobs")
    w.add_argument("--once", action="store_true", help="process at most one job and exit")
    w.add_argument("--engine", choices=("claude", "fake"), default="claude")

    h = sub.add_parser("hook", help="git server hook entry points")
    hs = h.add_subparsers(dest="hook", required=True)
    pr = hs.add_parser("post-receive", help="read ref updates on stdin and enqueue reviews")
    pr.add_argument("--repo", type=Path, default=Path.cwd())
    pr.add_argument("--owner", default="local")

    i = sub.add_parser("init", help="install into a repository")
    i.add_argument("--hook", type=Path, metavar="BARE_REPO", help="install a post-receive hook")
    i.add_argument("--aar-bin", default=sys.argv[0] if sys.argv else "aar")
    return p


def make_engine(name: str, fixture: Path | None = None) -> Engine:
    return FakeEngine(fixture) if name == "fake" else ClaudeCodeEngine()


def make_local_sink(name: str, out: Path | None) -> Sink:
    return RdjsonlSink(out) if name == "rdjsonl" else MarkdownSink(out)


def detect_forge(env: Mapping[str, str]) -> str:
    if gta.is_gitea_actions(env):
        return "gitea"
    if env.get("GITHUB_ACTIONS") == "true":
        return "github"
    raise gha.TriggerError("could not detect a CI forge; pass --sink github or --sink gitea")


def _token(forge: str, env: Mapping[str, str]) -> str:
    names = (
        ("GITEA_TOKEN", "FORGEJO_TOKEN", "GITHUB_TOKEN")
        if forge == "gitea"
        else ("GITHUB_TOKEN", "GH_TOKEN")
    )
    return next((env[n] for n in names if env.get(n)), "")


def _pull_request(
    forge: str, args: argparse.Namespace, env: Mapping[str, str], token: str
) -> PullRequestRef:
    if args.pr:
        owner, repo, number = gha.parse_pr_spec(args.pr)
        api = env.get("GITHUB_API_URL") or ("https://api.github.com" if forge == "github" else "")
        if not api:
            raise gha.TriggerError(
                "set GITHUB_API_URL to the Gitea API base, e.g. https://codeberg.org/api/v1"
            )
        fetch = gha.pr_from_api if forge == "github" else gta.pr_from_api
        return fetch(api, owner, repo, number, token)
    return gha.pr_from_env(env) if forge == "github" else gta.pr_from_env(env)


def _report(review, published) -> None:
    _log(
        f"{len(review.inline)} inline, {len(review.summary_only)} summary-only, "
        f"{len(review.skipped)} skipped; {published.message}"
    )
    if published.url:
        _log(published.url)
    if review.engine_error:
        _log(f"engine: {review.engine_error}")


def review_local(args: argparse.Namespace, repo: Path, config: Config) -> int:
    base = args.base or default_branch(repo)
    review, published = review_and_publish(
        repo,
        base,
        args.head,
        config,
        make_engine(args.engine, args.fake_fixture),
        make_local_sink(args.sink, args.out),
        args.context,
    )
    _report(review, published)
    return 1 if (args.strict and review.engine_error) else EXIT_OK


def review_forge(
    args: argparse.Namespace, repo: Path, config: Config, env: Mapping[str, str]
) -> int:
    forge = detect_forge(env) if args.sink == "auto" else args.sink
    token = _token(forge, env)
    if not token:
        _log("a forge token is required (GITHUB_TOKEN or GITEA_TOKEN)")
        return EXIT_USAGE
    pr = _pull_request(forge, args, env, token)
    if pr.from_fork:
        _log("pull request comes from a fork; refusing to run with secrets")
        return EXIT_OK
    if pr.draft:
        _log("pull request is a draft; skipping")
        return EXIT_OK
    if forge == "github":
        merge_base = gha.merge_base_via_api(pr, token)
    else:
        merge_base = ensure_merge_base(repo, pr.base_sha, pr.head_sha)
    gha.prepare_checkout(repo, pr, merge_base, token)
    changeset = build_changeset(repo, merge_base, pr.head_sha, three_dot=False)
    sink: Sink = GitHubSink(pr, token) if forge == "github" else GiteaSink(pr, token)
    review = review_changeset(
        changeset,
        config,
        make_engine(args.engine, args.fake_fixture),
        sink.existing(),
        pr.context,
    )
    published = sink.publish(review)
    _report(review, published)
    return 1 if (args.strict and (review.engine_error or not published.ok)) else EXIT_OK


def cmd_review(args: argparse.Namespace) -> int:
    repo = args.repo.resolve()
    env = os.environ
    forge_mode = args.sink in FORGE_SINKS
    try:
        # A developer's own checkout may set anything; a PR under review may not pick
        # the binary, tools, model or budget.
        config = load_config(repo, env, args.config, trust_file=not forge_mode)
    except (ValidationError, ValueError, OSError) as exc:
        _log(f"invalid configuration: {exc}")
        return EXIT_USAGE
    try:
        if forge_mode:
            return review_forge(args, repo, config, env)
        return review_local(args, repo, config)
    except (GitError, gha.TriggerError) as exc:
        _log(str(exc))
        return EXIT_USAGE
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text[:300]
        _log(f"forge API {exc.response.status_code} on {exc.request.url.path}: {detail}")
        return 1 if args.strict else EXIT_OK
    except httpx.HTTPError as exc:
        _log(f"forge API error: {exc}")
        return 1 if args.strict else EXIT_OK


def cmd_serve(args: argparse.Namespace) -> int:
    try:
        import uvicorn
    except ImportError:
        _log("install the server extra: uv pip install 'another-auto-reviewer[server]'")
        return EXIT_USAGE
    from .triggers.webhook import create_app

    secret = os.environ.get("AAR_WEBHOOK_SECRET", "")
    if not secret:
        _log("AAR_WEBHOOK_SECRET is required")
        return EXIT_USAGE
    settings = settings_from_env()
    # Fail closed: without a pinned forge host a signed payload could point the bot's
    # token at any server, since repo admins can read the webhook secret.
    forge_url = settings.forge_url
    if not forge_url:
        _log("AAR_FORGE_URL is required, e.g. https://codeberg.org")
        return EXIT_USAGE
    if not args.no_worker:
        threading.Thread(
            target=work_forever, args=(settings, make_engine(args.engine)), daemon=True
        ).start()
    uvicorn.run(create_app(secret, settings.queue_path, forge_url), host=args.host, port=args.port)
    return EXIT_OK


def cmd_work(args: argparse.Namespace) -> int:
    settings = settings_from_env()
    engine = make_engine(args.engine)
    if args.once:
        return EXIT_OK if work_once(settings, engine) else 3
    work_forever(settings, engine)
    return EXIT_OK


def cmd_hook(args: argparse.Namespace) -> int:
    settings = settings_from_env()
    jobs = post_receive.jobs_from_push(sys.stdin, args.repo.resolve(), args.owner)
    conn = q.connect(settings.queue_path)
    try:
        for job in jobs:
            q.enqueue(conn, job)
    finally:
        conn.close()
    if jobs:
        print(f"aar: queued review for {', '.join(j.head_ref for j in jobs)}", file=sys.stderr)
    return EXIT_OK


def cmd_init(args: argparse.Namespace) -> int:
    if not args.hook:
        _log("nothing to do; try --hook <bare-repo>")
        return EXIT_USAGE
    hooks = args.hook.resolve() / "hooks"
    if not hooks.is_dir():
        _log(f"{hooks} is not a git hooks directory")
        return EXIT_USAGE
    target = hooks / "post-receive"
    if target.exists():
        _log(f"{target} exists; install into {hooks / 'post-receive.d'} by hand or remove it first")
        return EXIT_USAGE
    settings = settings_from_env()
    target.write_text(post_receive.hook_script(settings.state_dir, args.aar_bin))
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)
    _log(f"installed {target}; run `aar work` with AAR_STATE_DIR={settings.state_dir}")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    handlers = {
        "review": cmd_review,
        "serve": cmd_serve,
        "work": cmd_work,
        "hook": cmd_hook,
        "init": cmd_init,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
