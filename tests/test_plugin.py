"""The agent plugin in `plugin/` describes the CLI as it is."""

import json
import re
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from conftest import Cli

PLUGIN = Path(__file__).parent.parent / "plugin"


def test_plugin_manifest_names_the_plugin_at_the_package_version() -> None:
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))

    assert manifest["name"] == "youtube-manager"
    assert manifest["version"] == version("youtube-manager")
    assert manifest["description"]


def _skill() -> str:
    return (PLUGIN / "skills" / "youtube-manager" / "SKILL.md").read_text(encoding="utf-8")


def _help(cli: Cli, command: str | None = None) -> str:
    result = cli("--help") if command is None else cli(command, "--help")
    assert result.exit_code == 0
    return result.out


def _commands(cli: Cli) -> set[str]:
    listed = re.search(r"\{([a-z,]+)\}", _help(cli))
    assert listed is not None
    return set(listed.group(1).split(","))


def test_skill_names_only_commands_and_flags_the_cli_has(cli: Cli) -> None:
    commands = _commands(cli)
    invocations = re.findall(r"youtube-manager ([a-z]+)([^`\n]*)", _skill())

    assert invocations
    for command, rest in invocations:
        assert command in commands, f"no command {command}"
        usage = _help(cli, command)
        for flag in re.findall(r"--[a-z][a-z-]*", rest):
            assert flag in usage, f"youtube-manager {command} has no {flag}"


def test_skill_covers_every_command(cli: Cli) -> None:
    named = set(re.findall(r"youtube-manager ([a-z]+)", _skill()))

    assert _commands(cli) <= named
