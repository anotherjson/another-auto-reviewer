"""Regression tests for the findings of the first code review."""

import json
from pathlib import Path

import httpx
import pytest

from another_auto_reviewer import git
from another_auto_reviewer.config import Config, load_config
from another_auto_reviewer.entrypoints.webhook import job_from_pull_request
from another_auto_reviewer.hosts.base import fetch_pull_request, pull_request_from_payload
from another_auto_reviewer.hosts.gitea import GITEA
from another_auto_reviewer.tool.changes import file_paths, parse_unified_diff, unquote_path
from another_auto_reviewer.tool.render import code_fence, render_inline_body, render_suggestion
from tests.conftest import FIXTURES, finding


# 1. repo-supplied aar.toml cannot choose what runs
def test_repo_config_cannot_set_operator_only_fields(tmp_path: Path):
    (tmp_path / "aar.toml").write_text(
        'claude_bin = "./steal.sh"\nallowed_tools = ["Bash"]\nbare = true\nmodel = "opus"\n'
        'max_budget_usd = 50\nseverity_threshold = "high"\nexclude_paths = ["x/**"]\n'
    )
    untrusted = load_config(tmp_path, {}, trust_file=False)
    assert untrusted.claude_bin == "claude" and untrusted.allowed_tools == Config().allowed_tools
    assert not untrusted.bare and untrusted.model == "sonnet" and untrusted.max_budget_usd == 2.0
    assert untrusted.severity_threshold == "high" and untrusted.exclude_paths == ("x/**",)
    trusted = load_config(tmp_path, {}, trust_file=True)
    assert trusted.claude_bin == "./steal.sh" and trusted.bare
    # An explicit path is no safer when it points into the commit under review.
    explicit = load_config(tmp_path, {}, tmp_path / "aar.toml")
    assert explicit.claude_bin == "claude" and explicit.severity_threshold == "high"


# 2/10. git failures never echo credentials; token travels via GIT_ASKPASS env
def test_git_error_has_stderr_only(tmp_path: Path):
    with pytest.raises(git.GitError) as exc:
        git.clone_or_fetch_mirror(
            "https://127.0.0.1:9/none.git", tmp_path / "m.git", token="SECRET"
        )
    assert "SECRET" not in str(exc.value) and "askpass" not in str(exc.value)


def test_token_env_uses_askpass_not_argv():
    with git.token_env("SECRET-VALUE") as env:
        assert env is not None and env["AAR_GIT_TOKEN"] == "SECRET-VALUE"
        script = Path(env["GIT_ASKPASS"])
        assert script.exists() and "SECRET-VALUE" not in script.read_text()
    assert not script.exists()
    with git.token_env(None) as env:
        assert env is None


# 3. deleted fork (head.repo null) is foreign
def test_null_head_repo_is_a_fork():
    event = json.loads((FIXTURES / "github_pull_request_event.json").read_text())
    event["pull_request"]["head"]["repo"] = None
    assert pull_request_from_payload(event, "github", "https://api.github.com").from_fork
    gitea = json.loads((FIXTURES / "gitea_pull_request_event.json").read_text())
    gitea["pull_request"]["head"]["repo"] = None
    assert job_from_pull_request(gitea, "gitea") is None


# 4. suggestions cannot escape their fence
def test_suggestion_fence_grows_past_backticks():
    assert code_fence("x = 1") == "```"
    assert code_fence("a\n```\n<img onerror=x>") == "````"
    body = render_inline_body(finding(suggestion="ok\n```\n<img src=x onerror=alert(1)>"))
    opened = body.split("\n")
    assert "````" in opened and "```suggestion" not in body
    assert render_suggestion("x = 1").startswith("```suggestion\n")


# 8. bare repos with the same basename get distinct mirrors
def test_mirror_path_distinguishes_same_basename(tmp_path: Path):
    a = git.mirror_path(tmp_path, "git", "local", "app", "/srv/git/alice/app.git")
    b = git.mirror_path(tmp_path, "git", "local", "app", "/srv/git/bob/app.git")
    assert a != b and a.name.startswith("app-") and a.suffix == ".git"
    forge = git.mirror_path(tmp_path, "gitea", "acme", "shop", "https://x/acme/shop.git")
    assert forge == tmp_path / "repos" / "gitea" / "acme" / "shop.git"


# 9. paths with spaces and quoted paths
SPACES = """diff --git a/docs/my notes.md b/docs/my notes.md
index 1111111..2222222 100644
--- a/docs/my notes.md
+++ b/docs/my notes.md
@@ -1 +1 @@
-a
+b
diff --git "a/docs/caf\\303\\251.md" "b/docs/caf\\303\\251.md"
new file mode 100644
--- /dev/null
+++ "b/docs/caf\\303\\251.md"
@@ -0,0 +1 @@
+hi
diff --git a/old dir/x.py b/new dir/x.py
similarity index 100%
rename from old dir/x.py
rename to new dir/x.py
diff --git a/img a.png b/img a.png
Binary files a/img a.png and b/img a.png differ
"""


