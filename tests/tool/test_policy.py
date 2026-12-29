from another_auto_reviewer.config import Config
from another_auto_reviewer.model import EngineResult, Existing
from another_auto_reviewer.tool.policy import (
    apply_policy,
    fingerprint,
    path_excluded,
    prune_changeset,
    should_skip,
)
from tests.conftest import finding, result_of


def test_fingerprint_is_stable_and_normalised():
    a = finding(title="Unused  import!")
    b = finding(title="unused import", body="different body", start_line=40, end_line=41)
    assert fingerprint(a) == fingerprint(b)
    assert fingerprint(a) != fingerprint(finding(title="Something else"))


def test_path_excluded_patterns():
    pats = ("*.lock", "dist/**", "vendor/**")
    assert path_excluded("uv.lock", pats)
    assert path_excluded("dist/bundle.js", pats)
    assert path_excluded("vendor/x/y.go", pats)
    assert not path_excluded("src/lock.py", pats)


def test_prune_changeset_drops_excluded(mixed_changeset):
    cfg = Config(exclude_paths=("*.png", "*.txt"))
    pruned = prune_changeset(mixed_changeset, cfg)
    assert pruned.paths == ("src/app.py", "new_name.py")
    assert "logo.png" not in pruned.diff_text
    assert "src/app.py" in pruned.diff_text


def test_apply_policy_splits_and_filters(mixed_changeset, config):
    inline_ok = finding(path="src/app.py", start_line=2, end_line=2)
    outside = finding(path="src/app.py", start_line=50, end_line=50, title="Far away")
    low_conf = finding(title="Guess", confidence=0.1)
    nit = finding(title="Nit", severity="nit")
    dup = finding(title="Dup")
    cfg = config.model_copy(update={"severity_threshold": "low"})
    review = apply_policy(
        mixed_changeset,
        result_of(inline_ok, outside, low_conf, nit, dup),
        cfg,
        existing=Existing(fingerprints=frozenset({fingerprint(dup)})),
    )
    assert review.inline == (inline_ok,)
    assert review.summary_only == (outside,)
    reasons = {s.finding.title: s.reason for s in review.skipped}
    assert reasons["Guess"].startswith("below confidence")
    assert reasons["Nit"].startswith("below severity")
    assert reasons["Dup"] == "already reported"
    assert review.cost_usd == 0.01


def test_apply_policy_orders_by_severity_then_confidence(mixed_changeset, config):
    low = finding(title="low", severity="low", confidence=0.99)
    crit = finding(title="crit", severity="critical", confidence=0.6)
    high = finding(title="high", severity="high", confidence=0.9)
    review = apply_policy(mixed_changeset, result_of(low, high, crit), config)
    assert [f.title for f in review.inline] == ["crit", "high", "low"]


def test_inline_cap_overflows_to_summary(mixed_changeset, config):
    many = tuple(finding(title=f"t{i}", start_line=2, end_line=2) for i in range(5))
    cfg = config.model_copy(update={"max_inline_findings": 2})
    review = apply_policy(mixed_changeset, result_of(*many), cfg)
    assert len(review.inline) == 2
    assert len(review.summary_only) == 3


def test_engine_error_yields_empty_review(mixed_changeset, config):
    review = apply_policy(mixed_changeset, EngineResult(output=None, error="boom"), config)
    assert review.all_findings == ()
    assert review.engine_error == "boom"


def test_should_skip(config):
    assert should_skip("Quick fix [skip review] please", config)
    assert not should_skip("Normal PR", config)
