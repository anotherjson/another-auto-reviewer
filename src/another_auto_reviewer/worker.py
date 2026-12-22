"""Queue consumer: fetch the repository, check out the head, review, publish, clean up.
Used by `aar serve` (webhook mode) and `aar work` (post-receive hook mode)."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import traceback
from collections.abc import Mapping
from pathlib import Path

from . import git
from . import queue as q
from .config import Config, load_config
from .engine.base import Engine
from .forge import ReviewJob
from .model import PublishResult, Review
from .pipeline import review_changeset
from .render import render_markdown
from .sinks.base import Sink
from .sinks.gitea import GiteaSink
from .sinks.github import GitHubSink
from .sinks.markdown import MarkdownSink
from .triggers.webhook import job_allowed


class WorkerSettings:
    def __init__(self, state_dir: Path, env: Mapping[str, str]) -> None:
        self.state_dir = state_dir
        self.env = env

    @property
    def queue_path(self) -> Path:
        return self.state_dir / "queue.sqlite"

    @property
    def forge_url(self) -> str:
        """The one forge host jobs may clone from and report to (AAR_FORGE_URL)."""
        return self.env.get("AAR_FORGE_URL", "")

    def token_for(self, forge: str) -> str:
        names = {"github": ("GITHUB_TOKEN", "GH_TOKEN"), "gitea": ("GITEA_TOKEN", "FORGEJO_TOKEN")}
        return next((self.env[n] for n in names.get(forge, ()) if self.env.get(n)), "")

    def notes_dir(self) -> Path | None:
        raw = self.env.get("AAR_REVIEWS_DIR")
        return Path(raw) if raw else None


def sink_for(job: ReviewJob, settings: WorkerSettings) -> Sink:
    if job.kind == "pr" and job.forge == "github":
        return GitHubSink(job.to_pull_request(), settings.token_for("github"))
    if job.kind == "pr" and job.forge == "gitea":
        return GiteaSink(job.to_pull_request(), settings.token_for("gitea"))
    out = settings.notes_dir()
    target = out / job.owner / job.repo / f"{job.head_sha[:12]}.md" if out else None
    return MarkdownSink(target)


def _checkout(job: ReviewJob, settings: WorkerSettings) -> tuple[Path, Path]:
    """Returns (mirror, worktree). The mirror persists; the worktree is temporary."""
    mirror = git.mirror_path(settings.state_dir, job.forge, job.owner, job.repo, job.clone_url)
    git.clone_or_fetch_mirror(job.clone_url, mirror, settings.token_for(job.forge) or None)
    worktree = Path(tempfile.mkdtemp(prefix="aar-wt-", dir=settings.state_dir / "tmp"))
    worktree.rmdir()
    git.worktree_add(mirror, job.head_sha, worktree)
    return mirror, worktree


def _base_for(job: ReviewJob, mirror: Path) -> str:
    """The commit to diff against. A new branch is compared with the default branch; when
    that yields the head itself (first push of the default branch, or a branch that is
    already merged) fall back to the parent commit, and for a root commit to the empty
    tree so the whole content is reviewed once."""
    if job.base_sha:
        return git.merge_base(mirror, job.base_sha, job.head_sha)
    try:
        base = git.merge_base(mirror, git.default_branch(mirror), job.head_sha)
    except git.GitError:
        base = job.head_sha
    return base if base != job.head_sha else git.parent_or_empty_tree(mirror, job.head_sha)


def run_job(
    job: ReviewJob, settings: WorkerSettings, engine: Engine
) -> tuple[Review, PublishResult]:
    # Checked before any clone: a queued job's URLs come from a webhook payload, and the
    # forge token must never be sent to a host the operator did not configure.
    if job.forge != "git" and settings.forge_url and not job_allowed(job, settings.forge_url):
        raise ValueError(f"repository host not allowed by AAR_FORGE_URL: {job.clone_url}")
    (settings.state_dir / "tmp").mkdir(parents=True, exist_ok=True)
    mirror, worktree = _checkout(job, settings)
    try:
        # The head commit is untrusted: its aar.toml may tune thresholds and excludes
        # but never what gets executed or how much it may cost. The operator's config
        # (AAR_CONFIG_FILE / AAR_CONFIG_TOML) may hold a [repos] table for this repository.
        config: Config = load_config(worktree, settings.env, trust_file=False, repo=job.full_name)
        # Claude Code rule syntax, `//` = filesystem root: the queue holds other repos'
        # PR text and repos/ holds their mirrors, so the engine may not read either.
        state_root = str(settings.state_dir).lstrip("/")
        config = config.model_copy(
            update={
                "deny_paths": (
                    *config.deny_paths,
                    f"//{state_root}/queue.sqlite",
                    f"//{state_root}/repos/**",
                )
            }
        )
        base = _base_for(job, mirror)
        changeset = git.build_changeset(worktree, base, job.head_sha, three_dot=False)
        sink = sink_for(job, settings)
        context = f"Title: {job.title}\n\n{job.body}".strip() if job.title else ""
        review = review_changeset(changeset, config, engine, sink.existing(), context)
        published = sink.publish(review)
        if job.kind == "push" and job.forge == "git":
            # Attach the review to the commit as a git note and push the notes ref back
            # to the origin repository so `git fetch origin refs/notes/review:refs/notes/review`
            # shows it to every clone.
            git.notes_add(mirror, job.head_sha, render_markdown(review))
            git.push_notes(mirror, job.clone_url)
        return review, published
    finally:
        try:
            git.worktree_remove(mirror, worktree)
        except git.GitError:
            shutil.rmtree(worktree, ignore_errors=True)


def work_once(settings: WorkerSettings, engine: Engine) -> bool:
    """Process one job if any. Returns False when the queue was empty."""
    conn = q.connect(settings.queue_path)
    try:
        job = q.claim_next(conn)
        if job is None:
            return False
        try:
            review, published = run_job(job, settings, engine)
            summary = (
                f"{len(review.inline)} inline, {len(review.summary_only)} summary-only; "
                f"{published.message}"
            )
            if review.session_id:
                q.remember_session(conn, job.dedup_key, review.session_id, job.head_sha)
            q.finish(conn, job.id, published.ok and not review.engine_error, summary)
            print(f"aar worker: {job.dedup_key} @ {job.head_sha[:12]}: {summary}", flush=True)
        except Exception:
            err = traceback.format_exc()
            q.finish(conn, job.id, False, err)
            print(f"aar worker: {job.dedup_key} failed:\n{err}", flush=True)
        return True
    finally:
        conn.close()


def work_forever(settings: WorkerSettings, engine: Engine, poll_seconds: float = 3.0) -> None:
    while True:
        if not work_once(settings, engine):
            time.sleep(poll_seconds)


def settings_from_env(env: Mapping[str, str] | None = None) -> WorkerSettings:
    env = dict(os.environ if env is None else env)
    return WorkerSettings(Path(env.get("AAR_STATE_DIR", "aar-state")).resolve(), env)
