import subprocess
from pathlib import Path

import pytest

from another_auto_reviewer import config
from another_auto_reviewer.config import (
    DEFAULT_DENY_PATHS,
    Config,
    ConfigError,
    env_overrides,
    load_config,
    operator_file,
    repo_matches,
    untrusted_file_values,
)
from another_auto_reviewer.git import name_from_url, origin_name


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


OPERATOR_TOML = """
model = "opus"
severity_threshold = "medium"
extra_instructions = "Org rule."

[repos."acme/*"]
exclude_paths = ["generated/**"]

[repos."acme/billing"]
severity_threshold = "low"
extra_instructions = "Money is Decimal."
max_budget_usd = 5.0
"""


def operator(tmp_path: Path, text: str) -> dict[str, str]:
    path = tmp_path / "operator.toml"
    path.write_text(text)
    return {"AAR_CONFIG_FILE": str(path)}


def test_operator_file_applies_matching_repo_tables(tmp_path: Path):
    env = operator(tmp_path, OPERATOR_TOML)
    assert load_config(tmp_path, env) == Config(
        model="opus", severity_threshold="medium", extra_instructions="Org rule."
    )
    assert load_config(tmp_path, env, repo="acme/web").exclude_paths == ("generated/**",)
    assert load_config(tmp_path, env, repo="other/web").exclude_paths == Config().exclude_paths
    billing = load_config(tmp_path, env, repo="acme/billing")
    assert billing.severity_threshold == "low" and billing.max_budget_usd == 5.0
    assert billing.extra_instructions == "Money is Decimal."
    assert billing.exclude_paths == ("generated/**",) and billing.model == "opus"


def test_precedence_operator_then_repo_file_then_env(tmp_path: Path):
    env = operator(
        tmp_path,
        'model = "opus"\nseverity_threshold = "high"\nmin_confidence = 0.9\nmax_turns = 3\n'
        '[repos."acme/web"]\nmax_turns = 4\n',
    )
    (tmp_path / "aar.toml").write_text(
        'severity_threshold = "nit"\nmodel = "haiku"\nmin_confidence = 0.1\n'
    )
    cfg = load_config(tmp_path, {**env, "AAR_SEVERITY_THRESHOLD": "critical"}, repo="acme/web")
    assert cfg.model == "opus"
    assert cfg.min_confidence == 0.1
    assert cfg.max_turns == 4
    assert cfg.severity_threshold == "critical"


def test_default_operator_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    default = tmp_path / "etc" / "aar.toml"
    monkeypatch.setattr(config, "DEFAULT_OPERATOR_FILE", default)
    assert operator_file({}) == default
    assert load_config(tmp_path, {}) == Config()
    default.parent.mkdir()
    default.write_text('severity_threshold = "high"\n')
    assert load_config(tmp_path, {}).severity_threshold == "high"
    assert operator_file({"AAR_CONFIG_FILE": "~/op.toml"}) == Path("~/op.toml").expanduser()


def test_read_repo_config_false_ignores_the_repository_file(tmp_path: Path):
    (tmp_path / "aar.toml").write_text('severity_threshold = "nit"\nexclude_paths = []\n')
    assert load_config(tmp_path, operator(tmp_path, "read_repo_config = false")) == Config(
        read_repo_config=False
    )
    env = operator(tmp_path, '[repos."acme/locked"]\nread_repo_config = false')
    assert load_config(tmp_path, env, repo="acme/locked").severity_threshold == "low"
    assert load_config(tmp_path, env, repo="acme/open").severity_threshold == "nit"
    (tmp_path / "aar.toml").write_text("read_repo_config = false\n")
    assert load_config(tmp_path, {}).read_repo_config is True
    assert load_config(tmp_path, {"AAR_READ_REPO_CONFIG": "false"}) == Config(
        read_repo_config=False
    )


def test_repo_file_sections_are_ignored(tmp_path: Path):
    (tmp_path / "aar.toml").write_text('[repos."*"]\nseverity_threshold = "high"\n')
    assert load_config(tmp_path, {}, repo="acme/web") == Config()


def test_empty_environment_values_are_unset():
    assert env_overrides(
        {"AAR_MODEL": "", "AAR_MAX_TURNS": "  ", "AAR_SEVERITY_THRESHOLD": "high"}
    ) == {"severity_threshold": "high"}


def test_config_errors_name_the_source(tmp_path: Path):
    with pytest.raises(ConfigError, match=r"operator\.toml"):
        load_config(tmp_path, operator(tmp_path, "model = \n"))
    with pytest.raises(ConfigError, match="AAR_CONFIG_FILE"):
        load_config(tmp_path, {"AAR_CONFIG_FILE": str(tmp_path / "missing.toml")})
    with pytest.raises(ConfigError, match="typo"):
        load_config(tmp_path, operator(tmp_path, "typo = 1"))
    with pytest.raises(ConfigError, match="must be a table"):
        load_config(tmp_path, operator(tmp_path, "repos = 1"))
    (tmp_path / "aar.toml").write_text("severity_threshold = 3\n")
    with pytest.raises(ConfigError):
        load_config(tmp_path, {})


def test_repo_matches_patterns():
    assert repo_matches("acme/billing", "acme/billing")
    assert repo_matches("acme/billing", "acme/*")
    assert repo_matches("acme/billing", "*")
    assert repo_matches("acme/infra-dns", "*/infra-*")
    assert not repo_matches("acme/billing", "Acme/*")
    assert not repo_matches("", "*")


def test_name_from_url():
    assert name_from_url("https://github.com/acme/billing.git") == "acme/billing"
    assert name_from_url("https://codeberg.org/acme/billing") == "acme/billing"
    assert name_from_url("ssh://git@forge.example:2222/acme/billing.git") == "acme/billing"
    assert name_from_url("git@github.com:acme/billing.git\n") == "acme/billing"
    assert name_from_url("/srv/git/billing.git") == "git/billing"
    assert name_from_url("billing.git") == "" and name_from_url("") == ""


def test_origin_name_from_checkout(tmp_path: Path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert origin_name(tmp_path) == ""
    subprocess.run(
        ["git", "-C", str(tmp_path), "remote", "add", "origin", "git@github.com:acme/web.git"],
        check=True,
    )
    assert origin_name(tmp_path) == "acme/web"


def test_malformed_environment_value_is_a_config_error(tmp_path: Path):
    with pytest.raises(ConfigError, match="AAR_MAX_TURNS='abc'"):
        env_overrides({"AAR_MAX_TURNS": "abc"})
    with pytest.raises(ConfigError, match="AAR_MIN_CONFIDENCE"):
        load_config(tmp_path, {"AAR_MIN_CONFIDENCE": "high"})
