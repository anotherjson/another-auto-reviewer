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
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - env:
          CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: aar review --sink auto
```

The runner's `GITHUB_TOKEN` posts the comments. If you do not use the container image,
install `git`, `uv`, `claude` and `aar` in your own image first.

## B. Webhook service (any instance, no Actions needed)

One long-running process receives webhooks, queues a job per push, mirrors the
repository locally, reviews, and posts. A newer push cancels an older queued one.

1. Create an access token for a bot user with repository read and pull request write
   scopes.
2. Run the service. With systemd, copy `templates/aar-webhook.service` and create
   `/etc/aar/env`:

   ```
   AAR_WEBHOOK_SECRET=<random string>
   GITEA_TOKEN=<bot token>
   CLAUDE_CODE_OAUTH_TOKEN=<from claude setup-token>
   AAR_STATE_DIR=/var/lib/aar
   ```

   With containers, use `templates/compose.yml` with the same variables.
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
