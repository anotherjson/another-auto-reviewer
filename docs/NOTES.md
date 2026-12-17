# Verified facts and spike notes

## Headless Claude Code (CLI 2.1.351)

- `claude -p --output-format json --json-schema <schema>` returns `structured_output`
  validated against the schema. pydantic's `model_json_schema()` output (with `$defs`)
  is accepted as-is.
- `--setting-sources user --strict-mcp-config` on a non-bare run: a `SessionStart` hook
  planted in the checked-out repo's `.claude/settings.json` did **not** run, and the
  repo's `.mcp.json` server was not connected. CLAUDE.md in the repo is still read.
- `--bare` would also work but ignores `CLAUDE_CODE_OAUTH_TOKEN`; keep it as the
  `bare = true` + `auth = "api_key"` option only.
- `--settings '{"permissions":{"deny":["Read(//path/**)", ...]}}'` (inline JSON) is honoured
  together with `--setting-sources user --strict-mcp-config`: verified 2026-12-17 that Read
  of a file under a denied `//` path and under `~/.claude/**` is refused while a Read inside
  the checkout succeeds. The Read tool otherwise reads any file the user can read, anywhere
  on disk; the CLI's own refusal of `/proc/*` is a built-in guard, not a permission rule.
- Pass the prompt on stdin (or `< /dev/null`): without stdin the CLI waits 3 s for
  piped input and warns.
- A nested run from inside Claude Code needs `CLAUDECODE` and `CLAUDE_CODE_ENTRYPOINT`
  removed from the environment; the engine does this unconditionally.
- Sample cost on the spike diff (two small bugs): Sonnet, 2 turns, 4 to 8 s wall,
  about $0.13 estimated (`total_cost_usd`, a client-side estimate; a subscription token
  is not billed per token).

## Gitea / Forgejo API (from codeberg.org and gitea.com swagger, confirmed live on
Forgejo 17.0.3)

- `POST /repos/{o}/{r}/pulls/{n}/reviews` with
  `{commit_id, event: "COMMENT", body, comments: [{path, body, new_position|old_position}]}`.
  `new_position` / `old_position` are **file line numbers** (Go field `NewLineNum`),
  not diff positions. Forgejo adds `extra_lines_count` for multi-line comments; Gitea
  ignores the field.
- Listing existing inline comments: `GET .../pulls/{n}/reviews` then
  `GET .../pulls/{n}/reviews/{id}/comments` per review.
- Summary comment: `POST /repos/{o}/{r}/issues/{n}/comments`, update with
  `PATCH /repos/{o}/{r}/issues/comments/{id}`.
- Webhook: `X-Forgejo-Event` / `X-Gitea-Event` (`pull_request`),
  `X-Forgejo-Event-Type` (`pull_request_sync` on new commits), hex HMAC-SHA256 of the
  raw body in `X-Forgejo-Signature` / `X-Gitea-Signature`. Action for new commits is
  `synchronized`.
- A local webhook target needs `[webhook] ALLOWED_HOST_LIST = loopback,private`.

## GitHub

- `pull_request_target` is blocked by default in public repositories since 2026-12-02.
  Templates use `pull_request` and a same-repo guard.
- Review API: `POST /repos/{o}/{r}/pulls/{n}/reviews` with `comments[].line`,
  `side` (`RIGHT`/`LEFT`), optional `start_line`/`start_side`. Lines outside the diff
  return 422; the sink retries comment by comment and moves failures to the summary.
- Merge base without full history: `GET /repos/{o}/{r}/compare/{base}...{head}` returns
  `merge_base_commit.sha`; fetch that sha and the head with `--depth=1`.
- Verified live on 2026-12-17 against anotherjson/another-auto-reviewer PR #1 with the
  composite action and a subscription OAuth token: inline comments at the right lines,
  summary edited in place across three pushes, fingerprint and location dedup both
  exercised (a reworded title is caught by the location rule). Each run took about 3 s
  of model time and about $0.09 estimated.

## Bare git server

- `post-receive` receives `old new ref` lines on stdin; the hook enqueues and exits.
- The worker keeps a `--mirror` clone per repo. A mirror remote refuses explicit
  refspec pushes (`--mirror can't be combined with refspecs`), so notes are pushed by
  URL: `git push <url> refs/notes/review:refs/notes/review`.
- Clones read reviews with `git fetch origin refs/notes/review:refs/notes/review` then
  `git log --notes=review`.

## Local Forgejo end-to-end recipe (no container needed)

1. Download the `forgejo-<ver>-linux-amd64` binary and `.sha256` from
   `https://codeberg.org/forgejo/forgejo/releases`, verify, `chmod +x`.
2. Write an `app.ini` with sqlite, `HTTP_PORT = 3999`, `INSTALL_LOCK = true`,
   `[webhook] ALLOWED_HOST_LIST = loopback,private`; run `forgejo --config app.ini web`.
3. `forgejo admin user create --admin --username aar --password ... --email ...`
   then `forgejo admin user generate-access-token --username aar --scopes all --raw`.
4. Create a repo via `POST /api/v1/user/repos`, push `main` and a feature branch over
   HTTP with the token, open a PR via `POST /repos/aar/<repo>/pulls`, add a webhook via
   `POST /repos/aar/<repo>/hooks` with `events: ["pull_request", "pull_request_sync"]`
   and `config.url = http://127.0.0.1:8787/webhook`.
5. `AAR_WEBHOOK_SECRET=... AAR_FORGE_URL=http://127.0.0.1:3999 GITEA_TOKEN=... AAR_STATE_DIR=... aar serve --engine fake`
   (`AAR_FORGE_URL` is required; an `http://` forge URL permits `http://` clone URLs).
6. Push to the PR branch; `GET /healthz` shows the job; the PR shows a review and a
   summary comment. Verified 2026-12-16 with Forgejo 17.0.3 and both engines.
