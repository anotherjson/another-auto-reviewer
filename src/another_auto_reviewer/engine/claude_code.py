"""Engine that shells out to `claude -p` and parses its JSON result."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..config import Config
from ..model import ChangeSet, EngineResult, ReviewOutput
from ..prompt import findings_schema, system_prompt, user_prompt

# Set by Claude Code in the parent process; a nested `claude -p` refuses to start with them.
_NESTING_VARS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")


def build_command(config: Config, schema: Mapping[str, Any], system_prompt_file: Path) -> list[str]:
    """Pure: the argv for one review run. The user prompt is passed on stdin."""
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
    ]
    isolation = ["--bare"] if config.bare else ["--setting-sources", "user", "--strict-mcp-config"]
    return base + isolation


def build_env(config: Config, env: Mapping[str, str]) -> dict[str, str]:
    """Pure: pick credentials according to config.auth and drop nesting markers."""
    cleaned = {k: v for k, v in env.items() if k not in _NESTING_VARS}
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
            argv = build_command(config, findings_schema(), sys_file)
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
