"""Review engines: things that turn a ChangeSet into an EngineResult."""

from .base import Engine
from .claude_code import ClaudeCodeEngine
from .fake import FakeEngine

ENGINES: dict[str, type[Engine]] = {"claude": ClaudeCodeEngine, "fake": FakeEngine}

__all__ = ["ENGINES", "ClaudeCodeEngine", "Engine", "FakeEngine"]
