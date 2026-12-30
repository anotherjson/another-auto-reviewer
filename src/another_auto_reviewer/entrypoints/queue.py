"""SQLite-backed job queue shared by the webhook receiver, the post-receive hook and
the worker. Small on purpose: one table, newest job per target wins."""

from __future__ import annotations

import sqlite3
import time
import uuid
from pathlib import Path
from typing import Literal

from ..hosts.base import PullRequestRef, url_on_host
from ..model import Frozen

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  dedup_key TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued',   -- queued | running | done | failed | superseded
  payload TEXT NOT NULL,
  created_at REAL NOT NULL,
  started_at REAL,
  finished_at REAL,
  result TEXT
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created_at);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    return conn


def enqueue(conn: sqlite3.Connection, job: ReviewJob) -> None:
    """Insert the job and mark older queued jobs for the same target superseded."""
    with conn:
        conn.execute(
            "UPDATE jobs SET status='superseded', finished_at=? "
            "WHERE dedup_key=? AND status='queued'",
            (time.time(), job.dedup_key),
        )
        conn.execute(
            "INSERT OR REPLACE INTO jobs (id, dedup_key, status, payload, created_at) "
            "VALUES (?, ?, 'queued', ?, ?)",
            (job.id, job.dedup_key, job.model_dump_json(), time.time()),
        )


def claim_next(conn: sqlite3.Connection) -> ReviewJob | None:
    """Atomically move the oldest queued job to running and return it."""
    with conn:
        row = conn.execute(
            "SELECT id, payload FROM jobs WHERE status='queued' ORDER BY created_at LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        updated = conn.execute(
            "UPDATE jobs SET status='running', started_at=? WHERE id=? AND status='queued'",
            (time.time(), row[0]),
        ).rowcount
    return ReviewJob.model_validate_json(row[1]) if updated else claim_next(conn)


def finish(conn: sqlite3.Connection, job_id: str, ok: bool, result: str) -> None:
    with conn:
        conn.execute(
            "UPDATE jobs SET status=?, finished_at=?, result=? WHERE id=?",
            ("done" if ok else "failed", time.time(), result[:2000], job_id),
        )


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall()
    return dict(rows)


class ReviewJob(Frozen):
    """Unit of work for the queue: review one head commit of one repository."""

    id: str
    kind: Literal["pr", "push"]
    forge: Literal["github", "gitea", "git"]
    clone_url: str
    owner: str
    repo: str
    head_sha: str
    base_sha: str = ""
    head_ref: str = ""
    base_ref: str = ""
    number: int | None = None
    api_url: str = ""
    title: str = ""
    body: str = ""
    html_url: str = ""

    @classmethod
    def from_pull_request(cls, pr: PullRequestRef, clone_url: str) -> ReviewJob:
        """The job that reviews a pull request's head. The id is assigned here for now."""
        return cls(
            id=uuid.uuid4().hex,
            kind="pr",
            forge=pr.forge,
            clone_url=clone_url,
            owner=pr.owner,
            repo=pr.repo,
            number=pr.number,
            api_url=pr.api_url,
            base_ref=pr.base_ref,
            base_sha=pr.base_sha,
            head_ref=pr.head_ref,
            head_sha=pr.head_sha,
            title=pr.title,
            body=pr.body,
            html_url=pr.html_url,
        )

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repo}"

    @property
    def dedup_key(self) -> str:
        """Jobs sharing this key supersede each other: newest push wins."""
        target = f"#{self.number}" if self.number is not None else self.head_ref
        # Local bare repos are identified by path: two `app.git` must not collide.
        source = self.clone_url if self.forge == "git" else self.full_name
        return f"{self.forge}:{source}:{target}"

    def to_pull_request(self) -> PullRequestRef:
        if self.number is None or self.forge == "git":
            raise ValueError("job is not a pull request")
        return PullRequestRef(
            forge=self.forge,
            api_url=self.api_url,
            owner=self.owner,
            repo=self.repo,
            number=self.number,
            base_ref=self.base_ref,
            base_sha=self.base_sha,
            head_ref=self.head_ref,
            head_sha=self.head_sha,
            title=self.title,
            body=self.body,
            html_url=self.html_url,
        )


def job_allowed(job: ReviewJob, forge_url: str) -> bool:
    """Pure: the job only talks to the forge the operator configured. A signed payload
    is still attacker-controlled (repo admins can read the webhook secret), so its
    clone_url and api_url must not be able to redirect the bot's token elsewhere.
    GitHub's api_url is hardcoded to api.github.com and skipped."""
    urls = (job.clone_url,) if job.forge == "github" else (job.clone_url, job.api_url)
    return all(url_on_host(url, forge_url) for url in urls)
