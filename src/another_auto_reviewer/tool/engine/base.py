from __future__ import annotations

from typing import Protocol

from ...config import Config
from ...model import ChangeSet, EngineResult


class Engine(Protocol):
    def run(self, changeset: ChangeSet, config: Config, context: str = "") -> EngineResult: ...
