# Runtime image: git + uv + Claude Code CLI + aar, running as a non-root user.
# node:24-bookworm-slim, pinned by digest (Dependabot bumps it).
FROM node:26-bookworm-slim@sha256:4a5807762790d6e489c993634938788d597859e636be4c5219f4f3690119ba2f AS base
ARG CLAUDE_CODE_VERSION=2.1.351
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates curl \
 && rm -rf /var/lib/apt/lists/* \
 && npm install --global --no-fund --no-audit "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}"
# uv 0.13.17, pinned by digest.
COPY --from=ghcr.io/astral-sh/uv:0.13.17@sha256:8378047194bd6f361220fb1a9af9cebb3f348ae967f2c7d5997d47fc3dd64fe9 /uv /uvx /usr/local/bin/

# The node image ships user `node` at uid 1000; replace it so `aar` owns that uid.
RUN userdel -r node && useradd --create-home --uid 1000 --shell /bin/bash aar
WORKDIR /opt/aar
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
# The slim image has no system Python, so uv downloads one. Keep it out of /root (0700)
# so the non-root `aar` user can execute the interpreter the venv points at.
ENV UV_PYTHON_INSTALL_DIR=/opt/uv/python
RUN uv sync --frozen --no-dev --extra server \
 && ln -s /opt/aar/.venv/bin/aar /usr/local/bin/aar \
 && mkdir -p /state && chown -R aar:aar /opt/aar /state

USER aar
ENV AAR_STATE_DIR=/state HOME=/home/aar
# No ENTRYPOINT: CI runners (GitLab, Forgejo) start the container with their own shell.
CMD ["aar", "--help"]
