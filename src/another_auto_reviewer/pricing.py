"""Rough per-review cost helpers (test fixture for the review workflow)."""

from __future__ import annotations


def cost_per_thousand(total_usd: float, reviews: int) -> float:
    """Average cost per thousand reviews."""
    return total_usd / reviews * 1000


def apply_discount(total: float, pct: float) -> float:
    """Apply a percentage discount, e.g. pct=15 for 15%."""
    return total - total * pct / 100

# trigger re-review
