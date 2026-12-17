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
| `model` | `sonnet` | Any `claude --model` value |
| `max_budget_usd` | `2.00` | Per-run cap (client-side estimate) |
| `max_turns` | `12` | Agent turn cap |
| `severity_threshold` | `low` | Lowest severity posted |
| `config_path` | | Path to an `aar.toml` in the repo (repository keys only; see [configuration.md](configuration.md)) |
| `claude_version` | `2.1.351` | npm version of `@anthropic-ai/claude-code`; pinned for reproducibility, set `latest` to float |

## Notes

- Private repositories work; the action fetches the merge base with `github_token`.
- Pin the action to a tag or commit SHA for production.
- Manual run from a terminal against any PR you can read, inside a clone of that
  repository: `GITHUB_TOKEN=$(gh auth token) aar review --sink github --pr owner/repo#12`.
  It fetches and checks out the PR head in that clone, so use a scratch clone.
