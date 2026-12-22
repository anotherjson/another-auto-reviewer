# GitLab, Bitbucket, Gerrit

`aar` emits [reviewdog](https://github.com/reviewdog/reviewdog) diagnostics, and
reviewdog posts them to forges `aar` has no native sink for.

```bash
aar review --base "$BASE" --head "$HEAD" --sink rdjsonl --out review.rdjsonl
reviewdog -f=rdjsonl -reporter=gitlab-mr-discussion -filter-mode=added < review.rdjsonl
```

Reporters: `gitlab-mr-discussion`, `bitbucket-code-report`, `gerrit-change-review`.
Each needs its own token variable; see reviewdog's README.

A complete GitLab CI job is in `templates/gitlab-ci.yml`. It needs
`CLAUDE_CODE_OAUTH_TOKEN` (or `ANTHROPIC_API_KEY`) and `REVIEWDOG_GITLAB_API_TOKEN`
as CI/CD variables. For operator settings, add a variable `AAR_CONFIG_FILE` of type
**File** holding the TOML ([configuration.md](configuration.md)).
