from pathlib import Path

from another_auto_reviewer.config import (
    DEFAULT_DENY_PATHS,
    Config,
    env_overrides,
    load_config,
    untrusted_file_values,
)


def test_env_overrides_coerce_types():
    env = {
        "AAR_MAX_TURNS": "5",
        "AAR_BARE": "true",
        "AAR_MAX_BUDGET_USD": "0.5",
        "AAR_EXCLUDE_PATHS": "a/**, *.b",
        "AAR_UNKNOWN": "x",
        "OTHER": "y",
    }
    assert env_overrides(env) == {
        "max_turns": 5,
        "bare": True,
        "max_budget_usd": 0.5,
        "exclude_paths": ("a/**", "*.b"),
    }


def test_load_config_merges_file_then_env(tmp_path: Path):
    (tmp_path / "aar.toml").write_text('model = "opus"\nmax_turns = 3\nexclude_paths = ["x/**"]\n')
    cfg = load_config(tmp_path, {"AAR_MAX_TURNS": "9"}, trust_file=True)
    assert cfg == Config(model="opus", max_turns=9, exclude_paths=("x/**",))
    # Without trust the repo file may only tune filters, not the model or the turn cap.
    assert load_config(tmp_path, {}) == Config(exclude_paths=("x/**",))


def test_defaults_without_file(tmp_path: Path):
    assert load_config(tmp_path, {}) == Config()


def test_deny_paths_are_operator_only():
    # A PR under review must not be able to shrink the list of files the model may not read.
    values = {"deny_paths": ["~/.ssh/**"], "severity_threshold": "high"}
    assert untrusted_file_values(values) == {"severity_threshold": "high"}
    assert env_overrides({"AAR_DENY_PATHS": "//srv/**, ~/.foo"}) == {
        "deny_paths": ("//srv/**", "~/.foo")
    }
    # The field holds additions only; the built-in list is applied by the engine regardless.
    assert Config().deny_paths == ()
    assert all(not p.startswith("/") or p.startswith("//") for p in DEFAULT_DENY_PATHS)
