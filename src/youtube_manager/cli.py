"""Command-line interface: thin commands over the modules.

Every command takes `--repo` and `--json`. A command returns an `Outcome`; `main` prints its
data as JSON for agents or its text for people. Exit codes: 0 success, 1 problems found or
request refused, 2 usage error.
"""

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from youtube_manager import transliteration
from youtube_manager.check import check
from youtube_manager.errors import UserError
from youtube_manager.media import open_media_store
from youtube_manager.store import Repository

if TYPE_CHECKING:
    from collections.abc import Callable


MEDIA_ROOT_ENV = "YOUTUBE_MANAGER_MEDIA_ROOT"


@dataclass(frozen=True)
class Outcome:
    """What a command produced: JSON data for agents, text for people, an exit code."""

    data: dict[str, object]
    text: str
    exit_code: int = 0


@dataclass(frozen=True)
class Command:
    """One subcommand: its name, help, extra arguments and handler."""

    name: str
    help: str
    run: Callable[[argparse.Namespace, Repository], Outcome]
    configure: Callable[[argparse.ArgumentParser], None] = field(default=lambda _: None)


def _configure_new(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("words", nargs="+", help="Russian words the video ID is made from")
    parser.add_argument("--title", help="title of the video (default: the words)")
    parser.add_argument("--short", action="store_true", help="create a Short, not a long video")


def _run_new(args: argparse.Namespace, repo: Repository) -> Outcome:
    words: list[str] = args.words
    video_id = transliteration.video_id(words)
    title = args.title or " ".join(words)
    folder = repo.create_video(video_id, title, "short" if args.short else "long")
    return Outcome(
        {"ok": True, "video_id": video_id, "path": str(folder)},
        f"created {video_id} in {folder}",
    )


def _configure_check(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--media-root",
        type=Path,
        default=os.environ.get(MEDIA_ROOT_ENV),
        help=f"folder media paths are relative to (default: ${MEDIA_ROOT_ENV})",
    )


def _run_check(args: argparse.Namespace, repo: Repository) -> Outcome:
    report = check(repo, open_media_store(args.media_root))
    problems = report.errors
    lines = [str(problem) for problem in problems] or ["all manifests are valid"]
    lines += [f"skipped: {problem}" for problem in report.skipped]
    text = "\n".join(lines)
    return Outcome(
        {
            "ok": not problems,
            "errors": [problem.to_json() for problem in problems],
            "skipped": [problem.to_json() for problem in report.skipped],
        },
        text,
        exit_code=1 if problems else 0,
    )


COMMANDS = [
    Command("new", "create a video from Russian words", _run_new, _configure_new),
    Command("check", "validate every manifest", _run_check, _configure_check),
]


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--repo", type=Path, default=Path(), help="data repository (default: current folder)"
    )
    common.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser = argparse.ArgumentParser(prog="youtube-manager", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in COMMANDS:
        sub = subparsers.add_parser(command.name, help=command.help, parents=[common])
        command.configure(sub)
        sub.set_defaults(run=command.run)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command-line entry point and return the exit code."""
    args = _parser().parse_args(argv)
    try:
        outcome: Outcome = args.run(args, Repository(args.repo))
    except UserError as error:
        outcome = Outcome({"ok": False, "error": str(error)}, f"error: {error}", exit_code=1)
    if args.json:
        print(json.dumps(outcome.data, ensure_ascii=False))  # noqa: T201
    else:
        stream = sys.stdout if outcome.exit_code == 0 else sys.stderr
        print(outcome.text, file=stream)
    return outcome.exit_code
