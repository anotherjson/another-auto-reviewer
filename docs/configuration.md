# Configuration

Nothing is required: the built-in defaults review well. Three places add to them, lowest
precedence first:

1. **A config file you pass**: `aar review --config PATH`, or `AAR_CONFIG_FILE=PATH` for
   the service and the action. When neither is set, `/etc/aar/aar.toml` is read if it
   exists. Every key is allowed, plus `[repos."owner/*"]` tables (below).
2. **`aar.toml` at the root of the checkout**, found by the tool. Repository keys only.
3. **`AAR_*` environment variables** (`AAR_MODEL`, `AAR_MAX_TURNS`,
   `AAR_EXCLUDE_PATHS="a/**,*.lock"`, ...). An empty variable counts as unset.

One rule decides trust. A file you pass is used in full: you chose it. A file the tool
finds in the commit under review may only tune noise, because whoever opened the PR
controls it. A key that is not in the tables below, in any source, is an error, so typos
do not fall back to defaults silently.

Templates with every key and its default: [`templates/aar.toml`](../templates/aar.toml)
for the checkout, [`templates/aar-operator.toml`](../templates/aar-operator.toml) for a
file you pass or the service reads.

## Keys

**Operator keys** decide what runs and what it costs. A passed file and the environment
may set them; an `aar.toml` found in the checkout may not.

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

**Repository keys** tune noise and are honoured from every source.

| Key | Default | Meaning |
|---|---|---|
| `severity_threshold` | `low` | Lowest severity posted: `critical`, `high`, `medium`, `low`, `nit` |
| `min_confidence` | `0.5` | Drop findings the model is less sure about |
| `max_inline_findings` | `15` | Extra findings go to the summary |
| `max_diff_bytes` | `200000` | Larger diffs are truncated in the prompt |
| `exclude_paths` | lockfiles, minified, vendored | Globs dropped before review; `dir/**` matches a tree |
| `extra_instructions` | | Appended to the review prompt (project rules, focus areas) |
| `skip_markers` | `[skip review]` ... | In the PR title or body, skips the run |

Server settings are environment variables only: `AAR_STATE_DIR` (queue, mirrors,
worktrees), `AAR_REVIEWS_DIR` (markdown output of the worker), `AAR_WEBHOOK_SECRET` and
`AAR_FORGE_URL` (both required by `aar serve`; see [security.md](security.md)).

## Many repositories from one process

The webhook service and the bare git worker review every repository they are pointed at
with one config file, `/etc/aar/aar.toml` by default. Its `[repos]` tables tune them
differently without a commit to any of them:

```toml
severity_threshold = "medium"            # every repository

[repos."acme/*"]                         # shell glob against owner/name
exclude_paths = ["generated/**"]

[repos."acme/billing"]                   # later tables override earlier ones
severity_threshold = "low"
extra_instructions = "Money is Decimal, never float."
```

The name is `owner/name` on a forge and `local/<directory name>` for a bare git
repository (`aar hook post-receive --owner` changes the owner). Patterns are
case-sensitive and `*` also matches `/`. The file is read on every job, so edits apply to
the next review. In CI each workflow passes its own config, so the tables are rarely
needed there.

## Passing a file from CI

| Setup | How |
|---|---|
| GitHub Actions | The action's `config` input, usually `${{ vars.AAR_CONFIG }}` from an organisation variable; the action writes it to a file for the run. Or `config_path` for a file in the repository |
| GitLab CI | A CI/CD variable `AAR_CONFIG_FILE` of type **File**: GitLab writes the value to a file and puts its path in the variable |
| Forgejo / Gitea Actions | `printf '%s' "$AAR_CONFIG" > aar-operator.toml` in the step, then `AAR_CONFIG_FILE=aar-operator.toml` |
| Container | Mount the file at `/etc/aar/aar.toml` ([`templates/compose.yml`](../templates/compose.yml)) |

A path you pass must exist; the default may be absent.

## Deduplication

Each inline comment carries a hidden fingerprint (file, category, normalised title).
On later pushes a finding is skipped when its fingerprint was already posted, or when
its line range covers an existing bot comment on the same file. An outdated comment
(its line no longer exists) still counts by fingerprint but not by location. Human
comments never suppress a finding.
