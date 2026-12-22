"""Engine that shells out to `claude -p` and parses its JSON result."""

from __future__ import annotations

import json
import os
import os.path
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..config import DEFAULT_DENY_PATHS, OPERATOR_FILE_VAR, Config
from ..model import ChangeSet, EngineResult, ReviewOutput
from ..prompt import findings_schema, system_prompt, user_prompt

# Set by Claude Code in the parent process; a nested `claude -p` refuses to start with them.
_NESTING_VARS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")

# Forge and webhook credentials the service holds for itself. The model never needs them,
# and a prompt-injected PR could otherwise have it read them from its own environment and
# post them back to the PR.
_FORGE_SECRET_VARS = (
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "GITEA_TOKEN",
    "FORGEJO_TOKEN",
    "AAR_WEBHOOK_SECRET",
    "AAR_GIT_TOKEN",
)


def deny_rules(config: Config, env: Mapping[str, str]) -> tuple[str, ...]:
    """Pure: Claude Code permission deny rules for one review run.

    One `Read(<pattern>)` per entry of DEFAULT_DENY_PATHS, which is always applied, then
    config.deny_paths (operator additions), then the directory named by CLAUDE_CONFIG_DIR
    when set (it holds the OAuth credentials and may live outside `~`), then the operator
    config file named by AAR_CONFIG_FILE when set (it holds every repository's review
    instructions; a relative value is taken against the current directory).
    Only Read rules: Claude Code applies them to Grep and Glob as well, whereas
    `Grep(...)` / `Glob(...)` deny rules have no effect. Order is kept, duplicates dropped.
    """
    config_dir = env.get("CLAUDE_CONFIG_DIR", "").strip()
    operator_file = env.get(OPERATOR_FILE_VAR, "").strip()
    # `//` means the filesystem root; strip the path's own leading slash to avoid `///`.
    extra = (f"//{config_dir.lstrip('/')}/**",) if config_dir else ()
    if operator_file:
        absolute = os.path.abspath(os.path.expanduser(operator_file))
        extra = (*extra, f"//{absolute.lstrip('/')}")
    patterns = (*DEFAULT_DENY_PATHS, *config.deny_paths, *extra)
    rules = tuple(f"Read({pattern})" for pattern in patterns)
    return tuple(dict.fromkeys(rules))


def build_command(
    config: Config,
    schema: Mapping[str, Any],
    system_prompt_file: Path,
    env: Mapping[str, str] | None = None,
) -> list[str]:
    """Pure: the argv for one review run. The user prompt is passed on stdin.

    `env` is the environment the subprocess will get; it only informs the deny rules
    (see deny_rules), which are passed as inline JSON via --settings so they apply even
    with --bare, where no settings files are read."""
    settings = {"permissions": {"deny": list(deny_rules(config, env or {}))}}
    base = [
        config.claude_bin,
        "-p",
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(schema, separators=(",", ":")),
        "--append-system-prompt-file",
        str(system_prompt_file),
        "--permission-mode",
        "dontAsk",
        "--permission-prompts",
        "none",
        "--allowedTools",
        ",".join(config.allowed_tools),
        "--max-turns",
        str(config.max_turns),
        "--max-budget-usd",
        f"{config.max_budget_usd:.2f}",
        "--model",
        config.model,
        "--settings",
        json.dumps(settings, separators=(",", ":")),
    ]
    isolation = ["--bare"] if config.bare else ["--setting-sources", "user", "--strict-mcp-config"]
    return base + isolation


def build_env(config: Config, env: Mapping[str, str]) -> dict[str, str]:
    """Pure: pick credentials according to config.auth, drop nesting markers and the
    forge/webhook secrets. Only the Anthropic credential config.auth selects is passed on."""
    dropped = frozenset(_NESTING_VARS + _FORGE_SECRET_VARS)
    cleaned = {k: v for k, v in env.items() if k not in dropped}
    if config.auth == "oauth":
        # An API key outranks CLAUDE_CODE_OAUTH_TOKEN, so it must not be present.
        return {k: v for k, v in cleaned.items() if k != "ANTHROPIC_API_KEY"}
    if config.auth == "api_key":
        return {k: v for k, v in cleaned.items() if k != "CLAUDE_CODE_OAUTH_TOKEN"}
    return cleaned


def parse_result(stdout: str, stderr: str = "", returncode: int = 0) -> EngineResult:
    """Pure: turn the CLI's JSON (or failure) into an EngineResult."""
    try:
        data = json.loads(stdout) if stdout.strip() else {}
    except json.JSONDecodeError as exc:
        return EngineResult(
            output=None, error=f"non-JSON output from claude: {exc}; {stderr[-500:]}"
        )
    if not isinstance(data, dict):
        return EngineResult(output=None, error="unexpected JSON shape from claude")
    meta = {
        "cost_usd": data.get("total_cost_usd"),
        "turns": data.get("num_turns"),
        "duration_ms": data.get("duration_ms"),
        "session_id": data.get("session_id"),
    }
    structured = data.get("structured_output")
    if structured is None:
        reason = data.get("result") or data.get("subtype") or stderr[-500:] or f"exit {returncode}"
        return EngineResult(output=None, error=f"no structured output: {str(reason)[:500]}", **meta)
    try:
        return EngineResult(output=ReviewOutput.model_validate(structured), **meta)
    except ValidationError as exc:
        return EngineResult(
            output=None, error=f"structured output failed validation: {exc}", **meta
        )


class ClaudeCodeEngine:
    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        self._env = dict(os.environ if env is None else env)

    def run(self, changeset: ChangeSet, config: Config, context: str = "") -> EngineResult:
        with tempfile.TemporaryDirectory(prefix="aar-") as tmp:
            sys_file = Path(tmp) / "system.md"
            sys_file.write_text(system_prompt(config))
            argv = build_command(config, findings_schema(), sys_file, self._env)
            try:
                proc = subprocess.run(
                    argv,
                    input=user_prompt(changeset, config, context),
                    cwd=changeset.repo_dir,
                    env=build_env(config, self._env),
                    capture_output=True,
                    text=True,
                    timeout=config.timeout_seconds,
                    check=False,
                )
            except FileNotFoundError:
                return EngineResult(output=None, error=f"{config.claude_bin!r} not found on PATH")
            except subprocess.TimeoutExpired:
                return EngineResult(
                    output=None, error=f"claude timed out after {config.timeout_seconds}s"
                )
        return parse_result(proc.stdout, proc.stderr, proc.returncode)
