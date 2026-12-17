# Runtime image: git + uv + Claude Code CLI + aar, running as a non-root user.
FROM node:24-bookworm-slim AS base
ARG CLAUDE_CODE_VERSION=latest
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates curl \
 && rm -rf /var/lib/apt/lists/* \
 && npm install --global --no-fund --no-audit "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}"
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

RUN useradd --create-home --uid 1000 --shell /bin/bash aar 2>/dev/null || true
WORKDIR /opt/aar
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --extra server \
 && ln -s /opt/aar/.venv/bin/aar /usr/local/bin/aar \
 && mkdir -p /state && chown -R aar:aar /opt/aar /state

USER aar
ENV AAR_STATE_DIR=/state HOME=/home/aar
# No ENTRYPOINT: CI runners (GitLab, Forgejo) start the container with their own shell.
CMD ["aar", "--help"]
