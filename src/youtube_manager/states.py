"""The input of plan and apply: intent, last applied and observed state of every uploaded video."""

from typing import TYPE_CHECKING

from youtube_manager import last_applied, managed, manifest as manifest_schema
from youtube_manager.check import check
from youtube_manager.errors import UserError
from youtube_manager.media import open_media_store
from youtube_manager.planner import VideoState

if TYPE_CHECKING:
    from youtube_manager.store import Repository
    from youtube_manager.youtube import YouTube


def gather(repo: Repository, youtube: YouTube) -> list[VideoState]:
    """Return the states of every video with an upload; YouTube is only read.

    Refuses while check finds problems, as intent cannot be worked out from a broken manifest.
    """
    if check(repo, open_media_store(None)).errors:
        msg = "the manifests have problems; fix what `youtube-manager check` reports first"
        raise UserError(msg)
    known: dict[str, tuple[str, managed.ManagedFields, bool]] = {}
    for video_id in repo.video_ids():
        manifest = manifest_schema.parse(video_id, repo.read_manifest_text(video_id))
        if isinstance(manifest, list) or manifest.upload is None:
            continue
        text = repo.text_file(video_id, manifest.description_file).read_text(encoding="utf-8")
        captions = {
            track.language: managed.checksum(repo.text_file(video_id, track.file).read_bytes())
            for track in manifest.captions
        }
        intent = managed.intent(manifest, text, captions)
        known[manifest.upload.youtube_id] = (video_id, intent, manifest.test)
    observed = {video.youtube_id: video.fields for video in youtube.videos(list(known))}
    states: list[VideoState] = []
    for youtube_id, (video_id, intent, test) in known.items():
        state = last_applied.read(repo, video_id)
        states.append(
            VideoState(
                video_id=video_id,
                youtube_id=youtube_id,
                intent=intent,
                last_applied=None if state is None else _fields(state),
                observed=observed.get(youtube_id),
                test=test,
            )
        )
    return states


def _fields(state: last_applied.LastApplied) -> managed.ManagedFields:
    return managed.ManagedFields.model_validate(
        state.model_dump(exclude={"format_version", "youtube_id"})
    )
