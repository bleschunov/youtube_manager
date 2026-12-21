"""Validation of every manifest in the data repository, before YouTube is involved."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from youtube_manager import manifest as manifest_schema, sources as sources_list, timeline
from youtube_manager.media import MediaFile, MediaStore, Verdict
from youtube_manager.problems import Problem

if TYPE_CHECKING:
    from youtube_manager.manifest import Manifest
    from youtube_manager.sources import Source
    from youtube_manager.store import Repository


@dataclass
class Report:
    """What check found: problems, and checks that could not run, such as media off the drive."""

    errors: list[Problem] = field(default_factory=list)
    skipped: list[Problem] = field(default_factory=list)


@dataclass(frozen=True)
class _Known:
    """What manifests may refer to: the other videos and the shared sources."""

    videos: frozenset[str]
    sources: dict[str, Source]


def check(repo: Repository, media: MediaStore) -> Report:
    """Check the data repository; problems are sorted by video and field."""
    sources, errors = sources_list.parse(repo.read_sources_text())
    report = Report(errors=errors)
    known = _Known(frozenset(repo.video_ids()), sources)
    for video in sorted(known.videos):
        _check_video(repo, media, video, known, report)
    report.errors.sort()
    report.skipped.sort()
    return report


def _check_video(
    repo: Repository, media: MediaStore, video: str, known: _Known, report: Report
) -> None:
    parsed = manifest_schema.parse(video, repo.read_manifest_text(video))
    if isinstance(parsed, list):
        report.errors.extend(parsed)
        return
    if parsed.video_id != video:
        report.errors.append(Problem(video, "video_id", f"must match the folder name {video!r}"))
    if not repo.text_file(video, parsed.description_file).is_file():
        report.errors.append(Problem(video, "description_file", "file does not exist"))
    report.errors.extend(_check_origins(video, parsed, known))
    report.errors.extend(_check_timeline(repo, video, parsed, known))
    if parsed.finished_file is not None:
        file = MediaFile(parsed.finished_file.path, parsed.finished_file.sha256)
        _check_media(media, file, video, "finished_file", report)


def _check_origins(video: str, manifest: Manifest, known: _Known) -> list[Problem]:
    problems: list[Problem] = []
    for index, origin in enumerate(manifest.origins):
        if origin.source is not None and origin.source not in known.sources:
            problems.append(
                Problem(
                    video,
                    f"origins.{index}.source",
                    f"source {origin.source!r} is not in {sources_list.SOURCES_FILE}",
                )
            )
        name = f"origins.{index}.video"
        if origin.video == video:
            problems.append(Problem(video, name, "a video cannot be its own origin"))
        elif origin.video is not None and origin.video not in known.videos:
            problems.append(Problem(video, name, f"video {origin.video!r} does not exist"))
    return problems


def _check_timeline(
    repo: Repository, video: str, manifest: Manifest, known: _Known
) -> list[Problem]:
    if manifest.timeline is None:
        return []
    path = repo.text_file(video, manifest.timeline)
    if not path.is_file():
        return [Problem(video, "timeline", "file does not exist")]
    listed = {timeline.normalise(asset.path) for asset in manifest.assets} | {
        timeline.normalise(known.sources[origin.source].path)
        for origin in manifest.origins
        if origin.source in known.sources
    }
    try:
        used = timeline.used_files(path.read_text(encoding="utf-8"))
    except timeline.TimelineError as error:
        return [Problem(video, "timeline", str(error))]
    return [
        Problem(video, "timeline", f"uses {file!r}, which the manifest does not list")
        for file in sorted(used - listed)
    ]


def _check_media(media: MediaStore, file: MediaFile, video: str, name: str, report: Report) -> None:
    if (reason := media.unavailable()) is not None:
        report.skipped.append(Problem(video, name, reason))
        return
    match media.verify(file):
        case Verdict.MISSING:
            report.errors.append(Problem(video, name, f"file {file.path} does not exist"))
        case Verdict.CHECKSUM_MISMATCH:
            report.errors.append(Problem(video, name, f"checksum of {file.path} does not match"))
        case Verdict.OK:
            pass
