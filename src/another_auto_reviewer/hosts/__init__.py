"""Host adapters: turn a host's inputs into a review request and its review into the
host's comments."""

from .base import Sink
from .local import MarkdownSink
from .reviewdog import RdjsonlSink

__all__ = ["MarkdownSink", "RdjsonlSink", "Sink"]
