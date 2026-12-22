"""Command-line interface: thin commands over the modules.

Every command takes `--repo` and `--json`. A command returns an `Outcome`; `main` prints its
data as JSON for agents or its text for people. Exit codes: 0 success, 1 problems found or
request refused, 2 usage error.
"""

import argparse
import json
import os
import sys
import time
import webbrowser
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, override

import httpx

from youtube_manager import (
    applier,
    channel_config,
    credentials,
    edit_plans,
    filling,
    gaps,
    importer,
    matching,
    oauth,
    planner,
    resolver,
    states,
    transliteration,
    youtube,
)
from youtube_manager.check import check
from youtube_manager.errors import UserError
from youtube_manager.media import open_media_store
from youtube_manager.store import Repository, write_json

if TYPE_CHECKING:
    from collections.abc import Callable

    from youtube_manager.media import MediaStore


MEDIA_ROOT_ENV = "YOUTUBE_MANAGER_MEDIA_ROOT"
USAGE_ERROR = 2


@dataclass(frozen=True)
class Services:
    """The outside world commands reach: network, browser and waiting. Tests replace them."""

    transport: httpx.BaseTransport | None = None
    open_browser: Callable[[str], object] = webbrowser.open
    sleep: Callable[[float], object] = time.sleep

    def http(self) -> httpx.Client:
        """Return an HTTP client over the transport."""
        return httpx.Client(transport=self.transport, timeout=60)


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
    run: Callable[[argparse.Namespace, Repository, Services], Outcome]
    configure: Callable[[argparse.ArgumentParser], None] = field(default=lambda _: None)


