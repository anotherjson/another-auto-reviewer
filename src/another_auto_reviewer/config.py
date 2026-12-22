"""Configuration, merged from four sources (lowest precedence first):

1. built-in defaults;
2. the operator config: a TOML file named by AAR_CONFIG_FILE and/or inline TOML in
   AAR_CONFIG_TOML, both outside the repository, with optional `[repos."owner/name"]`
   tables for per-repository tuning;
3. the repository's own aar.toml (repository keys only, unless the file is trusted);
4. AAR_* environment variables.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping, Sequence
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, ValidationError

from .model import Frozen, Severity

CONFIG_FILENAMES = ("aar.toml", ".aar.toml")
ENV_PREFIX = "AAR_"
OPERATOR_FILE_VAR = "AAR_CONFIG_FILE"
OPERATOR_TOML_VAR = "AAR_CONFIG_TOML"
REPOS_TABLE = "repos"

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


class ConfigError(ValueError):
    """A configuration source could not be read, parsed or validated."""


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
    read_repo_config: bool = True  # honour the reviewed repository's own aar.toml at all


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


def _coerce_env(field: str, raw: str) -> Any:
    try:
        return _coerce(field, raw)
    except ValueError as exc:
        raise ConfigError(f"{ENV_PREFIX}{field.upper()}={raw!r}: {exc}") from exc


def env_overrides(env: Mapping[str, str]) -> dict[str, Any]:
    """Pure: AAR_MAX_TURNS=5 -> {'max_turns': 5}. Unknown keys are ignored, and so is an
    empty value, so a CI input left blank falls through to the config files. A value that
    does not parse raises ConfigError."""
    pairs = (
        (key[len(ENV_PREFIX) :].lower(), value)
        for key, value in env.items()
        if key.startswith(ENV_PREFIX)
    )
    return {
        field: _coerce_env(field, value)
        for field, value in pairs
        if field in Config.model_fields and value.strip()
    }


def _tuples(values: Mapping[str, Any]) -> dict[str, Any]:
    return {k: tuple(v) if isinstance(v, list) else v for k, v in values.items()}


def parse_toml(text: str) -> dict[str, Any]:
    return _tuples(tomllib.loads(text))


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
        "read_repo_config",
    }
)


def untrusted_file_values(values: Mapping[str, Any]) -> dict[str, Any]:
    """Pure: drop operator-only keys from a repo-supplied config."""
    return {k: v for k, v in values.items() if k not in OPERATOR_ONLY_FIELDS}


def repo_matches(repo: str, pattern: str) -> bool:
    """Pure: `acme/*`, `*/infra-*`, `acme/billing` against an `owner/name`. Case-sensitive;
    `*` also crosses the slash, so `*` alone matches every repository."""
    return bool(repo) and fnmatchcase(repo, pattern)


def resolve_operator(documents: Sequence[Mapping[str, Any]], repo: str) -> dict[str, Any]:
    """Pure: flatten operator TOML documents for one repository. Top-level keys of every
    document first (in order), then every `[repos."pattern"]` table whose pattern matches
    `repo`, in document order then file order, so a more specific table wins when it is
    written below a broader one."""
    merged: dict[str, Any] = {}
    for doc in documents:
        merged.update({k: v for k, v in doc.items() if k != REPOS_TABLE})
    for doc in documents:
        tables = doc.get(REPOS_TABLE, {})
        if not isinstance(tables, Mapping):
            raise ConfigError(f"[{REPOS_TABLE}] must be a table of tables")
        for pattern, table in tables.items():
            if not isinstance(table, Mapping):
                raise ConfigError(f'[{REPOS_TABLE}."{pattern}"] must be a table')
            if repo_matches(repo, pattern):
                merged.update(_tuples(table))
    return merged


def _parse_source(label: str, text: str) -> dict[str, Any]:
    try:
        return parse_toml(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{label}: {exc}") from exc


def operator_documents(env: Mapping[str, str]) -> tuple[dict[str, Any], ...]:
    """The operator's TOML documents: the file named by AAR_CONFIG_FILE, then the inline
    AAR_CONFIG_TOML. Both are trusted: they never live in the commit under review."""
    docs = []
    path = env.get(OPERATOR_FILE_VAR, "").strip()
    if path:
        try:
            text = Path(path).read_text()
        except OSError as exc:
            raise ConfigError(f"{OPERATOR_FILE_VAR}={path}: {exc}") from exc
        docs.append(_parse_source(path, text))
    inline = env.get(OPERATOR_TOML_VAR, "").strip()
    if inline:
        docs.append(_parse_source(OPERATOR_TOML_VAR, inline))
    return tuple(docs)


def find_config_file(repo_dir: Path) -> Path | None:
    return next((p for p in (repo_dir / n for n in CONFIG_FILENAMES) if p.is_file()), None)


def load_config(
    repo_dir: Path,
    env: Mapping[str, str],
    explicit_path: Path | None = None,
    *,
    trust_file: bool = False,
    repo: str = "",
) -> Config:
    """Merge defaults < operator config < repository aar.toml < environment.

    `repo` is the `owner/name` the operator's `[repos]` tables are matched against; empty
    means no table applies. `trust_file` says whether the repository file (explicit or
    found in the checkout) may set operator-only keys. It is True only when a developer
    reviews their own checkout; in CI the file lives in the commit under review, whoever
    supplied its path, so its operator-only keys are ignored. Raises ConfigError."""
    operator = resolve_operator(operator_documents(env), repo)
    overrides = env_overrides(env)
    path = explicit_path or find_config_file(repo_dir)
    if path and {**operator, **overrides}.get("read_repo_config", True):
        try:
            found = _parse_source(str(path), path.read_text())
        except OSError as exc:
            raise ConfigError(f"{path}: {exc}") from exc
        # The repository file configures one repository: it has no [repos] sections.
        found.pop(REPOS_TABLE, None)
        file_values = found if trust_file else untrusted_file_values(found)
    else:
        file_values = {}
    try:
        return Config(**{**operator, **file_values, **overrides})
    except ValidationError as exc:
        raise ConfigError(str(exc)) from exc
