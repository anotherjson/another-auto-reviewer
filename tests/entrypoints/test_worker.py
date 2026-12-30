"""Worker settings: which token goes to which forge."""

from __future__ import annotations

from pathlib import Path

from another_auto_reviewer.entrypoints.worker import WorkerSettings


def settings(**env: str) -> WorkerSettings:
    return WorkerSettings(Path("/nonexistent"), env)


def test_token_for_reads_each_forge_spec_in_order():
    assert settings(GITHUB_TOKEN="gh", GH_TOKEN="cli").token_for("github") == "gh"
    assert settings(GH_TOKEN="cli").token_for("github") == "cli"
    assert settings(GITEA_TOKEN="g", FORGEJO_TOKEN="f").token_for("gitea") == "g"
    assert settings(FORGEJO_TOKEN="f").token_for("gitea") == "f"


def test_token_for_gitea_never_reads_the_runner_job_token():
    # Ruling (g): GITHUB_TOKEN is the job token only inside a Gitea or Forgejo Actions
    # runner; a long-running worker must not send a GitHub token to a Gitea host.
    assert settings(GITHUB_TOKEN="gh").token_for("gitea") == ""
    assert settings(GITHUB_TOKEN="gh", GITEA_ACTIONS="true").token_for("gitea") == ""


def test_token_for_local_git_is_empty():
    assert settings(GITHUB_TOKEN="gh", GITEA_TOKEN="g").token_for("git") == ""
