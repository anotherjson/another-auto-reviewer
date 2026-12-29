"""Tests for the `aar` command line itself."""

from importlib.metadata import PackageNotFoundError, version

import pytest

from another_auto_reviewer.entrypoints import cli


def test_version_prints_metadata_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"aar {version('another-auto-reviewer')}"


def test_version_falls_back_when_metadata_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def missing(_name: str) -> str:
        raise PackageNotFoundError("another-auto-reviewer")

    monkeypatch.setattr(cli, "_dist_version", missing)
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == "aar unknown"
