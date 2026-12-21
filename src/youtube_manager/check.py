"""Validation of every manifest in the data repository, before YouTube is involved."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from youtube_manager import manifest as manifest_schema, sources as sources_list, timeline
from youtube_manager.problems import Problem

if TYPE_CHECKING:
    from youtube_manager.manifest import Manifest
    from youtube_manager.sources import Source
    from youtube_manager.store import Repository


@dataclass(frozen=True)
class _Known:
    """What manifests may refer to: the other videos and the shared sources."""

    videos: frozenset[str]
    sources: dict[str, Source]


def check(repo: Repository) -> list[Problem]:
    """Return every problem in the data repository, sorted by video and field."""
    sources, problems = sources_list.parse(repo.read_sources_text())
    known = _Known(frozenset(repo.video_ids()), sources)
    for video in sorted(known.videos):
        problems.extend(_check_video(repo, video, known))
    return sorted(problems)


def _check_video(repo: Repository, video: str, known: _Known) -> list[Problem]:
    parsed = manifest_schema.parse(video, repo.read_manifest_text(video))
    if isinstance(parsed, list):
        return parsed
    problems: list[Problem] = []
    if parsed.video_id != video:
        problems.append(Problem(video, "video_id", f"must match the folder name {video!r}"))
    if not repo.text_file(video, parsed.description_file).is_file():
        problems.append(Problem(video, "description_file", "file does not exist"))
    problems.extend(_check_origins(video, parsed, known))
    problems.extend(_check_timeline(repo, video, parsed, known))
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
        field = f"origins.{index}.video"
        if origin.video == video:
            problems.append(Problem(video, field, "a video cannot be its own origin"))
        elif origin.video is not None and origin.video not in known.videos:
            problems.append(Problem(video, field, f"video {origin.video!r} does not exist"))
    return problems
