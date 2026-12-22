"""Import: old edit plans converted to OpenTimelineIO timelines where they are machine-readable.

Plans sit in one folder, each named by the video ID of the video it made, such as
`pervyy-serf.edl`. A plan that converts becomes the video's `timeline.otio`, and every file it
uses is listed in the manifest: as an origin when `sources.json` lists it, else as an asset.
A plan in a format that cannot be read, or holding something that cannot be read, is reported
and its video keeps `timeline: null`, marked as having none (ADR 0005).
"""

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from youtube_manager import edl, manifest as manifest_schema, sources as sources_list, timeline
from youtube_manager.edl import EditPlanError
from youtube_manager.errors import UserError
from youtube_manager.importer import InvalidListError
from youtube_manager.store import write_json

if TYPE_CHECKING:
    from collections.abc import Callable

    from youtube_manager.store import Repository

TIMELINE_FILE = "timeline.otio"
# Converters by the plan file's suffix, lowercased.
CONVERTERS = {".edl": edl.convert}


@dataclass(frozen=True)
class Unreadable:
    """A plan that was not converted, and why."""

    plan: str
    problem: str


@dataclass
class Converted:
    """What converting did: videos given a timeline, videos that had one, plans not converted."""

    converted: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    unreadable: list[Unreadable] = field(default_factory=list)


def convert(repo: Repository, folder: Path, rate: int, media_root: Path | None) -> Converted:
    """Convert every plan in the folder for a video that has no timeline yet."""
    if not folder.is_dir():
        msg = f"edit plan folder {folder} does not exist"
        raise UserError(msg)
    known, problems = sources_list.parse(repo.read_sources_text())
    if problems:
        raise InvalidListError(problems)
    by_path = {timeline.normalise(source.path): source.id for source in known.values()}
    media_path = _media_path(media_root)
    result = Converted()
    plans = sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith("."))
    for plan in plans:
        video_id = plan.stem
        manifest = _manifest(repo, video_id)
        if isinstance(manifest, str):
            result.unreadable.append(Unreadable(plan.name, manifest))
            continue
        if manifest.timeline is not None:
            result.kept.append(video_id)
            continue
        try:
            built, used = _read(plan, video_id, rate, media_path)
        except EditPlanError as error:
            result.unreadable.append(Unreadable(plan.name, str(error)))
            continue
        _record(repo, manifest, built, used, by_path)
        result.converted.append(video_id)
    return result


def _manifest(repo: Repository, video_id: str) -> manifest_schema.Manifest | str:
    """Return the manifest of the video a plan is named after, or why there is none."""
    if not repo.has_manifest(video_id):
        return f"there is no video {video_id}"
    manifest = manifest_schema.parse(video_id, repo.read_manifest_text(video_id))
    if isinstance(manifest, list):
        return f"the manifest of {video_id} is invalid; run `youtube-manager check`"
    return manifest


def _read(
    plan: Path, video_id: str, rate: int, media_path: Callable[[str], str]
) -> tuple[dict[str, object], list[str]]:
    converter = CONVERTERS.get(plan.suffix.lower())
    if converter is None:
        msg = f"format {plan.suffix or plan.name!r} cannot be read"
        raise EditPlanError(msg)
    try:
        text = plan.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        msg = f"is not UTF-8 text: {error}"
        raise EditPlanError(msg) from error
    return converter(text, video_id, rate, media_path)


def _record(
    repo: Repository,
    manifest: manifest_schema.Manifest,
    built: dict[str, object],
    used: list[str],
    sources: dict[str, str],
) -> None:
    """Write the timeline and list every file it uses: a listed source as an origin."""
    origins = list(manifest.origins)
    assets = list(manifest.assets)
    for path in used:
        source = sources.get(timeline.normalise(path))
        if source is not None:
            origin = manifest_schema.Origin(source=source)
            if origin not in origins:
                origins.append(origin)
        elif all(timeline.normalise(a.path) != timeline.normalise(path) for a in assets):
            assets.append(manifest_schema.Asset(path=path))
    write_json(repo.text_file(manifest.video_id, TIMELINE_FILE), built)
    update = {"timeline": TIMELINE_FILE, "origins": origins, "assets": assets}
    repo.write_manifest(manifest.model_copy(update=update))


def _media_path(media_root: Path | None) -> Callable[[str], str]:
    def media_path(file: str) -> str:
        path = PurePosixPath(timeline.normalise(file.removeprefix("file://")))
        if not path.is_absolute():
            return path.as_posix()
        if media_root is None:
            msg = f"uses {file!r}, an absolute path; give the media root it is under"
            raise EditPlanError(msg)
        root = PurePosixPath(timeline.normalise(media_root.as_posix()))
        if not path.is_relative_to(root):
            msg = f"uses {file!r}, which is outside the media root {media_root}"
            raise EditPlanError(msg)
        return path.relative_to(root).as_posix()

    return media_path
