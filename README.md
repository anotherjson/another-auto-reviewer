# another-auto-reviewer

Advisory AI code review for pull requests, powered by headless
[Claude Code](https://code.claude.com/docs/en/headless). Works on GitHub, Gitea,
Forgejo, Codeberg, bare git servers, and from your terminal. Runs on a Claude
subscription token or an API key. Never blocks a merge.

## What you get

On every push to a PR, inline comments on the offending lines plus one summary comment
that is updated in place. Findings already posted are not repeated.

> 🟠 **Percentage discount not divided by 100** · high · correctness
>
> The docstring says `pct=15` means 15%, but the code computes `total - total * pct`,
> which for `pct=15` returns a large negative number.
>
> ```suggestion
> return total - total * pct / 100
> ```

| Severity | Location | Finding |
|---|---|---|
| 🟠 high | `pricing.py:13` | Percentage discount not divided by 100 |
| 🟡 medium | `pricing.py:8` | Division by zero when reviews == 0 |

<sub>cost ≈ $0.09 · 2 turns · 3s · advisory, not blocking</sub>

## Pick your setup

| You have | Read | Time |
|---|---|---|
| A GitHub repository | [docs/github.md](docs/github.md) | 5 min |
| Gitea, Forgejo or Codeberg | [docs/forgejo.md](docs/forgejo.md) | 5 min (Actions) or 15 min (webhook service) |
| A bare git server | [docs/bare-git.md](docs/bare-git.md) | 10 min |
| GitLab, Bitbucket, Gerrit | [docs/other-forges.md](docs/other-forges.md) | via reviewdog |
| Just a terminal | [docs/cli.md](docs/cli.md) | 1 min |

Every setup needs one credential: run `claude setup-token` on your machine and store the
result as `CLAUDE_CODE_OAUTH_TOKEN` (subscription billing), or store an
`ANTHROPIC_API_KEY` (API billing). Never set both.

## Install the CLI

```bash
uv tool install git+https://github.com/anotherjson/another-auto-reviewer   # gives `aar`
npm install -g @anthropic-ai/claude-code                                     # gives `claude`
aar review --base main                                                       # review your branch
```

## Tune it

Drop [`templates/aar.toml`](templates/aar.toml) in the repository root to set severity
and confidence thresholds, path excludes and extra review instructions. Model, budget and
tool choices are operator settings and come from the environment: see
[docs/configuration.md](docs/configuration.md). Security notes are in
[docs/security.md](docs/security.md).

## Develop

```bash
uv sync --group dev --extra server
uv run pytest && uv run ruff check .
```
