# another-auto-reviewer

Advisory AI code review you can drop into any repository. One core, several
front doors:

| Where your code lives | Trigger | Where findings go |
|---|---|---|
| GitHub | Actions workflow (`pull_request`) | inline review comments + one summary comment |
| Gitea / Forgejo / Codeberg | Actions workflow or webhook service | inline review comments + summary |
| Bare git server | `post-receive` hook | git notes, markdown files, outbound webhook |
| Anywhere | `aar review` in a terminal | markdown on stdout, or rdjsonl for reviewdog |

The engine is headless [Claude Code](https://code.claude.com/docs/en/headless) (`claude -p`),
so reviews are repo-aware (Claude can read surrounding code and follow your `CLAUDE.md`)
and can run on a Claude subscription via a long-lived token from `claude setup-token`.

Reviews are **advisory**: the job exits 0 whether or not it finds anything, and inline
comments are plain `COMMENT` reviews, never approvals or change requests.

## Quick start (local)

```bash
uvx --from git+https://github.com/anotherjson/another-auto-reviewer aar review --base main
```

Requires `git` and the `claude` CLI on `PATH`, logged in or with
`CLAUDE_CODE_OAUTH_TOKEN` / `ANTHROPIC_API_KEY` set.

## GitHub Actions

1. Run `claude setup-token` locally and save the token as the repository secret
   `CLAUDE_CODE_OAUTH_TOKEN` (or save an `ANTHROPIC_API_KEY`).
2. Copy `templates/github-review.yml` to `.github/workflows/review.yml`.
3. Optionally copy `templates/aar.toml` to the repository root and tune it.

The workflow runs only for same-repository pull requests. Fork PRs receive no secrets on
GitHub and are skipped on purpose.

## Gitea, Forgejo, Codeberg

Two ways to run, same result (inline review comments plus an editable summary):

- **Actions** (`.forgejo/workflows/` or `.gitea/workflows/`): copy
  `templates/forgejo-review.yml`. The runner's `GITHUB_TOKEN` posts the comments.
- **Webhook service** for instances without Actions: run `aar serve` (see
  `templates/aar-webhook.service` or `templates/compose.yml`) with `AAR_WEBHOOK_SECRET`,
  `GITEA_TOKEN` and your Claude credentials, then add a repository webhook for
  `pull_request` and `pull_request_sync` events pointing at `/webhook`. The service
  verifies the HMAC, queues one job per push (a newer push supersedes an older queued
  one), fetches the repository into a local mirror, reviews, and posts.

Manual run against any PR: `GITHUB_API_URL=https://codeberg.org/api/v1 GITEA_TOKEN=... aar review --sink gitea --pr owner/repo#12`.

## Bare git server (no forge)

```bash
AAR_STATE_DIR=/var/lib/aar aar init --hook /srv/git/project.git   # installs hooks/post-receive
AAR_STATE_DIR=/var/lib/aar AAR_REVIEWS_DIR=/var/lib/aar/reviews aar work   # long-running worker
```

Each push queues a review of the pushed branch (new branches are compared with the
default branch). The worker attaches the review to the commit as a git note on
`refs/notes/review` and writes a markdown file per commit. Readers run:

```bash
git fetch origin refs/notes/review:refs/notes/review && git log --notes=review
```

There is no persistent model session: every push is a fresh `claude -p` run against a
temporary worktree, which keeps the hook stateless and the worker restartable.

## GitLab and other forges

`aar review --sink rdjsonl` emits [reviewdog](https://github.com/reviewdog/reviewdog)
diagnostics, so reviewdog's reporters cover GitLab, Bitbucket and Gerrit. See
`templates/gitlab-ci.yml`.

## Configuration

`aar.toml` at the repository root, overridden by `AAR_*` environment variables
(`AAR_MODEL`, `AAR_MAX_TURNS`, `AAR_SEVERITY_THRESHOLD`, ...). See `templates/aar.toml`.

When the commit under review is not yours (a PR in CI, a push to a hooked server), its
`aar.toml` may only tune filters: `severity_threshold`, `min_confidence`,
`max_inline_findings`, `max_diff_bytes`, `exclude_paths`, `extra_instructions`,
`skip_markers`. The binary, tools, model, budget, turn cap, timeout and auth mode come
only from the operator's environment or an explicit `--config` path, so a pull request
cannot make the reviewer run something else or spend more.

## How a review runs

1. A trigger resolves the base and head commits (for PRs, the merge base to the head).
2. Excluded paths (lockfiles, minified assets, vendored code) are dropped from the diff.
3. `claude -p` runs in the checkout with read-only tools, a strict JSON schema for
   findings, a turn cap and a dollar cap. The repository's own hooks and MCP servers are
   not loaded (`--setting-sources user --strict-mcp-config`).
4. Policy filters by severity and confidence, removes findings already posted (stable
   fingerprints embedded in each comment), and routes findings outside the diff to the
   summary.
5. A sink posts the result.

## Security model

- Review tools are read-only: `Read`, `Grep`, `Glob` and read-only `git` subcommands.
- The PR description, diff and file contents are passed to the model as untrusted data;
  the system prompt says so explicitly.
- Posted bodies are stripped of images and raw HTML.
- Never put an API key and the OAuth token in the same environment: the key wins.
- Forge tokens reach git through `GIT_ASKPASS` and the environment, never a command
  line, and git failures are reported with stderr only.
- A pull request whose head repository is unknown (a deleted fork) is treated as a fork.

## Cost and noise controls

- `max_turns`, `max_budget_usd` and `timeout_seconds` cap each run.
- `max_diff_bytes` truncates huge diffs; `exclude_paths` drops lockfiles and generated
  code before the model sees them.
- `severity_threshold`, `min_confidence` and `max_inline_findings` decide what is posted.
- `[skip review]` in a PR title or body skips the run.
- Findings carry a stable fingerprint, so re-runs on new commits do not repeat comments.

## Development

```bash
uv sync --group dev
uv run pytest
uv run ruff check . && uv run ruff format --check .
```
