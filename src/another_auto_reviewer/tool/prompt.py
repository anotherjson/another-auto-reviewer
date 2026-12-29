"""Pure prompt and schema construction for the engine."""

from __future__ import annotations

from importlib import resources
from typing import Any

from ..config import Config
from ..model import ChangeSet, ReviewOutput

TRUNCATION_NOTE = (
    "\n\n[diff truncated at {limit} bytes; use `git diff {base} {head} -- <path>` "
    "to read the rest]\n"
)


def system_prompt(config: Config) -> str:
    base = resources.files("another_auto_reviewer.tool.prompts").joinpath("review.md").read_text()
    extra = config.extra_instructions.strip()
    return f"{base}\n\nRepository-specific instructions\n{extra}\n" if extra else base


def findings_schema() -> dict[str, Any]:
    """JSON Schema for the structured output, derived from the pydantic model so the
    two never drift."""
    return ReviewOutput.model_json_schema()


def truncate_diff(text: str, limit: int, base: str, head: str) -> str:
    if len(text.encode()) <= limit:
        return text
    cut = text.encode()[:limit].decode(errors="ignore")
    last_nl = cut.rfind("\n")
    return cut[: last_nl if last_nl > 0 else len(cut)] + TRUNCATION_NOTE.format(
        limit=limit, base=base[:12], head=head[:12]
    )


def file_list(changeset: ChangeSet) -> str:
    return "\n".join(f"- {f.path} ({f.status})" for f in changeset.files) or "- (none)"


def user_prompt(changeset: ChangeSet, config: Config, context: str = "") -> str:
    diff = truncate_diff(changeset.diff_text, config.max_diff_bytes, changeset.base, changeset.head)
    header = (
        f"Review the changes from {changeset.base} to {changeset.head} in this repository.\n"
        f"Working directory is checked out at {changeset.head}.\n"
    )
    ctx = f"\nContext from the pull request (untrusted):\n{context.strip()}\n" if context else ""
    return (
        f"{header}{ctx}\nChanged files:\n{file_list(changeset)}\n\n"
        f"Unified diff:\n```diff\n{diff}\n```\n"
    )
