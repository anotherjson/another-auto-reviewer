# Gitea, Forgejo, Codeberg

Two ways to run. Both post inline review comments and one summary comment that is
updated on later pushes.

## A. Actions (Forgejo Actions, Gitea Actions, Codeberg)

1. Add the secret `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) under
   **Settings → Actions → Secrets**.
2. Add `.forgejo/workflows/review.yml` (or `.gitea/workflows/review.yml`):

```yaml
name: AI review
on:
  pull_request:
    types: [opened, synchronize, reopened]
jobs:
  review:
    if: github.event.pull_request.head.repo.full_name == github.repository
    runs-on: docker
    container:
      image: ghcr.io/anotherjson/another-auto-reviewer:latest
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4
        with:
          fetch-depth: 0
      - env:
          CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: aar review --sink auto
```

The runner's `GITHUB_TOKEN` posts the comments. An `AAR_CONFIG_TOML` variable, set on the
organisation or repository, carries operator settings such as the model or extra
instructions ([configuration.md](configuration.md)). The image is public on GHCR and is
built from `Dockerfile` by the release workflow on each tag; `:latest` is the newest
release. Build it into your own registry if your runners cannot reach ghcr.io.

## B. Webhook service (any instance, no Actions needed)

One long-running process receives webhooks, queues a job per push, mirrors the
repository locally, reviews, and posts. A newer push cancels an older queued one.

1. Create an access token for a bot user that can read the repository and write pull
   request comments (on Forgejo: `read:repository`, `write:issue`).
2. Install with the server extra for the user that will run it, and run the service.
   With systemd, copy `templates/aar-webhook.service`, set `ExecStart` to where `uv tool
   install` put `aar` (`~/.local/bin/aar` for that user) and create `/etc/aar/env`,
   readable by root only (`install -m 600 -o root -g root /dev/null /etc/aar/env`; systemd
   reads it before dropping privileges, and the service user must not be able to read it):

   ```
   AAR_WEBHOOK_SECRET=<random string>
   AAR_FORGE_URL=https://your.forge.example   # jobs for any other host are refused
   GITEA_TOKEN=<bot token>
   CLAUDE_CODE_OAUTH_TOKEN=<from claude setup-token>
   AAR_STATE_DIR=/var/lib/aar
   AAR_CONFIG_FILE=/etc/aar/aar.toml          # optional: per-repository tuning, see below
   ```

   To tune the reviewer per repository without committing to any of them, copy
   `templates/aar-operator.toml` to `/etc/aar/aar.toml`, readable by the service user, and
   edit its `[repos."owner/name"]` tables ([configuration.md](configuration.md)). Changes
   apply to the next job; no restart needed.

   With containers, use `templates/compose.yml` with the same variables; uncomment its
   two operator-config lines to mount `./aar.toml`.
   By hand: `aar serve --host 127.0.0.1 --port 8787`.
3. Put it behind HTTPS (any reverse proxy) and add a repository or organisation webhook:
   **Settings → Webhooks → Add webhook → Forgejo/Gitea**, URL `https://host/webhook`,
   content type JSON, secret as above, events **Pull request** and
   **Pull request synchronized**.

`GET /healthz` reports queue counts. Logs go to stdout.

## Manual run

Inside a clone of the repository:

```bash
GITHUB_API_URL=https://codeberg.org/api/v1 GITEA_TOKEN=... aar review --sink gitea --pr owner/repo#12
```