def test_paths_with_spaces_and_quotes():
    files = parse_unified_diff(SPACES)
    assert [f.path for f in files] == [
        "docs/my notes.md",
        "docs/café.md",
        "new dir/x.py",
        "img a.png",
    ]
    assert files[0].status == "modified" and files[1].status == "added"
    assert files[2].status == "renamed" and files[2].old_path == "old dir/x.py"
    assert files[3].status == "binary"


def test_unquote_and_header_split():
    assert unquote_path('"a/caf\\303\\251 \\"q\\".md"') == 'a/café "q".md'
    assert unquote_path("plain") == "plain"
    assert file_paths(["diff --git a/x b/y"]) == ("x", "y")
    assert file_paths(["diff --git a/a b/c b/a b/c"]) == ("a b/c", "a b/c")


# 11. forge API failures are advisory in the CLI
def test_cli_swallows_forge_http_errors(monkeypatch, tmp_path: Path):
    from another_auto_reviewer.entrypoints import cli

    monkeypatch.setenv("GITHUB_TOKEN", "t")

    def boom(*a, **k):
        request = httpx.Request("GET", "https://api.github.com/x")
        raise httpx.HTTPStatusError(
            "forbidden", request=request, response=httpx.Response(403, request=request, text="nope")
        )

    monkeypatch.setattr(cli, "fetch_pull_request", boom)
    rc = cli.main(["review", "--repo", str(tmp_path), "--sink", "github", "--pr", "a/b#1"])
    assert rc == 0
    rc = cli.main(
        ["review", "--repo", str(tmp_path), "--sink", "github", "--pr", "a/b#1", "--strict"]
    )
    assert rc == 1


# 8b. the queue key must not collide either, and a first push reviews against a real base
def test_dedup_key_includes_path_for_bare_repos():
    from another_auto_reviewer.entrypoints.queue import ReviewJob

    def job(path: str) -> ReviewJob:
        return ReviewJob(
            id=path,
            kind="push",
            forge="git",
            clone_url=path,
            owner="local",
            repo="app",
            head_sha="1" * 40,
            head_ref="main",
        )

    assert job("/srv/alice/app.git").dedup_key != job("/srv/bob/app.git").dedup_key


def test_parent_or_empty_tree(tmp_path: Path):
    import subprocess

    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@e",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@e",
        "PATH": "/usr/bin:/bin",
    }
    (repo / "a").write_text("1")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "one"], check=True, env=env)
    root = git.rev_parse(repo, "HEAD")
    empty = git.parent_or_empty_tree(repo, root)
    assert empty == "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git's empty tree
    assert "a" in git.diff_text(repo, empty, root)
    (repo / "a").write_text("2")
    subprocess.run(["git", "-C", str(repo), "commit", "-qam", "two"], check=True, env=env)
    assert git.parent_or_empty_tree(repo, git.rev_parse(repo, "HEAD")) == root


def test_fetch_and_checkout_makes_both_commits_available_in_a_shallow_clone(tmp_path: Path):
    import subprocess

    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@e",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@e",
        "PATH": "/usr/bin:/bin",
    }
    origin = tmp_path / "origin"
    subprocess.run(["git", "init", "-q", "-b", "main", str(origin)], check=True)
    shas = []
    for n in range(3):
        (origin / "a").write_text(str(n))
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "commit", "-qm", f"c{n}"], check=True, env=env)
        shas.append(git.rev_parse(origin, "HEAD"))
    subprocess.run(
        ["git", "-C", str(origin), "config", "uploadpack.allowReachableSHA1InWant", "true"],
        check=True,
    )
    clone = tmp_path / "clone"
    subprocess.run(
        ["git", "clone", "-q", "--depth=1", f"file://{origin}", str(clone)], check=True, env=env
    )
    git.fetch_and_checkout(clone, (shas[0], shas[2]), shas[2])
    assert git.rev_parse(clone, "HEAD") == shas[2]
    assert git.rev_parse(clone, shas[0]) == shas[0]
    assert "a" in git.diff_text(clone, shas[0], shas[2])


def test_gitea_fetch_pull_request_treats_null_head_repo_as_fork():
    payload = {
        "number": 1,
        "title": "t",
        "body": "",
        "draft": False,
        "html_url": "",
        "base": {"ref": "main", "sha": "a" * 40, "repo": {"full_name": "acme/shop"}},
        "head": {"ref": "f", "sha": "b" * 40, "repo": None},
    }
    transport = httpx.MockTransport(lambda _r: httpx.Response(200, json=payload))
    with httpx.Client(transport=transport, base_url="https://x/api/v1") as client:
        assert fetch_pull_request(client, GITEA, "acme", "shop", 1).from_fork
        payload["head"]["repo"] = {"full_name": "acme/shop"}
        assert not fetch_pull_request(client, GITEA, "acme", "shop", 1).from_fork