def _configure_new(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("words", nargs="+", help="Russian words the video ID is made from")
    parser.add_argument("--title", help="title of the video (default: the words)")
    parser.add_argument("--short", action="store_true", help="create a Short, not a long video")


def _run_new(args: argparse.Namespace, repo: Repository, _services: Services) -> Outcome:
    words: list[str] = args.words
    video_id = transliteration.video_id(words)
    title = args.title or " ".join(words)
    folder = repo.create_video(video_id, title, "short" if args.short else "long")
    return Outcome(
        {"ok": True, "video_id": video_id, "path": str(folder)},
        f"created {video_id} in {folder}",
    )


def _add_media_root(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--media-root",
        type=Path,
        default=os.environ.get(MEDIA_ROOT_ENV),
        help=f"folder media paths are relative to (default: ${MEDIA_ROOT_ENV})",
    )


def _configure_check(parser: argparse.ArgumentParser) -> None:
    _add_media_root(parser)


def _run_check(args: argparse.Namespace, repo: Repository, _services: Services) -> Outcome:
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


def _configure_login(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--client-secrets",
        type=Path,
        required=True,
        help="client secrets file of a Google desktop OAuth client",
    )
    parser.add_argument("--channel", help="channel ID to configure if none is configured yet")


def _run_login(args: argparse.Namespace, repo: Repository, services: Services) -> Outcome:
    channel_id = channel_config.resolve(repo, args.channel)
    client_path: Path = args.client_secrets
    client = credentials.read_client_secrets(_read(client_path, "the client secrets file"))
    with services.http() as http:
        tokens = oauth.authorize(client, http, services.open_browser)
        channel = youtube.verify(youtube.YouTube(http, tokens.access_token), channel_id)
    credentials.save(channel_id, credentials.Credentials(client, tokens.refresh_token))
    channel_config.configure(repo, channel_id)
    return Outcome(
        {"ok": True, "channel_id": channel.channel_id, "channel_title": channel.title},
        f"logged in to {channel.title} ({channel.channel_id}); the token is in the system keyring",
    )


def _run_status(_args: argparse.Namespace, repo: Repository, services: Services) -> Outcome:
    channel_id = channel_config.require(repo)
    creds = credentials.load(channel_id)
    with services.http() as http:
        channel = youtube.connect(http, creds, channel_id).channel()
    return Outcome(
        {
            "ok": True,
            "channel_id": channel.channel_id,
            "channel_title": channel.title,
            "credentials": creds.source,
        },
        f"connected to {channel.title} ({channel.channel_id}) with credentials from {creds.source}",
    )


def _read(path: Path, what: str) -> str:
    """Return the text of a file the command line names, or refuse when it cannot be read."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        msg = f"cannot read {what}: {path} {_unreadable(error)}"
        raise UserError(msg) from error


# Why a file could not be read, by the error reading it raised.
_UNREADABLE: tuple[tuple[type[Exception], str], ...] = (
    (FileNotFoundError, "does not exist"),
    (IsADirectoryError, "is a folder"),
    (PermissionError, "is not readable"),
    (UnicodeDecodeError, "is not UTF-8 text"),
)


def _unreadable(error: OSError | UnicodeDecodeError) -> str:
    """Return why a file could not be read, as the end of a sentence about it."""
    known = (reason for kind, reason in _UNREADABLE if isinstance(error, kind))
    return next(known, f"cannot be read ({error})")


def _configure_import(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--write",
        action="store_true",
        help=f"write manifests for the videos listed in {importer.ID_LIST}",
    )
    # Each offline step is its own run; asking for two would silently run only one.
    step = parser.add_mutually_exclusive_group()
    step.add_argument(
        "--match",
        action="store_true",
        help="match finished files on the media drive to videos; YouTube is not contacted",
    )
    step.add_argument(
        "--fill",
        action="store_true",
        help="fill what the API does not give from older files and list what is lacking",
    )
    parser.add_argument(
        "--metadata",
        type=Path,
        action="append",
        default=[],
        help="folder of old metadata files (JSON) to fill from; may be repeated",
    )
    parser.add_argument("--takeout", type=Path, help="extracted Google Takeout folder to fill from")
    step.add_argument(
        "--timelines",
        type=Path,
        metavar="FOLDER",
        help="import old edit plans named <video-id>.otio as timelines; YouTube is not contacted",
    )
    _add_media_root(parser)


def _import_offline(args: argparse.Namespace, repo: Repository) -> Outcome | None:
    """Run an import step that does not contact YouTube, if one was asked for."""
    if args.match:
        return _import_match(repo, open_media_store(args.media_root))
    if args.fill:
        media = open_media_store(args.media_root)
        return _import_fill(repo, media, args.metadata, args.takeout)
    if args.timelines:
        return _import_timelines(args, repo)
    return None


def _run_import(args: argparse.Namespace, repo: Repository, services: Services) -> Outcome:
    try:
        offline = _import_offline(args, repo)
        if offline is not None:
            return offline
        channel_id = channel_config.require(repo)
        with services.http() as http:
            session = youtube.connect(http, credentials.load(channel_id), channel_id)
            return _import_write(repo, session) if args.write else _import_propose(repo, session)
    except importer.InvalidListError as error:
        return Outcome(
            {"ok": False, "errors": [problem.to_json() for problem in error.problems]},
            "\n".join(str(problem) for problem in error.problems),
            exit_code=1,
        )


def _import_propose(repo: Repository, session: youtube.YouTube) -> Outcome:
    proposed = importer.propose(repo, session)
    return Outcome(
        {"ok": True, "proposed": proposed, "list": importer.ID_LIST},
        f"proposed video IDs for {proposed} uploads in {importer.ID_LIST}; "
        "edit them, then run `youtube-manager import --write`",
    )


def _import_write(repo: Repository, session: youtube.YouTube) -> Outcome:
    written = importer.write(repo, session)
    return Outcome(
        {"ok": True, "imported": written.imported, "kept": written.kept},
        f"imported {len(written.imported)} videos; kept {len(written.kept)} imported earlier",
    )


def _import_match(repo: Repository, media: MediaStore) -> Outcome:
    result = matching.match(repo, media)
    pairs = gaps.gaps(repo, media)
    lines = [f"{match.video_id}: {match.path}" for match in result.matched]
    lines.append(
        f"matched {len(result.matched)} finished files; {result.doubtful} doubtful matches "
        f"wait for a decision in {matching.MATCHES}; {result.sources_added} sources added"
    )
    kinds = {
        "videos_without_file": ("videos without a file", pairs.videos_without_file),
        "files_without_video": ("files without a video", pairs.files_without_video),
        "sources_without_video": ("sources without a video", pairs.sources_without_video),
        "videos_without_source": ("videos without a source", pairs.videos_without_source),
    }
    lines += [
        f"{label} ({len(items)})" + (f": {', '.join(items)}" if items else "")
        for label, items in kinds.values()
    ]
    return Outcome(
        {
            "ok": True,
            "matched": [{"video_id": m.video_id, "path": m.path} for m in result.matched],
            "doubtful": result.doubtful,
            "list": matching.MATCHES,
            "sources_added": result.sources_added,
            "missing_pairs": {
                key: {"count": len(items), "items": items} for key, (_, items) in kinds.items()
            },
        },
        "\n".join(lines),
    )


def _import_fill(
    repo: Repository, media: MediaStore, metadata: list[Path], takeout: Path | None
) -> Outcome:
    result = filling.fill(repo, media, metadata, takeout)
    lines = [f"{fill.video_id}: filled {fill.field} from {fill.source}" for fill in result.filled]
    lines += [
        f"{item.video_id}: {item.field} kept from YouTube; {item.source} has {item.other!r}"
        for item in result.disagreements
    ]
    lines += [f"unread: {item.source}: {item.problem}" for item in result.unread]
    lines += [f"{item.video_id}: lacks {', '.join(item.lacks)}" for item in result.lacking]
    lines.append(f"{len(result.lacking)} videos lack something; see {filling.LACKING}")
    return Outcome(
        {
            "ok": True,
            "filled": [asdict(fill) for fill in result.filled],
            "disagreements": [asdict(item) for item in result.disagreements],
            "unread": [asdict(item) for item in result.unread],
            "lacking": [item.model_dump(mode="json") for item in result.lacking],
        },
        "\n".join(lines),
    )


def _import_timelines(args: argparse.Namespace, repo: Repository) -> Outcome:
    result = edit_plans.convert(repo, args.timelines, args.media_root)
    lines = [f"{plan.plan}: {plan.problem}" for plan in result.unreadable]
    lines.append(
        f"converted {len(result.converted)} edit plans to timelines; kept "
        f"{len(result.kept)} timelines made earlier; {len(result.unreadable)} plans unreadable"
    )
    return Outcome(
        {
            "ok": True,
            "converted": result.converted,
            "kept": result.kept,
            "unreadable": [{"plan": p.plan, "problem": p.problem} for p in result.unreadable],
        },
        "\n".join(lines),
    )


def _configure_plan(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", type=Path, help="save the plan to this file for apply")
    parser.add_argument(
        "--reupload",
        action="append",
        dest="reuploads",
        metavar="VIDEO_ID",
        help="upload this video again from its finished file; repeat for more; needs --reason",
    )
    parser.add_argument(
        "--reason", help="why the videos named by --reupload are uploaded again; kept as history"
    )


def _run_plan(args: argparse.Namespace, repo: Repository, services: Services) -> Outcome:
    reuploads: list[str] = args.reuploads or []
    reason: str | None = args.reason.strip() if args.reason else None
    if reuploads and reason is None:
        msg = "--reupload needs --reason: say why the video is uploaded again"
        raise UserError(msg)
    if reason is not None and not reuploads:
        msg = "--reason is only for --reupload"
        raise UserError(msg)
    channel_id = channel_config.require(repo)
    with services.http() as http:
        session = youtube.connect(http, credentials.load(channel_id), channel_id)
        gathered = states.gather(repo, session)
    uploads = states.new_uploads(repo, dict.fromkeys(reuploads, reason or ""))
    plan = planner.plan(channel_id, gathered, datetime.now(UTC), uploads)
    summary = {kind: plan.count(kind) for kind in planner.KINDS}
    data = plan.model_dump(mode="json")
    text = planner.describe(plan)
    if args.out is not None:
        try:
            write_json(args.out, data)
        except OSError as error:
            msg = f"cannot save the plan to {args.out}: {error.strerror}"
            raise UserError(msg) from error
        text += f"\nsaved the plan to {args.out}"
    return Outcome({"ok": True, "summary": summary, "plan": data}, text)


def _configure_apply(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("plan", type=Path, help="plan saved by `youtube-manager plan --out`")
    parser.add_argument(
        "--video",
        action="append",
        dest="videos",
        metavar="VIDEO_ID",
        help="apply only this video's changes; repeat for more",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help=(
            "carry out the plan's new uploads and re-uploads; "
            "only after the person said yes to this plan"
        ),
    )
    _add_media_root(parser)


def _run_apply(args: argparse.Namespace, repo: Repository, services: Services) -> Outcome:
    plan_path: Path = args.plan
    plan = applier.load(_read(plan_path, "the plan file"))
    channel_id = channel_config.require(repo)
    if plan.channel_id != channel_id:
        msg = f"the plan is for channel {plan.channel_id}, not the configured {channel_id}"
        raise UserError(msg)
    with services.http() as http:
        creds = credentials.load(channel_id)
        session = youtube.connect(http, creds, channel_id, services.sleep)
        media = open_media_store(args.media_root)
        now = datetime.now(UTC)
        result = applier.apply(
            repo, session, plan, now, media=media, chosen=args.videos, yes=args.yes
        )
    lines = [f"applied {video_id}" for video_id in result.applied]
    lines += [f"failed {video_id}: {error}" for video_id, error in result.failed.items()]
    lines += [f"not attempted {video_id}" for video_id in result.not_attempted]
    lines += [
        f"needs a local run {video_id}: cover ({result.local_reason})"
        for video_id in result.needs_local
    ]
    lines.append(
        f"applied {len(result.applied)}, failed {len(result.failed)}, "
        f"not attempted {len(result.not_attempted)}"
    )
    ok = not result.failed and not result.not_attempted
    return Outcome(
        {
            "ok": ok,
            "applied": result.applied,
            "failed": [{"video_id": v, "error": e} for v, e in result.failed.items()],
            "not_attempted": result.not_attempted,
            "needs_local": result.needs_local,
        },
        "\n".join(lines),
        exit_code=0 if ok else 1,
    )


def _configure_resolve(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("video", metavar="VIDEO_ID", help="video whose drift to resolve")
    parser.add_argument(
        "fields", nargs="*", metavar="FIELD", help="drifted fields (default: all of them)"
    )
    how = parser.add_mutually_exclusive_group(required=True)
    how.add_argument(
        "--accept",
        action="store_const",
        const="accept",
        dest="how",
        help="keep YouTube's value: write it into the manifest",
    )
    how.add_argument(
        "--restore",
        action="store_const",
        const="restore",
        dest="how",
        help="bring back the manifest's value through plan and apply",
    )


def _run_resolve(args: argparse.Namespace, repo: Repository, services: Services) -> Outcome:
    if not repo.has_manifest(args.video):
        msg = f"no video {args.video}"
        raise UserError(msg)
    channel_id = channel_config.require(repo)
    with services.http() as http:
        session = youtube.connect(http, credentials.load(channel_id), channel_id)
        gathered = states.gather(repo, session)
    state = next((state for state in gathered if state.video_id == args.video), None)
    if state is None:
        msg = f"{args.video} has no upload"
        raise UserError(msg)
    result = resolver.resolve(
        repo, channel_id, state, fields=args.fields, how=args.how, now=datetime.now(UTC)
    )
    data = {
        "ok": True,
        "video_id": result.video_id,
        "accepted": result.accepted,
        "restored": result.restored,
    }
    lines = []
    if result.accepted:
        lines.append(f"accepted YouTube's {', '.join(result.accepted)} into the manifest")
    if result.restored:
        lines.append(
            f"restoring the manifest's {', '.join(result.restored)}: "
            "now pending, carry it out with plan and apply"
        )
    return Outcome(data, "\n".join(lines))


COMMANDS = [
    Command("new", "create a video from Russian words", _run_new, _configure_new),
    Command("check", "validate every manifest", _run_check, _configure_check),
    Command("login", "log in to the channel and keep the token", _run_login, _configure_login),
    Command("status", "show the connected channel", _run_status),
    Command(
        "import",
        "generate manifests from the channel's uploads",
        _run_import,
        _configure_import,
    ),
    Command(
        "plan", "show what would change on YouTube; changes nothing", _run_plan, _configure_plan
    ),
    Command("apply", "carry out a saved plan on YouTube", _run_apply, _configure_apply),
    Command(
        "resolve",
        "accept or restore a video's drifted fields",
        _run_resolve,
        _configure_resolve,
    ),
]


class _UsageError(Exception):
    """The command line does not say a command the CLI has; argparse's message says why."""


class _JsonParser(argparse.ArgumentParser):
    """A parser that leaves usage errors to `main`, to print as JSON."""

    @override
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _parser(*, as_json: bool = False) -> argparse.ArgumentParser:
    # Subparsers are made by the class of their parent, so JSON mode reaches every command.
    parser_class = _JsonParser if as_json else argparse.ArgumentParser
    common = parser_class(add_help=False)
    common.add_argument(
        "--repo", type=Path, default=Path(), help="data repository (default: current folder)"
    )
    common.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser = parser_class(prog="youtube-manager", description=__doc__)
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('youtube-manager')}"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in COMMANDS:
        sub = subparsers.add_parser(command.name, help=command.help, parents=[common])
        command.configure(sub)
        sub.set_defaults(run=command.run)
    return parser


def main(argv: list[str] | None = None, services: Services | None = None) -> int:
    """Run the command-line entry point and return the exit code."""
    argv = sys.argv[1:] if argv is None else argv
    try:
        args = _parser(as_json="--json" in argv).parse_args(argv)
    except _UsageError as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))  # noqa: T201
        return USAGE_ERROR
    except SystemExit as exited:
        # --help, --version and usage errors for people, already printed by argparse.
        return exited.code if isinstance(exited.code, int) else USAGE_ERROR
    try:
        outcome: Outcome = args.run(args, Repository(args.repo), services or Services())
    except UserError as error:
        outcome = Outcome({"ok": False, "error": str(error)}, f"error: {error}", exit_code=1)
    if args.json:
        print(json.dumps(outcome.data, ensure_ascii=False))  # noqa: T201
    else:
        stream = sys.stdout if outcome.exit_code == 0 else sys.stderr
        print(outcome.text, file=stream)
    return outcome.exit_code
