"""Thin, effectful wrappers around the git CLI. Everything returns plain data."""

from __future__ import annotations

import subprocess
from pathlib import Path

from .diffmap import parse_unified_diff
from .model import ChangeSet


class GitError(RuntimeError):
    pass


def run_git(repo_dir: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def rev_parse(repo_dir: Path, ref: str) -> str:
    return run_git(repo_dir, "rev-parse", "--verify", f"{ref}^{{commit}}").strip()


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


def _ref_exists(repo_dir: Path, ref: str) -> bool:
    try:
        rev_parse(repo_dir, ref)
        return True
    except GitError:
        return False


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
    base_sha = merge_base(repo_dir, base, head_sha) if three_dot else rev_parse(repo_dir, base)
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


def mirror_path(state_dir: Path, forge: str, owner: str, repo: str) -> Path:
    return state_dir / "repos" / forge / owner / f"{repo}.git"


def clone_or_fetch_mirror(clone_url: str, dest: Path, token: str | None = None) -> Path:
    """Keep a bare mirror per repository so repeated reviews only fetch deltas.
    A token, when given, is passed through a one-shot credential helper and never
    written to disk."""
    url = clone_url
    helper = (
        [
            "-c",
            f"credential.helper=!f() {{ echo username=x-access-token; echo password={token}; }}; f",
        ]
        if token and clone_url.startswith("http")
        else []
    )
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", *helper, "clone", "--mirror", "--quiet", url, str(dest)],
            check=True,
            capture_output=True,
            text=True,
        )
    else:
        subprocess.run(
            ["git", *helper, "-C", str(dest), "fetch", "--quiet", "--prune", "origin"],
            check=True,
            capture_output=True,
            text=True,
        )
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
