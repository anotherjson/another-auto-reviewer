import json
from pathlib import Path

from another_auto_reviewer.config import DEFAULT_DENY_PATHS, Config
from another_auto_reviewer.engine.claude_code import (
    build_command,
    build_env,
    deny_rules,
    parse_result,
)
from another_auto_reviewer.engine.fake import FakeEngine
from another_auto_reviewer.prompt import findings_schema


def test_parse_recorded_result(claude_result_json):
    res = parse_result(claude_result_json)
    assert res.output is not None
    assert len(res.output.findings) == 2
    assert res.output.findings[0].path == "billing.py"
    assert res.cost_usd and res.cost_usd > 0
    assert res.turns == 2
    assert res.session_id == "00000000-0000-0000-0000-000000000000"


def test_parse_missing_structured_output(claude_result_json):
    data = json.loads(claude_result_json)
    del data["structured_output"]
    data["result"] = "I cannot review this."
    res = parse_result(json.dumps(data))
    assert res.output is None
    assert "no structured output" in (res.error or "")
    assert res.cost_usd is not None


def test_parse_garbage():
    res = parse_result("not json", stderr="boom", returncode=1)
    assert res.output is None
    assert "non-JSON" in (res.error or "")


def test_build_command_default_isolation(tmp_path: Path):
    argv = build_command(Config(), findings_schema(), tmp_path / "s.md")
    assert argv[:2] == ["claude", "-p"]
    assert "--strict-mcp-config" in argv
    assert argv[argv.index("--setting-sources") + 1] == "user"
    assert "--bare" not in argv
    assert argv[argv.index("--permission-prompts") + 1] == "none"
    schema = json.loads(argv[argv.index("--json-schema") + 1])
    assert "findings" in schema["properties"]


def test_build_command_bare(tmp_path: Path):
    argv = build_command(Config(bare=True), findings_schema(), tmp_path / "s.md")
    assert "--bare" in argv and "--setting-sources" not in argv


def _deny_list(argv: list[str]) -> list[str]:
    return json.loads(argv[argv.index("--settings") + 1])["permissions"]["deny"]


def test_build_command_has_deny_settings(tmp_path: Path):
    deny = _deny_list(build_command(Config(), findings_schema(), tmp_path / "s.md"))
    assert "Read(//etc/**)" in deny and "Read(~/.claude/**)" in deny
    # A single leading slash is relative to the settings source, not the filesystem root.
    assert not any(r.startswith("Read(/") and not r.startswith("Read(//") for r in deny)
    assert all(r.startswith("Read(") for r in deny)
    env = {"CLAUDE_CONFIG_DIR": "/var/lib/aar/.claude"}
    with_dir = _deny_list(build_command(Config(), findings_schema(), tmp_path / "s.md", env))
    assert "Read(//var/lib/aar/.claude/**)" in with_dir
    # The isolation tail still comes last, in both modes.
    assert build_command(Config(bare=True), findings_schema(), tmp_path / "s.md")[-1] == "--bare"


def test_deny_rules_dedup_and_empty_env():
    defaults = tuple(f"Read({p})" for p in DEFAULT_DENY_PATHS)
    assert deny_rules(Config(), {}) == defaults
    # Operator additions extend the built-in list; repeating a default adds nothing.
    cfg = Config(deny_paths=("//srv/**", "//etc/**"))
    assert deny_rules(cfg, {}) == (*defaults, "Read(//srv/**)")
    assert deny_rules(cfg, {"CLAUDE_CONFIG_DIR": ""}) == deny_rules(cfg, {})
    assert deny_rules(cfg, {"CLAUDE_CONFIG_DIR": "/etc"}) == deny_rules(cfg, {})
    assert deny_rules(cfg, {"CLAUDE_CONFIG_DIR": "/opt/cc"})[-1] == "Read(//opt/cc/**)"
    # The operator config file is denied wherever it lives, after CLAUDE_CONFIG_DIR.
    both = deny_rules(cfg, {"CLAUDE_CONFIG_DIR": "/opt/cc", "AAR_CONFIG_FILE": "/srv/aar/op.toml"})
    assert both[-2:] == ("Read(//opt/cc/**)", "Read(//srv/aar/op.toml)")
    assert deny_rules(cfg, {"AAR_CONFIG_FILE": " "}) == deny_rules(cfg, {})
    relative = deny_rules(cfg, {"AAR_CONFIG_FILE": "op.toml"})[-1]
    assert relative.startswith("Read(//") and relative.endswith("/op.toml)")
    # AAR_DENY_PATHS can only add: the defaults survive any override.
    assert set(defaults) <= set(deny_rules(Config(deny_paths=("~/.foo",)), {}))


def test_build_env_drops_forge_secrets():
    env = {
        "GITHUB_TOKEN": "g",
        "GH_TOKEN": "g",
        "GITEA_TOKEN": "g",
        "FORGEJO_TOKEN": "f",
        "AAR_WEBHOOK_SECRET": "w",
        "AAR_GIT_TOKEN": "t",
        "AAR_MAX_TURNS": "3",
        "CLAUDE_CODE_OAUTH_TOKEN": "o",
        "PATH": "x",
    }
    assert set(build_env(Config(auth="oauth"), env)) == {
        "AAR_MAX_TURNS",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "PATH",
    }
    # Scrubbing does not depend on the auth mode.
    assert "GITHUB_TOKEN" not in build_env(Config(auth="inherit"), env)


def test_build_env_auth_modes():
    env = {"ANTHROPIC_API_KEY": "k", "CLAUDE_CODE_OAUTH_TOKEN": "t", "CLAUDECODE": "1", "PATH": "x"}
    oauth = build_env(Config(auth="oauth"), env)
    assert "ANTHROPIC_API_KEY" not in oauth and "CLAUDE_CODE_OAUTH_TOKEN" in oauth
    assert "CLAUDECODE" not in oauth
    api = build_env(Config(auth="api_key"), env)
    assert "ANTHROPIC_API_KEY" in api and "CLAUDE_CODE_OAUTH_TOKEN" not in api
    assert set(build_env(Config(auth="inherit"), env)) == {
        "ANTHROPIC_API_KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "PATH",
    }


def test_fake_engine_hits_first_added_line(mixed_changeset, config):
    res = FakeEngine().run(mixed_changeset, config)
    assert res.output is not None
    (f,) = res.output.findings
    assert f.path == "src/app.py" and f.start_line == 1
