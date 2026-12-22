# Security

**What the model can do.** Read files, search, and run read-only git commands in the
checkout. No edits, no network, no other shell commands. Permission prompts are denied
(`--permission-mode dontAsk --permission-prompts none`).

**What the model can read.** Read, Grep and Glob are denied a built-in list of paths
(`/etc`, `/proc`, `/run`, `/root`, `~/.claude`, `~/.ssh`, `~/.config`, `~/.aws`, `~/.netrc`,
`~/.git-credentials`, `~/.npmrc`, `~/.docker`) plus `CLAUDE_CONFIG_DIR` and, in the worker,
the queue database and the mirrors of other repositories. The built-in list always applies;
`deny_paths` / `AAR_DENY_PATHS` can only add to it (Claude Code syntax: `//` is the
filesystem root, `~/` the home directory). The rules are passed as `--settings` deny rules
on every run. Claude Code's
own refusal to read `/proc` is not relied on. Anything else the service user can read is
reachable by a prompt-injected review, so keep `/etc/aar/env` `root:root 0600` (systemd
reads it before dropping privileges) and give the service user `CLAUDE_CODE_OAUTH_TOKEN`
rather than a `claude login`, which would leave a credentials file in its home.

**What the repository cannot do.** The reviewed commit's `.claude/settings.json` hooks
and `.mcp.json` servers are not loaded (`--setting-sources user --strict-mcp-config`).
Its `aar.toml` cannot change the binary, tools, model, budget or auth mode, and the
operator config can refuse it altogether with `read_repo_config = false`
([configuration.md](configuration.md)). Its `CLAUDE.md` is read, as project context.

**Operator config.** `AAR_CONFIG_FILE` and `AAR_CONFIG_TOML` are trusted as much as the
environment they come from: whoever can edit them already controls the credentials next
to them. The file named by `AAR_CONFIG_FILE` is added to the Read deny rules wherever it
lives, but deny rules do not govern Bash, and the allowed `git diff` can print any file
the service user can read (`git diff --no-index <file> /dev/null`). So the operator
config may be readable by the service user, and it must hold nothing secret: a
prompt-injected review could quote it.

**Untrusted input.** The diff, file contents, commit messages and PR description are
labelled untrusted in the system prompt. Posted bodies are stripped of images and raw
HTML; code suggestions use fences longer than any backtick run they contain.

**Forks.** GitHub and Gitea workflows run only for same-repository PRs. A PR whose head
repository is unknown (deleted fork) is treated as a fork. `pull_request_target` is not
used.

**Credentials.** Forge tokens reach git through `GIT_ASKPASS` and the environment, never
a command line. Git errors are reported with stderr only. The model process gets only the
Anthropic credential: `GITHUB_TOKEN`, `GH_TOKEN`, `GITEA_TOKEN`, `FORGEJO_TOKEN`,
`AAR_WEBHOOK_SECRET` and `AAR_GIT_TOKEN` are removed from its environment. With the default
`auth = oauth` any `ANTHROPIC_API_KEY` in the environment is dropped; with
`auth = inherit` the key silently outranks the token.

**Webhook.** Payloads are accepted only with a valid HMAC-SHA256 signature, and the
receiver refuses to start without `AAR_FORGE_URL`. A job is queued only when its clone URL
and API URL are on that host over HTTPS (HTTP only when the forge URL itself is HTTP);
anything else gets a 403, and the worker applies the same check before cloning. Without
this, anyone who can read the webhook secret, which repository admins can on Gitea and
Forgejo, could sign a payload that sends the bot's forge token to their own host.

**Blast radius.** The job token needs only `contents: read` and `pull-requests: write`.
Reviews are `COMMENT` reviews, never approvals, and the job exits 0 regardless of
findings, so the reviewer cannot gate or unblock a merge.
