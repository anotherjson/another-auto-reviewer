"""Pure rendering of a Review into markdown bodies and other output formats."""

from __future__ import annotations

import json
import re

from .model import Finding, Review
from .policy import fingerprint

SUMMARY_MARKER = "<!-- aar:summary -->"
_FP_RE = re.compile(r"<!-- aar:fp:([0-9a-f]{12}) -->")
_SEVERITY_ICON = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🔵", "nit": "⚪"}
_IMG_OR_HTML = re.compile(r"!\[[^\]]*\]\([^)]*\)|<(?!!--)[^>]+>")


def sanitize(text: str) -> str:
    """Strip images and raw HTML so model output cannot smuggle markup into the forge."""
    return _IMG_OR_HTML.sub("", text)


def fp_marker(finding: Finding) -> str:
    return f"<!-- aar:fp:{fingerprint(finding)} -->"


def extract_fingerprints(bodies: list[str] | tuple[str, ...]) -> frozenset[str]:
    return frozenset(m for body in bodies for m in _FP_RE.findall(body))


def _lines(f: Finding) -> str:
    rng = f"{f.start_line}" if f.start_line == f.end_line else f"{f.start_line}-{f.end_line}"
    return f"{f.path}:{rng}" + (" (old)" if f.side == "old" else "")


_BACKTICKS = re.compile(r"`+")


def code_fence(code: str) -> str:
    """A fence longer than any backtick run inside the code, so the code cannot close it."""
    longest = max((len(m) for m in _BACKTICKS.findall(code)), default=0)
    return "`" * max(3, longest + 1)


def render_suggestion(code: str) -> str:
    """Forges apply a ```suggestion block only with the standard three-backtick fence.
    Code that contains backtick runs gets a longer, plain fence instead: still readable,
    not applicable with one click, and unable to escape into raw markup."""
    fence = code_fence(code)
    info = "suggestion" if fence == "```" else ""
    return f"{fence}{info}\n{code.rstrip()}\n{fence}"


def render_inline_body(f: Finding) -> str:
    head = f"{_SEVERITY_ICON[f.severity]} **{sanitize(f.title)}** · {f.severity} · {f.category}"
    suggestion = f"\n\n{render_suggestion(f.suggestion)}" if f.suggestion else ""
    return f"{head}\n\n{sanitize(f.body).strip()}{suggestion}\n\n{fp_marker(f)}"


def _table(findings: tuple[Finding, ...]) -> str:
    rows = (
        f"| {_SEVERITY_ICON[f.severity]} {f.severity} | `{_lines(f)}` | {sanitize(f.title)} |"
        for f in findings
    )
    return "| Severity | Location | Finding |\n|---|---|---|\n" + "\n".join(rows)


def _cost_line(review: Review) -> str:
    parts = [
        f"cost ≈ ${review.cost_usd:.3f}" if review.cost_usd is not None else None,
        f"{review.turns} turns" if review.turns is not None else None,
        f"{review.duration_ms / 1000:.0f}s" if review.duration_ms is not None else None,
    ]
    return " · ".join(p for p in parts if p)


def render_summary(review: Review) -> str:
    count = len(review.all_findings)
    title = "## Automated review\n\n"
    if review.engine_error:
        body = f"The review engine did not produce a result: `{sanitize(review.engine_error)}`\n"
    elif count == 0:
        body = (sanitize(review.summary) or "No issues found.") + "\n"
    else:
        extra = (
            "\n\n### Outside the diff\n\n"
            + "\n".join(
                f"- **{sanitize(f.title)}** at `{_lines(f)}` ({f.severity}): "
                f"{sanitize(f.body).strip()}"
                for f in review.summary_only
            )
            if review.summary_only
            else ""
        )
        body = f"{sanitize(review.summary)}\n\n{_table(review.all_findings)}{extra}\n"
    footer = f"\n<sub>{_cost_line(review)} · {review.head[:12]} · advisory, not blocking</sub>\n"
    return f"{title}{body}{footer}{SUMMARY_MARKER}\n"


def render_markdown(review: Review) -> str:
    """Full document for local use, git notes, or files: summary plus every inline body."""
    details = "\n\n".join(f"### {_lines(f)}\n\n{render_inline_body(f)}" for f in review.inline)
    return render_summary(review) + (f"\n---\n\n{details}\n" if details else "")


def _rd_severity(sev: str) -> str:
    return {"critical": "ERROR", "high": "ERROR", "medium": "WARNING"}.get(sev, "INFO")


def _rd_suggestion(f: Finding) -> dict[str, object]:
    if not f.suggestion:
        return {}
    rng = {"start": {"line": f.start_line}, "end": {"line": f.end_line + 1}}
    return {"suggestions": [{"range": rng, "text": f.suggestion}]}


def render_rdjsonl(review: Review) -> str:
    """reviewdog Diagnostic Format, one JSON object per line."""
    records = (
        {
            "message": f"{f.title}\n\n{f.body}",
            "location": {
                "path": f.path,
                "range": {
                    "start": {"line": f.start_line, "column": 1},
                    "end": {"line": f.end_line, "column": 1},
                },
            },
            "severity": _rd_severity(f.severity),
            "code": {"value": f.category},
            **_rd_suggestion(f),
        }
        for f in review.all_findings
    )
    return "".join(json.dumps(r) + "\n" for r in records)
