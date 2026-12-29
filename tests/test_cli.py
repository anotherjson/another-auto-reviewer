"""Tests for the `aar` command line itself."""

from importlib.metadata import version

import pytest

from another_auto_reviewer import cli


def test_version_prints_metadata_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"aar {version('another-auto-reviewer')}"
