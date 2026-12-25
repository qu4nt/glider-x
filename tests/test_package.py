"""Basic package and CLI smoke tests."""

from __future__ import annotations

import pytest

import gliderx
from gliderx.cli import main


def test_version_is_exposed() -> None:
    assert gliderx.__version__ == "0.1.0.dev0"


def test_cli_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    captured = capsys.readouterr()
    assert "GLIDER-X" in captured.out
    assert "--version" in captured.out


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert "glider-x 0.1.0.dev0" in capsys.readouterr().out
