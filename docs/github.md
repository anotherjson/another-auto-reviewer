# GitHub

Reviews same-repository pull requests with a GitHub Actions workflow. Fork PRs are
skipped on purpose: GitHub gives them no secrets.

## Setup

1. On your machine run `claude setup-token` and copy the token it prints.
2. In the repository: **Settings → Secrets and variables → Actions → New repository
   secret**, name `CLAUDE_CODE_OAUTH_TOKEN`. (Or `ANTHROPIC_API_KEY` to bill the API.)
3. Add `.github/workflows/review.yml`:

```yaml
name: AI review
on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]
permissions: {}
concurrency:
  group: aar-${{ github.event.pull_request.number }}
  cancel-in-progress: true
jobs:
  review:
    if: github.event.pull_request.head.repo.full_name == github.repository && !github.event.pull_request.draft
    runs-on: ubuntu-latest
    timeout-minutes: 15
    permissions:
      contents: read
      pull-requests: write
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4
        with:
          persist-credentials: false
      - uses: anotherjson/another-auto-reviewer@main
        with:
          claude_code_oauth_token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

Open a pull request. The first review appears as a `COMMENT` review with inline comments
and one summary comment; later pushes update the summary and add only new findings.

## Action inputs

| Input | Default | Purpose |
|---|---|---|
| `claude_code_oauth_token` | | Subscription token from `claude setup-token` |
| `anthropic_api_key` | | API key instead of the token |
| `github_token` | `${{ github.token }}` | Posts comments; needs `pull-requests: write` |
| `model` | unset | Any `claude --model` value; unset, `config` or the built-in `sonnet` decides |
| `max_budget_usd` | unset | Per-run cap (client-side estimate); built-in `2.00` |
| `max_turns` | unset | Agent turn cap; built-in `12` |
| `severity_threshold` | unset | Lowest severity posted; built-in `low` |
| `config` | | Operator config as TOML text, written to a file for the run; every key plus `[repos."owner/*"]` tables (see [configuration.md](configuration.md)) |
| `config_path` | | Path to the repository's own `aar.toml` when it is not at the root (repository keys only) |
| `claude_version` | `latest` | npm version of `@anthropic-ai/claude-code`; pin one if a release breaks you |

## Tuning every repository from one place

Put the operator config in an organisation variable (**Organization settings → Secrets
and variables → Actions → Variables**, name `AAR_CONFIG`) and pass it from the workflow:

```yaml
      - uses: anotherjson/another-auto-reviewer@main
        with:
          claude_code_oauth_token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
          config: ${{ vars.AAR_CONFIG }}
```

```toml
severity_threshold = "medium"

[repos."acme/billing"]
severity_threshold = "low"
extra_instructions = "Money is Decimal, never float."
```

Editing the variable retunes every repository on its next review; no commit is needed. A
repository's own `aar.toml` still applies on top for repository keys unless the config
sets `read_repo_config = false` for it. Explicit action inputs (`model`, ...) win over the
config.

## Notes

- Private repositories work; the action fetches the merge base with `github_token`.
- Pin the action to a tag or commit SHA for production.
- Manual run from a terminal against any PR you can read, inside a clone of that
  repository: `GITHUB_TOKEN=$(gh auth token) aar review --sink github --pr owner/repo#12`.
  It fetches and checks out the PR head in that clone, so use a scratch clone.
