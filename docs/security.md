# Security

**What the model can do.** Read files, search, and run read-only git commands in the
checkout. No edits, no network, no other shell commands. Permission prompts are denied
(`--permission-mode dontAsk --permission-prompts none`).

**What the repository cannot do.** The reviewed commit's `.claude/settings.json` hooks
and `.mcp.json` servers are not loaded (`--setting-sources user --strict-mcp-config`).
Its `aar.toml` cannot change the binary, tools, model, budget or auth mode
([configuration.md](configuration.md)). Its `CLAUDE.md` is read, as project context.

**Untrusted input.** The diff, file contents, commit messages and PR description are
labelled untrusted in the system prompt. Posted bodies are stripped of images and raw
HTML; code suggestions use fences longer than any backtick run they contain.

**Forks.** GitHub and Gitea workflows run only for same-repository PRs. A PR whose head
repository is unknown (deleted fork) is treated as a fork. `pull_request_target` is not
used.

**Credentials.** Forge tokens reach git through `GIT_ASKPASS` and the environment, never
a command line. Git errors are reported with stderr only. With the default
`auth = oauth` any `ANTHROPIC_API_KEY` in the environment is dropped; with
`auth = inherit` the key silently outranks the token.

**Blast radius.** The job token needs only `contents: read` and `pull-requests: write`.
Reviews are `COMMENT` reviews, never approvals, and the job exits 0 regardless of
findings, so the reviewer cannot gate or unblock a merge.
