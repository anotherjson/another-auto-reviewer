"""SQLite-backed job queue shared by the webhook receiver, the post-receive hook and
the worker. Small on purpose: one table, newest job per target wins."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from .forge import ReviewJob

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
CREATE TABLE IF NOT EXISTS sessions (
  dedup_key TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  head_sha TEXT NOT NULL,
  updated_at REAL NOT NULL
);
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


def remember_session(conn: sqlite3.Connection, dedup_key: str, session_id: str, head: str) -> None:
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO sessions (dedup_key, session_id, head_sha, updated_at) "
            "VALUES (?, ?, ?, ?)",
            (dedup_key, session_id, head, time.time()),
        )


def previous_session(conn: sqlite3.Connection, dedup_key: str) -> tuple[str, str] | None:
    row = conn.execute(
        "SELECT session_id, head_sha FROM sessions WHERE dedup_key=?", (dedup_key,)
    ).fetchone()
    return (row[0], row[1]) if row else None
