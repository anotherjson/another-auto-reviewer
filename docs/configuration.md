# Configuration

Precedence: defaults < `aar.toml` in the repository root < `AAR_*` environment variables
(`AAR_MODEL`, `AAR_MAX_TURNS`, `AAR_EXCLUDE_PATHS="a/**,*.lock"`, ...).
A full example with defaults is in [`templates/aar.toml`](../templates/aar.toml).

## Two kinds of setting

**Operator settings** decide what runs and what it costs. In CI and on servers they come
only from the environment or an explicit `--config` path, never from the `aar.toml` of
the commit under review, because anyone who can open a PR controls that file.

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

Server settings are environment variables only: `AAR_STATE_DIR` (queue, mirrors,
worktrees), `AAR_REVIEWS_DIR` (markdown output of the worker), `AAR_WEBHOOK_SECRET` and
`AAR_FORGE_URL` (both required by `aar serve`; see [security.md](security.md)).

**Repository settings** tune noise and are honoured from the repository's `aar.toml`.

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
own checkout, trusts the file fully. A forge sink is CI behaviour even from a terminal.

## Deduplication

Each inline comment carries a hidden fingerprint (file, category, normalised title).
On later pushes a finding is skipped when its fingerprint was already posted, or when
its line range covers an existing bot comment on the same file. An outdated comment
(its line no longer exists) still counts by fingerprint but not by location. Human
comments never suppress a finding.
