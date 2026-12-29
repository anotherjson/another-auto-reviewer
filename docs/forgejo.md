# Gitea, Forgejo, Codeberg

Two ways to run. Both post inline review comments and one summary comment that is
updated on later pushes.

## A. Actions (Forgejo Actions, Gitea Actions, Codeberg)

1. Add the secret `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) under
   **Settings → Actions → Secrets**.
2. Copy [`templates/forgejo-review.yml`](../templates/forgejo-review.yml) to
   `.forgejo/workflows/review.yml` (or `.gitea/workflows/review.yml`). It runs in the
   published container image on same-repository pull requests only (fork and draft PRs
   are skipped, as are pushes by `[bot]` actors; a draft marked ready is reviewed on forge
   versions that emit `ready_for_review`, otherwise on its next push) and checks out with
   `fetch-depth: 0`, which `aar` needs there to find the merge base.

The runner's `GITHUB_TOKEN` posts the comments. The image is public on GHCR and is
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
