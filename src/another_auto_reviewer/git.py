"""Thin, effectful wrappers around the git CLI. Everything returns plain data."""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

from .diffmap import parse_unified_diff
from .model import ChangeSet


class GitError(RuntimeError):
    pass


def _run(argv: list[str], env: Mapping[str, str] | None = None) -> str:
    """Run git; on failure raise GitError carrying stderr only, never the argv or env,
    so credentials cannot leak into logs or the job table."""
    proc = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        check=False,
        env=None if env is None else dict(env),
    )
    if proc.returncode != 0:
        shown = " ".join(a for a in argv[1:] if not a.startswith("-c"))[:120]
        raise GitError(f"git {shown} failed: {proc.stderr.strip()[:1000]}")
    return proc.stdout


def run_git(repo_dir: Path, *args: str, env: Mapping[str, str] | None = None) -> str:
    return _run(["git", "-C", str(repo_dir), *args], env)


_ASKPASS = """#!/bin/sh
case "$1" in
  *sername*) echo "x-access-token" ;;
  *) printf '%s' "$AAR_GIT_TOKEN" ;;
esac
"""


@contextmanager
def token_env(token: str | None) -> Iterator[dict[str, str] | None]:
    """Environment that lets git authenticate over HTTPS without the token appearing on
    any command line or in any file: GIT_ASKPASS reads it from the environment."""
    if not token:
        yield None
        return
    with tempfile.TemporaryDirectory(prefix="aar-askpass-") as tmp:
        script = Path(tmp) / "askpass.sh"
        script.write_text(_ASKPASS)
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        yield {
            **os.environ,
            "GIT_ASKPASS": str(script),
            "AAR_GIT_TOKEN": token,
            "GIT_TERMINAL_PROMPT": "0",
        }


def rev_parse(repo_dir: Path, ref: str) -> str:
    return run_git(repo_dir, "rev-parse", "--verify", f"{ref}^{{commit}}").strip()


def rev_parse_object(repo_dir: Path, ref: str) -> str:
    """Like rev_parse but also accepts a tree, such as the empty tree used as the base
    for a root commit."""
    return run_git(repo_dir, "rev-parse", "--verify", f"{ref}^{{}}").strip()


def merge_base(repo_dir: Path, base: str, head: str) -> str:
    return run_git(repo_dir, "merge-base", base, head).strip()


def default_branch(repo_dir: Path) -> str:
    """Best effort: origin/HEAD, else main, else master."""
    try:
        ref = run_git(repo_dir, "symbolic-ref", "refs/remotes/origin/HEAD").strip()
        return ref.removeprefix("refs/remotes/")
    except GitError:
        return next(
            (b for b in ("main", "master") if _ref_exists(repo_dir, b)),
            "HEAD~1",
        )


def name_from_url(url: str) -> str:
    """Pure: the `owner/name` of a clone URL, for matching the operator's `[repos]`
    tables. Understands https://host/owner/name.git, ssh://git@host:22/owner/name and
    git@host:owner/name.git; anything with fewer than two path parts gives ''."""
    url = url.strip()
    if not url:
        return ""
    path = urlparse(url).path if "://" in url else url.rsplit(":", 1)[-1]
    parts = [p for p in path.strip("/").split("/") if p]
    if len(parts) < 2:
        return ""
    return f"{parts[-2]}/{parts[-1].removesuffix('.git')}"


def origin_name(repo_dir: Path) -> str:
    """Best effort `owner/name` from the origin remote; '' when there is none."""
    try:
        return name_from_url(run_git(repo_dir, "remote", "get-url", "origin"))
    except GitError:
        return ""


def _ref_exists(repo_dir: Path, ref: str) -> bool:
    try:
        rev_parse(repo_dir, ref)
        return True
    except GitError:
        return False


def parent_or_empty_tree(repo_dir: Path, sha: str) -> str:
    """`sha^` when it exists, else the empty tree, which diffs as 'everything added'."""
    try:
        return rev_parse(repo_dir, f"{sha}^")
    except GitError:
        return run_git(repo_dir, "hash-object", "-t", "tree", "/dev/null").strip()


def diff_text(repo_dir: Path, base: str, head: str) -> str:
    return run_git(
        repo_dir,
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--unified=3",
        "--find-renames",
        base,
        head,
        "--",
    )


def build_changeset(repo_dir: Path, base: str, head: str, *, three_dot: bool = True) -> ChangeSet:
    """Resolve refs, pick the merge base when asked, and parse the diff."""
    head_sha = rev_parse(repo_dir, head)
    base_sha = (
        merge_base(repo_dir, base, head_sha) if three_dot else rev_parse_object(repo_dir, base)
    )
    text = diff_text(repo_dir, base_sha, head_sha)
    return ChangeSet(
        repo_dir=repo_dir,
        base=base_sha,
        head=head_sha,
        files=parse_unified_diff(text),
        diff_text=text,
    )


def commit_message(repo_dir: Path, sha: str) -> str:
    return run_git(repo_dir, "log", "-1", "--format=%B", sha)


def worktree_add(repo_dir: Path, sha: str, dest: Path) -> Path:
    run_git(repo_dir, "worktree", "add", "--detach", str(dest), sha)
    return dest


def worktree_remove(repo_dir: Path, dest: Path) -> None:
    run_git(repo_dir, "worktree", "remove", "--force", str(dest))


def notes_add(repo_dir: Path, sha: str, text: str, ref: str = "review") -> None:
    run_git(repo_dir, "notes", f"--ref={ref}", "add", "-f", "-m", text, sha)


def push_notes(repo_dir: Path, url: str, ref: str = "review") -> None:
    """Push by URL, not remote name: a --mirror remote refuses explicit refspecs."""
    run_git(repo_dir, "push", "--quiet", url, f"refs/notes/{ref}:refs/notes/{ref}")


def mirror_path(state_dir: Path, forge: str, owner: str, repo: str, clone_url: str) -> Path:
    """One mirror per distinct source. Forge repos are unique by owner/repo; local bare
    repos are keyed by a hash of their full path so two `app.git` in different
    directories never share a mirror."""
    if forge == "git":
        digest = hashlib.sha1(clone_url.encode()).hexdigest()[:16]
        return state_dir / "repos" / "git" / f"{repo}-{digest}.git"
    return state_dir / "repos" / forge / owner / f"{repo}.git"


def clone_or_fetch_mirror(clone_url: str, dest: Path, token: str | None = None) -> Path:
    """Keep a bare mirror per repository so repeated reviews only fetch deltas."""
    use_token = token if clone_url.startswith("http") else None
    with token_env(use_token) as env:
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            _run(["git", "clone", "--mirror", "--quiet", clone_url, str(dest)], env)
        else:
            run_git(dest, "fetch", "--quiet", "--prune", "origin", env=env)
    return dest


def ensure_merge_base(repo_dir: Path, base: str, head: str, depths=(50, 500, 0)) -> str:
    """In a shallow checkout, deepen until the merge base is reachable. depth 0 = full."""
    for depth in depths:
        try:
            return merge_base(repo_dir, base, head)
        except GitError:
            args = ["--unshallow"] if depth == 0 else [f"--deepen={depth}"]
            try:
                run_git(repo_dir, "fetch", "--no-tags", "--quiet", *args, "origin", base, head)
            except GitError:
                run_git(repo_dir, "fetch", "--no-tags", "--quiet", "origin", base, head)
    return merge_base(repo_dir, base, head)
