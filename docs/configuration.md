# Configuration

Four sources, lowest precedence first:

1. built-in defaults;
2. the **operator file**: `/etc/aar/aar.toml`, or the path in `AAR_CONFIG_FILE`;
   top-level keys first, then every `[repos."pattern"]` table that matches the
   repository, in file order;
3. the **repository's own `aar.toml`** at its root (or `--config`), repository keys only;
4. **`AAR_*` environment variables** (`AAR_MODEL`, `AAR_MAX_TURNS`,
   `AAR_EXCLUDE_PATHS="a/**,*.lock"`, ...). An empty variable counts as unset.

Examples with every key and its default: [`templates/aar.toml`](../templates/aar.toml)
(repository file) and [`templates/aar-operator.toml`](../templates/aar-operator.toml)
(operator file).

## Tuning repositories without committing to them

The operator file lives with the reviewer, not in any reviewed repository. It may set
every key, operator keys included, and holds per-repository sections:

```toml
# /etc/aar/aar.toml
severity_threshold = "medium"            # every repository

[repos."acme/*"]                         # shell glob against owner/name
exclude_paths = ["generated/**"]

[repos."acme/billing"]                   # later tables override earlier ones
severity_threshold = "low"
extra_instructions = "Money is Decimal, never float."

[repos."acme/third-party-mirror"]
read_repo_config = false                 # ignore that repository's own aar.toml
```

The file is read on every run, so edits apply to the next review. How it gets there:

| Setup | Operator file |
|---|---|
| Webhook service, bare git worker | `/etc/aar/aar.toml`, readable by the service user (it holds no secrets); nothing to configure |
| Container | Mount it at `/etc/aar/aar.toml` ([`templates/compose.yml`](../templates/compose.yml)) |
| GitHub Actions | The action's `config` input, usually `${{ vars.AAR_CONFIG }}` from an organisation variable; the action writes it to a file for the run |
| GitLab CI | A CI/CD variable named `AAR_CONFIG_FILE` of type **File**: GitLab writes the value to a file and puts its path in the variable |
| Forgejo / Gitea Actions | Write a variable to a file in the step: `printf '%s' "$AAR_CONFIG" > aar-operator.toml` and `AAR_CONFIG_FILE=aar-operator.toml` |
| Terminal | `AAR_CONFIG_FILE=~/.config/aar.toml aar review`; the `[repos]` tables match the `origin` remote |

A path in `AAR_CONFIG_FILE` must exist; the default may be absent.

The repository name matched against `[repos]` patterns is `owner/name` on a forge and
`local/<directory name>` for a bare git repository (`aar hook post-receive --owner` changes
the owner). Patterns are case-sensitive and `*` also matches `/`, so `*` alone is every
repository.

## Two kinds of key

**Operator keys** decide what runs and what it costs. They are honoured from the operator
config and the environment only, never from the `aar.toml` of the commit under review,
because anyone who can open a PR controls that file.

| Key | Default | Meaning |
|---|---|---|
| `model` | `sonnet` | Passed to `claude --model` |
| `auth` | `oauth` | `oauth` drops any API key from the env; `api_key` drops the token; `inherit` leaves both |
| `bare` | `false` | Use `claude --bare` (API key only) |
| `claude_bin` | `claude` | Path to the CLI |
| `max_turns` | `12` | Agent turn cap |
| `max_budget_usd` | `2.0` | Per-run spend cap (client-side estimate) |
| `timeout_seconds` | `600` | Hard timeout for the model run |
| `allowed_tools` | read-only set | Tools the model may use |
| `deny_paths` | `[]` | Extra paths the model's Read, Grep and Glob may not touch, added to the built-in list (`/etc`, `/proc`, `/run`, `/root`, `~/.claude`, `~/.ssh`, `~/.config`, `~/.aws`, dotfile credentials), which always applies. Claude Code rule syntax: `//` = filesystem root, `~/` = home |
| `read_repo_config` | `true` | Whether the repository's own `aar.toml` is read at all |

Server settings are environment variables only: `AAR_STATE_DIR` (queue, mirrors,
worktrees), `AAR_REVIEWS_DIR` (markdown output of the worker), `AAR_WEBHOOK_SECRET` and
`AAR_FORGE_URL` (both required by `aar serve`; see [security.md](security.md)).

**Repository keys** tune noise and are honoured from every source, the repository's
`aar.toml` included.

| Key | Default | Meaning |
|---|---|---|
| `severity_threshold` | `low` | Lowest severity posted: `critical`, `high`, `medium`, `low`, `nit` |
| `min_confidence` | `0.5` | Drop findings the model is less sure about |
| `max_inline_findings` | `15` | Extra findings go to the summary |
| `max_diff_bytes` | `200000` | Larger diffs are truncated in the prompt |
| `exclude_paths` | lockfiles, minified, vendored | Globs dropped before review; `dir/**` matches a tree |
| `extra_instructions` | | Appended to the review prompt (project rules, focus areas) |
| `skip_markers` | `[skip review]` ... | In the PR title or body, skips the run |

Only `aar review` with the `markdown` or `rdjsonl` sink, a developer reviewing their
own checkout, trusts the repository file fully. A forge sink is CI behaviour even from a
terminal. A key that is not in these tables, in any source, is a configuration error, so
typos do not silently fall back to defaults.

## Deduplication

Each inline comment carries a hidden fingerprint (file, category, normalised title).
On later pushes a finding is skipped when its fingerprint was already posted, or when
its line range covers an existing bot comment on the same file. An outdated comment
(its line no longer exists) still counts by fingerprint but not by location. Human
comments never suppress a finding.
