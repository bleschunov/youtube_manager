"""The input of plan and apply: the states of every uploaded video and the videos to upload."""

from typing import TYPE_CHECKING

from youtube_manager import last_applied, managed, manifest as manifest_schema
from youtube_manager.check import check
from youtube_manager.errors import UserError
from youtube_manager.media import open_media_store
from youtube_manager.planner import NewUpload, VideoState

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
        known[manifest.upload.youtube_id] = (video_id, _intent(repo, manifest), manifest.test)
    observed = {video.youtube_id: video for video in youtube.videos(list(known))}
    states: list[VideoState] = []
    for youtube_id, (video_id, intent, test) in known.items():
        state = last_applied.read(repo, video_id)
        found = observed.get(youtube_id)
        states.append(
            VideoState(
                video_id=video_id,
                youtube_id=youtube_id,
                intent=intent,
                last_applied=None if state is None else _fields(state),
                observed=None if found is None else found.fields,
                test=test,
                problem=None if found is None else found.problem,
            )
        )
    return states


def new_uploads(repo: Repository, reuploads: dict[str, str] | None = None) -> list[NewUpload]:
    """Return the videos to upload: those without an upload that have a finished file to upload.

    `reuploads` names videos to upload again deliberately, each with its reason; their current
    upload is what the new one replaces. Call after `gather`, which refuses manifests with
    problems.
    """
    reasons = reuploads or {}
    unknown = [video_id for video_id in reasons if video_id not in repo.video_ids()]
    if unknown:
        msg = f"no such video to re-upload: {', '.join(unknown)}"
        raise UserError(msg)
    uploads: list[NewUpload] = []
    for video_id in repo.video_ids():
        manifest = manifest_schema.parse(video_id, repo.read_manifest_text(video_id))
        if isinstance(manifest, list):  # pragma: no cover - gather refused it first
            continue
        replaces = _replaced(manifest, reasons.get(video_id))
        if manifest.upload is not None and replaces is None:
            continue
        if manifest.finished_file is None:
            if video_id in reasons:
                msg = f"{video_id}: there is no finished file to re-upload"
                raise UserError(msg)
            continue
        uploads.append(
            NewUpload(
                video_id=video_id,
                finished_file=manifest.finished_file,
                intent=_intent(repo, manifest),
                replaces=replaces,
            )
        )
    return uploads


def _replaced(
    manifest: manifest_schema.Manifest, reason: str | None
) -> manifest_schema.PreviousUpload | None:
    """Return the upload a re-upload replaces, with its reason; None when none is asked for."""
    if reason is None:
        return None
    if manifest.upload is None:
        msg = f"{manifest.video_id}: there is no upload to replace; plan it as a new upload"
        raise UserError(msg)
    return manifest_schema.PreviousUpload(**manifest.upload.model_dump(), reason=reason)


def _intent(repo: Repository, manifest: manifest_schema.Manifest) -> managed.ManagedFields:
    video_id = manifest.video_id
    text = repo.text_file(video_id, manifest.description_file).read_text(encoding="utf-8")
    captions = {
        track.language: managed.checksum(repo.text_file(video_id, track.file).read_bytes())
        for track in manifest.captions
    }
    return managed.intent(manifest, text, captions)


def _fields(state: last_applied.LastApplied) -> managed.ManagedFields:
    return managed.ManagedFields.model_validate(
        state.model_dump(exclude={"format_version", "youtube_id"})
    )
