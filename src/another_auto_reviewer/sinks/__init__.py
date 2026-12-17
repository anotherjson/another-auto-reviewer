"""Sinks publish a Review somewhere: a forge, a file, git notes."""

from .base import Sink
from .markdown import MarkdownSink, RdjsonlSink

__all__ = ["MarkdownSink", "RdjsonlSink", "Sink"]
