"""The agent plugin in `plugin/` describes the CLI as it is."""

import json
import re
from importlib.metadata import version
from pathlib import Path

import pytest

from youtube_manager.cli import main

PLUGIN = Path(__file__).parent.parent / "plugin"


def test_plugin_manifest_names_the_plugin_at_the_package_version() -> None:
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))

    assert manifest["name"] == "youtube-manager"
    assert manifest["version"] == version("youtube-manager")
    assert manifest["description"]


def _skill() -> str:
    return (PLUGIN / "skills" / "youtube-manager" / "SKILL.md").read_text(encoding="utf-8")


def _help(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    capsys.readouterr()
    with pytest.raises(SystemExit):
        main([*argv, "--help"])
    return capsys.readouterr().out


def _commands(capsys: pytest.CaptureFixture[str]) -> set[str]:
    listed = re.search(r"\{([a-z,]+)\}", _help(capsys))
    assert listed is not None
    return set(listed.group(1).split(","))


def test_skill_names_only_commands_and_flags_the_cli_has(
    capsys: pytest.CaptureFixture[str],
) -> None:
    commands = _commands(capsys)
    invocations = re.findall(r"youtube-manager ([a-z]+)([^`\n]*)", _skill())

    assert invocations
    for command, rest in invocations:
        assert command in commands, f"no command {command}"
        usage = _help(capsys, command)
        for flag in re.findall(r"--[a-z][a-z-]*", rest):
            assert flag in usage, f"youtube-manager {command} has no {flag}"


def test_skill_covers_every_command(capsys: pytest.CaptureFixture[str]) -> None:
    named = set(re.findall(r"youtube-manager ([a-z]+)", _skill()))

    assert _commands(capsys) <= named
