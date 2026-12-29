from another_auto_reviewer.model import EngineResult
from another_auto_reviewer.tool.policy import apply_policy, fingerprint
from another_auto_reviewer.tool.render import (
    SUMMARY_MARKER,
    extract_fingerprints,
    render_inline_body,
    render_markdown,
    render_rdjsonl,
    render_summary,
    sanitize,
)
from tests.conftest import finding, result_of


def test_inline_body_has_marker_and_suggestion():
    f = finding(suggestion="import sys  # ok")
    body = render_inline_body(f)
    assert "```suggestion\nimport sys  # ok\n```" in body
    assert extract_fingerprints([body]) == {fingerprint(f)}


def test_sanitize_strips_images_and_html():
    assert sanitize("a ![x](http://e/x.png) b <img src=x> c") == "a  b  c"
    assert sanitize("keep <!-- aar:fp:abcdefabcdef -->") == "keep <!-- aar:fp:abcdefabcdef -->"


def test_summary_and_markdown(mixed_changeset, config):
    inline = finding(path="src/app.py", start_line=2, end_line=2)
    outside = finding(path="src/app.py", start_line=50, end_line=50, title="Far away")
    review = apply_policy(
        mixed_changeset, result_of(inline, outside, summary="Looks risky."), config
    )
    summary = render_summary(review)
    assert summary.startswith("## Automated review\n\n**Verdict:** comment\n\n")
    assert "Looks risky." in summary
    assert "Outside the diff" in summary and "Far away" in summary
    assert summary.rstrip().endswith(SUMMARY_MARKER)
    full = render_markdown(review)
    assert "### src/app.py:2" in full


def test_rdjsonl(mixed_changeset, config):
    review = apply_policy(mixed_changeset, result_of(finding(suggestion="x")), config)
    lines = render_rdjsonl(review).splitlines()
    assert len(lines) == 1 and '"severity": "ERROR"' in lines[0] and '"suggestions"' in lines[0]


def test_summary_shows_recorded_verdict(mixed_changeset, config, recorded_output):
    assert recorded_output.verdict == "request_changes"
    review = apply_policy(mixed_changeset, EngineResult(output=recorded_output), config)
    assert review.verdict == "request_changes"
    summary = render_summary(review)
    assert summary.startswith("## Automated review\n\n**Verdict:** request changes\n\n")


def test_summary_without_findings_shows_approve(mixed_changeset, config):
    review = apply_policy(mixed_changeset, result_of(summary="Fine.", verdict="approve"), config)
    assert render_summary(review).startswith("## Automated review\n\n**Verdict:** approve\n\nFine.")


def test_engine_error_summary_has_no_verdict(mixed_changeset, config):
    review = apply_policy(mixed_changeset, EngineResult(output=None, error="boom"), config)
    assert review.verdict == "comment"
    assert "Verdict" not in render_summary(review)
