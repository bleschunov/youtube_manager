"""Missing pairs: gaps between videos, finished files and sources, for the manager to fill."""

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from youtube_manager import manifest as manifest_schema, sources as sources_list
from youtube_manager.matching import FINISHED_DIR, VIDEO_SUFFIXES

if TYPE_CHECKING:
    from youtube_manager.media import MediaStore
    from youtube_manager.store import Repository


@dataclass(frozen=True)
class Gaps:
    """Each kind of missing pair, sorted."""

    videos_without_file: list[str]
    files_without_video: list[str]
    sources_without_video: list[str]
    videos_without_source: list[str]


def gaps(repo: Repository, media: MediaStore) -> Gaps:
    """Return the missing pairs between the repository and an available media store."""
    manifests = _manifests(repo)
    recorded = {m.finished_file.path for m in manifests.values() if m.finished_file}
    # A broken sources list counts as none; `check` and matching report it.
    sources, _ = sources_list.parse(repo.read_sources_text())
    used = {origin.source for m in manifests.values() for origin in m.origins}
    return Gaps(
        videos_without_file=sorted(
            video_id for video_id, manifest in manifests.items() if manifest.finished_file is None
        ),
        files_without_video=[
            path
            for path in media.files(FINISHED_DIR)
            if PurePosixPath(path).suffix.lower() in VIDEO_SUFFIXES and path not in recorded
        ],
        sources_without_video=sorted(set(sources) - used),
        videos_without_source=sorted(set(manifests) - _sourced(manifests)),
    )


def _sourced(manifests: dict[str, manifest_schema.Manifest]) -> set[str]:
    """Return the videos made from a source, directly or through the videos they were made from."""
    sourced: set[str] = set()
    grew = True
    while grew:
        found = {
            video_id
            for video_id, manifest in manifests.items()
            if video_id not in sourced
            and any(origin.source or origin.video in sourced for origin in manifest.origins)
        }
        sourced |= found
        grew = bool(found)
    return sourced


def _manifests(repo: Repository) -> dict[str, manifest_schema.Manifest]:
    manifests: dict[str, manifest_schema.Manifest] = {}
    for video_id in repo.video_ids():
        parsed = manifest_schema.parse(video_id, repo.read_manifest_text(video_id))
        # Invalid manifests are left to `check`.
        if not isinstance(parsed, list):
            manifests[video_id] = parsed
    return manifests
