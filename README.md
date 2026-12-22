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

<sub>cost ≈ $0.090 · 2 turns · 3s · 86d954642f53 · advisory, not blocking</sub>

## Pick your setup

| You have | Read | Time |
|---|---|---|
| A GitHub repository | [docs/github.md](docs/github.md) | 5 min |
| Gitea, Forgejo or Codeberg | [docs/forgejo.md](docs/forgejo.md) | 5 min (Actions) or 15 min (webhook service) |
| A bare git server | [docs/bare-git.md](docs/bare-git.md) | 10 min |
| GitLab, Bitbucket, Gerrit | [docs/other-forges.md](docs/other-forges.md) | via reviewdog |
| Just a terminal | [docs/cli.md](docs/cli.md) | 1 min |

## Install

Prerequisites: `git`, [`uv`](https://docs.astral.sh/uv/), Node.js (for the `claude` CLI).

```bash
npm install -g @anthropic-ai/claude-code                                      # the `claude` CLI
uv tool install 'another-auto-reviewer[server] @ git+https://github.com/anotherjson/another-auto-reviewer'
aar review --base main                                                        # review your branch
```

## One credential, every setup

Run `claude setup-token` once and store the result as `CLAUDE_CODE_OAUTH_TOKEN`
(subscription billing), or store an `ANTHROPIC_API_KEY` (API billing). The setup pages
say where it goes. Do not set both.

## Tune it

Two places, pick either or both:

- **In the repository**: drop [`templates/aar.toml`](templates/aar.toml) at its root to set
  severity and confidence thresholds, path excludes and extra review instructions.
- **With the reviewer, without touching any repository**: an operator config
  ([`templates/aar-operator.toml`](templates/aar-operator.toml)) named by
  `AAR_CONFIG_FILE`, or passed inline through `AAR_CONFIG_TOML` or the action's `config`
  input. It may set everything, model, budget and tools included, and has
  `[repos."owner/*"]` sections for per-repository tuning.

Details and precedence in [docs/configuration.md](docs/configuration.md). Security notes
are in [docs/security.md](docs/security.md).

## Develop

```bash
uv sync --group dev --extra server
uv run pytest && uv run ruff check .
```
