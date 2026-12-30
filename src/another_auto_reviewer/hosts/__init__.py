"""Host adapters: turn a host's inputs into a review request and its review into the
host's comments."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

import httpx

from .base import ForgeKind, ForgeSink, HostError, HostSpec, PullRequestRef, Sink, client_for
from .gitea import GITEA
from .github import GITHUB
from .local import MarkdownSink
from .reviewdog import RdjsonlSink

SPECS: Mapping[ForgeKind, HostSpec] = MappingProxyType({GITHUB.name: GITHUB, GITEA.name: GITEA})


def local_sink(name: str, out: Path | None) -> Sink:
    """The sink for a local run: reviewdog's rdjsonl when asked for, else markdown."""
    return RdjsonlSink(out) if name == "rdjsonl" else MarkdownSink(out)


def forge_sink(pr: PullRequestRef, token: str, client: httpx.Client | None = None) -> Sink:
    """The sink for a pull request on whichever forge `pr.forge` names."""
    spec = SPECS[pr.forge]
    return ForgeSink(spec, pr, client_for(spec, pr.api_url, token, client))


__all__ = [
    "SPECS",
    "ForgeSink",
    "HostError",
    "HostSpec",
    "MarkdownSink",
    "RdjsonlSink",
    "Sink",
    "forge_sink",
    "local_sink",
]
