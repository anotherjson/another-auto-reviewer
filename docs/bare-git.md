# Bare git server

For repositories served by plain `git` over SSH, with no web UI. Each push queues a
review of the pushed branch; results are attached to the commit as a git note and saved
as markdown.

## Setup (on the server)

```bash
# 1. install the CLI for the user that owns the repositories (e.g. `git`); see README
npm install -g @anthropic-ai/claude-code
uv tool install 'another-auto-reviewer @ git+https://github.com/anotherjson/another-auto-reviewer'

# 2. install the hook into each bare repository
export AAR_STATE_DIR=/var/lib/aar
aar init --hook /srv/git/project.git

# 3. run the worker (templates/aar-worker.service for systemd)
export CLAUDE_CODE_OAUTH_TOKEN=...     # from `claude setup-token`
export AAR_REVIEWS_DIR=/var/lib/aar/reviews
export AAR_CONFIG_FILE=/etc/aar/aar.toml   # optional: tuning per repository, see below
aar work
```

Repositories without a web UI rarely carry an `aar.toml`; tune them from the worker side
instead. Copy `templates/aar-operator.toml` to `/etc/aar/aar.toml` and add a table per
repository, named `local/<directory name without .git>` (or `<--owner>/<name>` if the hook
was installed with `--owner`). See [configuration.md](configuration.md).

The hook only writes a row to `$AAR_STATE_DIR/queue.sqlite` and returns, so pushes are
never slowed down. The worker processes the queue in order; a newer push to the same
branch supersedes an older queued one.

## Reading reviews

```bash
git fetch origin refs/notes/review:refs/notes/review
git log --notes=review          # review text under each reviewed commit
```

or open `$AAR_REVIEWS_DIR/local/<repo>/<first 12 chars of sha>.md`.

## What is compared

| Push | Base of the diff |
|---|---|
| Existing branch | The previous tip of that branch |
| New branch | Merge base with the default branch |
| New branch already merged, or first push of the default branch | Parent commit |
| First commit of the repository | Empty tree (everything is reviewed once) |

Each review is a fresh, stateless `claude -p` run in a temporary worktree.
