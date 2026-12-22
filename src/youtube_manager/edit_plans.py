"""Import: old edit plans taken in as OpenTimelineIO timelines where they are machine-readable.

Plans sit in one folder, each named by the video ID of the video it made, such as
`pervyy-serf.otio`. A plan that converts becomes the video's `timeline.otio`, and every file it
uses is listed in the manifest: as an origin when `sources.json` lists it, else as an asset.
A plan in a format that cannot be read, or holding something that cannot be read, is reported
and its video keeps `timeline: null`, marked as having none (ADR 0005).
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from youtube_manager import manifest as manifest_schema, sources as sources_list, timeline
from youtube_manager.errors import UserError
from youtube_manager.importer import InvalidListError
from youtube_manager.store import write_json

if TYPE_CHECKING:
    from pathlib import Path

    from youtube_manager.store import Repository

TIMELINE_FILE = "timeline.otio"
# Converters by the plan file's suffix, lowercased.
CONVERTERS = {".otio": timeline.from_plan}
# OpenTimelineIO bundles: a zip and a folder holding the timeline with its media.
BUNDLES = frozenset({".otioz", ".otiod"})


class EditPlanError(Exception):
    """An edit plan that cannot be converted without guessing; the message says why."""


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


def convert(repo: Repository, folder: Path, media_root: Path | None) -> Converted:
    """Convert every plan in the folder for a video that has no timeline yet."""
    if not folder.is_dir():
        msg = f"edit plan folder {folder} does not exist"
        raise UserError(msg)
    known, problems = sources_list.parse(repo.read_sources_text())
    if problems:
        raise InvalidListError(problems)
    origins = {
        timeline.normalise(source.path): manifest_schema.Origin(source=source.id)
        for source in known.values()
    } | _finished_files(repo)
    result = Converted()
    plans = sorted(
        p
        for p in folder.iterdir()
        if not p.name.startswith(".") and (p.is_file() or p.suffix.lower() in BUNDLES)
    )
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
            built, used = _read(plan, media_root)
        except (EditPlanError, timeline.TimelineError) as error:
            result.unreadable.append(Unreadable(plan.name, str(error)))
            continue
        _record(repo, manifest, built, used, origins)
        result.converted.append(video_id)
    return result


def _finished_files(repo: Repository) -> dict[str, manifest_schema.Origin]:
    """Return the videos with a finished file, by its normalised path, as origins."""
    found: dict[str, manifest_schema.Origin] = {}
    for video_id in repo.video_ids():
        manifest = manifest_schema.parse(video_id, repo.read_manifest_text(video_id))
        if not isinstance(manifest, list) and manifest.finished_file is not None:
            path = timeline.normalise(manifest.finished_file.path)
            found[path] = manifest_schema.Origin(video=video_id)
    return found


def _manifest(repo: Repository, video_id: str) -> manifest_schema.Manifest | str:
    """Return the manifest of the video a plan is named after, or why there is none."""
    if not repo.has_manifest(video_id):
        return f"there is no video {video_id}"
    manifest = manifest_schema.parse(video_id, repo.read_manifest_text(video_id))
    if isinstance(manifest, list):
        return f"the manifest of {video_id} is invalid; run `youtube-manager check`"
    return manifest


def _read(plan: Path, media_root: Path | None) -> tuple[dict[str, object], list[str]]:
    if plan.suffix.lower() in BUNDLES:
        msg = (
            "is an OpenTimelineIO bundle, which cannot be read; "
            "export a plain .otio with the media on the drive"
        )
        raise EditPlanError(msg)
    converter = CONVERTERS.get(plan.suffix.lower())
    if converter is None:
        known = ", ".join(CONVERTERS)
        msg = f"format {plan.suffix or plan.name!r} cannot be read; only {known} can"
        raise EditPlanError(msg)
    try:
        text = plan.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        msg = f"is not UTF-8 text: {error}"
        raise EditPlanError(msg) from error
    return converter(text, media_root)


def _record(
    repo: Repository,
    manifest: manifest_schema.Manifest,
    built: dict[str, object],
    used: list[str],
    known: dict[str, manifest_schema.Origin],
) -> None:
    """Write the timeline and list every file it uses: a source or finished file as an origin."""
    origins = list(manifest.origins)
    assets = list(manifest.assets)
    for path in used:
        origin = known.get(timeline.normalise(path))
        if origin is not None and origin.video != manifest.video_id:
            if origin not in origins:
                origins.append(origin)
        elif all(timeline.normalise(a.path) != timeline.normalise(path) for a in assets):
            assets.append(manifest_schema.Asset(path=path))
    write_json(repo.text_file(manifest.video_id, TIMELINE_FILE), built)
    update = {"timeline": TIMELINE_FILE, "origins": origins, "assets": assets}
    repo.write_manifest(manifest.model_copy(update=update))
