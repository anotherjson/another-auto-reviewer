"""Configuration: repo-level aar.toml merged with AAR_* environment overrides."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from .model import Frozen, Severity

CONFIG_FILENAMES = ("aar.toml", ".aar.toml")
ENV_PREFIX = "AAR_"

DEFAULT_EXCLUDES = (
    "*.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "uv.lock",
    "Cargo.lock",
    "poetry.lock",
    "*.min.js",
    "*.min.css",
    "*.map",
    "*.snap",
    "*.svg",
    "dist/**",
    "build/**",
    "vendor/**",
    "node_modules/**",
)

DEFAULT_ALLOWED_TOOLS = (
    "Read",
    "Grep",
    "Glob",
    "Bash(git diff *)",
    "Bash(git log *)",
    "Bash(git show *)",
    "Bash(git blame *)",
)

# Claude Code permission-rule path patterns the model may never Read. The review runs as the
# service user, so without these a prompt-injected PR could have the model read the operator's
# credentials (e.g. /etc/aar/env, ~/.claude/) and post them back to the PR. Always applied;
# `deny_paths` only adds to this list, so no configuration can drop it. Pattern syntax:
# `//` anchors at the filesystem root and `~/` at the home directory. A single leading `/`
# is NOT absolute (it is relative to the settings source), so never use it here.
DEFAULT_DENY_PATHS = (
    "//etc/**",
    "//proc/**",
    "//run/**",
    "//root/**",
    "~/.claude/**",
    "~/.ssh/**",
    "~/.config/**",
    "~/.aws/**",
    "~/.netrc",
    "~/.git-credentials",
    "~/.npmrc",
    "~/.docker/**",
)


class Config(Frozen):
    model: str = "sonnet"
    auth: Literal["oauth", "api_key", "inherit"] = "oauth"
    bare: bool = False
    claude_bin: str = "claude"
    max_turns: int = Field(default=12, ge=1)
    max_budget_usd: float = Field(default=2.0, gt=0)
    timeout_seconds: int = Field(default=600, ge=30)
    severity_threshold: Severity = "low"
    min_confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    max_inline_findings: int = Field(default=15, ge=0)
    max_diff_bytes: int = Field(default=200_000, ge=1_000)
    exclude_paths: tuple[str, ...] = DEFAULT_EXCLUDES
    allowed_tools: tuple[str, ...] = DEFAULT_ALLOWED_TOOLS
    deny_paths: tuple[str, ...] = ()  # added to DEFAULT_DENY_PATHS, never replacing it
    extra_instructions: str = ""
    skip_markers: tuple[str, ...] = ("[skip review]", "[no review]", "[skip aar]")


def _coerce(field: str, raw: str) -> Any:
    """Turn an environment string into the type the Config field expects."""
    annotation = Config.model_fields[field].annotation
    if annotation is bool:
        return raw.strip().lower() in {"1", "true", "yes", "on"}
    if annotation is int:
        return int(raw)
    if annotation is float:
        return float(raw)
    if annotation == tuple[str, ...]:
        return tuple(part.strip() for part in raw.split(",") if part.strip())
    return raw


def env_overrides(env: Mapping[str, str]) -> dict[str, Any]:
    """Pure: AAR_MAX_TURNS=5 -> {'max_turns': 5}. Unknown keys are ignored."""
    pairs = (
        (key[len(ENV_PREFIX) :].lower(), value)
        for key, value in env.items()
        if key.startswith(ENV_PREFIX)
    )
    return {field: _coerce(field, value) for field, value in pairs if field in Config.model_fields}


def parse_toml(text: str) -> dict[str, Any]:
    data = tomllib.loads(text)
    return {k: tuple(v) if isinstance(v, list) else v for k, v in data.items()}


# Fields that decide what gets executed or how much it may cost. They are honoured only
# from the operator's environment or an explicit --config path, never from an aar.toml
# inside the commit under review, which anyone who can open a PR controls.
OPERATOR_ONLY_FIELDS = frozenset(
    {
        "claude_bin",
        "allowed_tools",
        "deny_paths",
        "bare",
        "auth",
        "model",
        "max_turns",
        "max_budget_usd",
        "timeout_seconds",
    }
)


def untrusted_file_values(values: Mapping[str, Any]) -> dict[str, Any]:
    """Pure: drop operator-only keys from a repo-supplied config."""
    return {k: v for k, v in values.items() if k not in OPERATOR_ONLY_FIELDS}


def find_config_file(repo_dir: Path) -> Path | None:
    return next((p for p in (repo_dir / n for n in CONFIG_FILENAMES) if p.is_file()), None)


def load_config(
    repo_dir: Path,
    env: Mapping[str, str],
    explicit_path: Path | None = None,
    *,
    trust_file: bool = False,
) -> Config:
    """Merge defaults < aar.toml < environment. `trust_file` says whether the config
    file (explicit or found in the repository) may set operator-only keys. It is True
    only when a developer reviews their own checkout; in CI the file lives in the commit
    under review, whoever supplied its path, so its operator-only keys are ignored."""
    path = explicit_path or find_config_file(repo_dir)
    found = parse_toml(path.read_text()) if path else {}
    file_values = found if trust_file else untrusted_file_values(found)
    return Config(**{**file_values, **env_overrides(env)})
