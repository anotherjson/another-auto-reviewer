# Command line

```bash
aar review                             # HEAD against the default branch, markdown to stdout
aar review --base v1.2 --head v1.3     # any commit range
aar review --out review.md             # write to a file
aar review --sink rdjsonl              # reviewdog format
aar review --engine fake               # no model call; exercises the pipeline
aar review --strict                    # exit 1 if the engine or the forge failed
```

`--base` defaults to `origin/HEAD`, then `main`, then `master`; `--head` to `HEAD`.
Credentials: your existing `claude` login, or `CLAUDE_CODE_OAUTH_TOKEN`, or
`ANTHROPIC_API_KEY`.

Exit codes: `0` for every review outcome, including engine and forge failures
(advisory); `1` for those failures only with `--strict`; `2` for bad arguments or
configuration; `3` from `aar work --once` when the queue is empty.

| Command | Purpose |
|---|---|
| `aar review` | Review a range or, with `--sink github`, `gitea` or `auto`, a pull request |
| `aar serve` | Webhook receiver plus worker ([forgejo.md](forgejo.md)) |
| `aar work [--once]` | Process queued jobs ([bare-git.md](bare-git.md)) |
| `aar init --hook <bare repo>` | Install a post-receive hook |
| `aar hook post-receive` | What the hook runs; reads ref updates on stdin |

Configuration is read from `aar.toml` in the repository, the operator file outside it
(`/etc/aar/aar.toml` or `AAR_CONFIG_FILE`, whose `[repos]` tables match the `origin`
remote) and `AAR_*` variables; see [configuration.md](configuration.md).
