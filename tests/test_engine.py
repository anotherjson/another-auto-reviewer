import json
from pathlib import Path

from another_auto_reviewer.config import Config
from another_auto_reviewer.engine.claude_code import build_command, build_env, parse_result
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
