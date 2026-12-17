# Command line

```bash
aar review --base main                 # review HEAD against main, markdown to stdout
aar review --base v1.2 --head v1.3     # any commit range
aar review --out review.md             # write to a file
aar review --sink rdjsonl              # reviewdog format
aar review --engine fake               # no model call; exercises the pipeline
```

`aar review` needs `git` and `claude` on `PATH`. Credentials: your existing `claude`
login, or `CLAUDE_CODE_OAUTH_TOKEN`, or `ANTHROPIC_API_KEY`.

Exit codes: `0` always for review outcomes, including engine failures (advisory);
`2` for bad arguments or configuration; `1` only with `--strict` when the engine failed.

| Command | Purpose |
|---|---|
| `aar review` | Review a range or, with `--sink github|gitea|auto`, a pull request |
| `aar serve` | Webhook receiver plus worker ([forgejo.md](forgejo.md)) |
| `aar work [--once]` | Process queued jobs ([bare-git.md](bare-git.md)) |
| `aar init --hook <bare repo>` | Install a post-receive hook |
| `aar hook post-receive` | What the hook runs; reads ref updates on stdin |

Configuration is read from `aar.toml` in the repository and `AAR_*` variables; see
[configuration.md](configuration.md).
