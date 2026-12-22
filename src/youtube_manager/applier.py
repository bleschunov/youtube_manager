"""Apply: carry out the pending changes of a saved plan on YouTube.

A plan is applied only as it was approved: apply gathers the states again and refuses when any
planned video's states differ from those the plan was made from. Drift and conflicts are never
applied. Each video with pending changes gets one videos.update with its complete snippet and
status; a failure, refused or a dropped connection, is recorded and the others go on, except
when the quota is spent. New uploads and re-uploads need an explicit yes; each is uploaded,
then gets its cover and captions like any other video. A re-upload never deletes the old
video on YouTube.
"""

from dataclasses import dataclass, field
from functools import partial
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, cast

import httpx
from pydantic import ValidationError

from youtube_manager import last_applied, manifest as manifest_schema, states, uploader
from youtube_manager.errors import UserError
from youtube_manager.managed import ObservableFields
from youtube_manager.media import MediaFile, Verdict
from youtube_manager.planner import NewUpload, Plan, PlannedVideo
from youtube_manager.youtube import YouTubeError

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from youtube_manager.media import MediaStore
    from youtube_manager.store import Repository
    from youtube_manager.youtube import CaptionTrack, YouTube


@dataclass
class Applied:
    """What apply did: videos updated, videos YouTube refused and videos not tried.

    `needs_local` lists videos whose cover was left pending for a local run, as the media drive
    is not connected; their other changes were applied. `local_reason` says why.
    """

    applied: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    not_attempted: list[str] = field(default_factory=list)
    needs_local: list[str] = field(default_factory=list)
    local_reason: str | None = None


def load(text: str) -> Plan:
    """Return a plan saved by `plan --out`."""
    try:
        return Plan.model_validate_json(text)
    except ValidationError as error:
        msg = "the plan file is not a plan saved by `youtube-manager plan --out`"
        raise UserError(msg) from error


def apply(  # noqa: PLR0913
    repo: Repository,
    youtube: YouTube,
    plan: Plan,
    now: datetime,
    *,
    media: MediaStore,
    chosen: list[str] | None = None,
    yes: bool = False,
) -> Applied:
    """Apply the plan's pending changes, to the chosen videos only when some are named.

    Covers and finished files are read from the media store; without it a cover change is
    skipped and stays pending for a local run, while the video's other changes are applied.
    New uploads are refused unless `yes` says the person agreed to them.
    """
    videos, uploads = _choose(plan, chosen)
    if uploads and not yes:
        msg = (
            f"the plan uploads new videos ({', '.join(u.video_id for u in uploads)}); "
            "apply it with --yes only after an explicit yes to this plan"
        )
        raise UserError(msg)
    current = {state.video_id: state for state in states.gather(repo, youtube)}
    changed = [video.video_id for video in videos if current.get(video.video_id) != video.basis]
    reasons = {new.video_id: new.replaces.reason for new in uploads if new.replaces is not None}
    waiting = {new.video_id: new for new in states.new_uploads(repo, reasons)}
    changed += [new.video_id for new in uploads if waiting.get(new.video_id) != new]
    if changed:
        msg = (
            f"the manifest or YouTube changed since the plan was made ({', '.join(changed)}); "
            "make a new plan"
        )
        raise UserError(msg)
    result = Applied()
    steps: list[tuple[str, Callable[[], bool]]] = [
        (update.video_id, partial(_apply_update, repo, youtube, media, update, now))
        for video in videos
        if (update := _update(repo, video)) is not None
    ]
    steps += [
        (new.video_id, partial(_apply_upload, repo, youtube, media, new, now)) for new in uploads
    ]
    for index, (video_id, step) in enumerate(steps):
        try:
            skipped_cover = step()
        # A dropped connection or an unreadable file fails this video only; the rest go on.
        except (UserError, httpx.HTTPError, OSError) as error:
            result.failed[video_id] = str(error)
            if isinstance(error, YouTubeError) and error.reason == "quotaExceeded":
                result.not_attempted = [later for later, _ in steps[index + 1 :]]
                break
        else:
            result.applied.append(video_id)
            if skipped_cover:
                result.needs_local.append(video_id)
                result.local_reason = media.unavailable()
    return result


def _choose(plan: Plan, chosen: list[str] | None) -> tuple[list[PlannedVideo], list[NewUpload]]:
    if chosen is None:
        return plan.videos, plan.uploads
    planned = {video.video_id for video in plan.videos} | {new.video_id for new in plan.uploads}
    unknown = [video_id for video_id in chosen if video_id not in planned]
    if unknown:
        msg = f"not in the plan: {', '.join(unknown)}"
        raise UserError(msg)
    return (
        [video for video in plan.videos if video.video_id in chosen],
        [new for new in plan.uploads if new.video_id in chosen],
    )


def _apply_upload(
    repo: Repository, youtube: YouTube, media: MediaStore, new: NewUpload, now: datetime
) -> bool:
    """Upload a new video, then apply its cover and captions as pending changes.

    Returns whether the cover was left for a local run.
    """
    state = uploader.upload(repo, youtube, media, new, now)
    pending: dict[str, object] = {}
    if new.intent.cover is not None:
        pending["cover"] = new.intent.cover
    if new.intent.captions:
        pending["captions"] = new.intent.captions
    if pending:
        observed = ObservableFields.model_validate(
            new.intent.model_dump(exclude={"cover", "captions"})
        )
        update = _Update(new.video_id, state.youtube_id, pending, observed, state)
        return _apply_update(repo, youtube, media, update, now)
    return False


@dataclass(frozen=True)
class _Update:
    """One video's pending changes, what YouTube holds now and the last applied state."""

    video_id: str
    youtube_id: str
    pending: dict[str, object]
    observed: ObservableFields
    last_applied: last_applied.LastApplied


def _update(repo: Repository, video: PlannedVideo) -> _Update | None:
    """Return the update a video's pending changes call for; drift and conflicts are left be.

    The last applied state is read whole, as the plan's basis lacks the captions track IDs.
    """
    observed, last = video.basis.observed, video.basis.last_applied
    intent = video.basis.intent
    pending = {
        change.field: getattr(intent, change.field)
        for change in video.changes
        if change.kind == "pending"
    }
    # Without last applied or observed state nothing is pending, only conflicts or missing.
    if not pending or observed is None or last is None:
        return None
    recorded = last_applied.read(repo, video.video_id)
    caption_ids = {} if recorded is None else recorded.caption_ids
    state = last.model_dump() | {"youtube_id": video.youtube_id, "caption_ids": caption_ids}
    return _Update(
        video.video_id,
        video.youtube_id,
        pending,
        observed,
        last_applied.LastApplied.model_validate(state),
    )


def _apply_update(
    repo: Repository, youtube: YouTube, media: MediaStore, update: _Update, now: datetime
) -> bool:
    """Apply a video's steps in turn, recording each; a failed step stays pending.

    Covers are applied locally only: without the media drive the cover step is skipped and
    stays pending. Returns whether it was.
    """
    state = update.last_applied
    fields = {
        name: value
        for name, value in update.pending.items()
        if name in ObservableFields.model_fields
    }
    if fields:
        target = update.observed.model_copy(update=fields)
        # Check reports this before a plan is made; the guard stays as YouTube would set en-US.
        if target.default_audio_language is None:  # pragma: no cover
            msg = (
                "default_audio_language is not set; YouTube sets en-US when an update leaves it "
                "out, so set it in the manifest"
            )
            raise UserError(msg)
        youtube.update(update.youtube_id, target, now)
        state = _record(repo, update.video_id, state, fields)
    skipped_cover = "cover" in update.pending and media.unavailable() is not None
    if "cover" in update.pending and not skipped_cover:
        _apply_cover(repo, youtube, media, update)
        state = _record(repo, update.video_id, state, {"cover": update.pending["cover"]})
    if "captions" in update.pending:
        _apply_captions(repo, youtube, update, state)
    return skipped_cover


def _record(
    repo: Repository, video_id: str, state: last_applied.LastApplied, applied: dict[str, object]
) -> last_applied.LastApplied:
    new = last_applied.LastApplied.model_validate(state.model_dump() | applied)
    last_applied.write(repo, video_id, new)
    return new


def _apply_cover(repo: Repository, youtube: YouTube, media: MediaStore, update: _Update) -> None:
    """Upload the active cover from the media drive; covers are applied locally only."""
    manifest = _manifest(repo, update.video_id)
    # A cover is pending only when the manifest has an active one.
    cover = manifest.covers[manifest.active_cover or 0]
    verdict = media.verify(MediaFile(cover.path, cover.sha256))
    if verdict is not Verdict.OK:
        msg = f"cover {cover.path}: {verdict.value}"
        raise UserError(msg)
    youtube.set_thumbnail(update.youtube_id, media.read(cover.path), _media_type(cover.path))


def _apply_captions(
    repo: Repository, youtube: YouTube, update: _Update, state: last_applied.LastApplied
) -> None:
    """Make YouTube hold each language's captions file, recording every track applied.

    Only the tool's own tracks are touched: those whose IDs apply recorded, or, for captions
    import recorded, the one standard track of the language. A language's own track is updated
    in place, else a track is inserted; own tracks of languages the manifest no longer lists
    are deleted. Other tracks, automatic captions among them, are left alone.
    """
    wanted = cast("dict[str, str]", update.pending["captions"])
    applied = dict(state.captions)
    ids = dict(state.caption_ids)
    files = {track.language: track.file for track in _manifest(repo, update.video_id).captions}
    found = youtube.caption_tracks(update.youtube_id)
    for language, digest in wanted.items():
        if applied.get(language) == digest:
            continue
        content = repo.text_file(update.video_id, files[language]).read_bytes()
        own = _own_track(update.video_id, language, ids, applied, found)
        if own is not None:
            youtube.update_captions(own, content)
        else:
            own = youtube.insert_captions(update.youtube_id, language, content)
        applied[language], ids[language] = digest, own
        state = _record(repo, update.video_id, state, {"captions": applied, "caption_ids": ids})
    for language in [language for language in applied if language not in wanted]:
        own = _own_track(update.video_id, language, ids, applied, found)
        if own is not None:
            youtube.delete_captions(own)
        del applied[language]
        ids.pop(language, None)
        state = _record(repo, update.video_id, state, {"captions": applied, "caption_ids": ids})


def _own_track(
    video_id: str,
    language: str,
    ids: dict[str, str],
    applied: dict[str, str],
    found: list[CaptionTrack],
) -> str | None:
    """Return the ID of the tool's track in a language on YouTube, or None when it has none."""
    present = {track.caption_id for track in found}
    if language in ids:
        return ids[language] if ids[language] in present else None
    if language not in applied:
        return None
    # Captions recorded by import went out with the upload; their track's ID was never known.
    candidates = [track.caption_id for track in found if track.language == language]
    if len(candidates) > 1:
        msg = (
            f"{video_id}: YouTube has {len(candidates)} standard {language} captions tracks and "
            "none is known to be the tool's; delete the extra ones in Studio"
        )
        raise UserError(msg)
    return candidates[0] if candidates else None


def _media_type(path: str) -> str:
    return "image/png" if PurePosixPath(path).suffix.lower() == ".png" else "image/jpeg"


def _manifest(repo: Repository, video_id: str) -> manifest_schema.Manifest:
    parsed = manifest_schema.parse(video_id, repo.read_manifest_text(video_id))
    if isinstance(parsed, list):  # pragma: no cover - the plan's basis was checked first
        msg = f"{video_id}: the manifest has problems"
        raise UserError(msg)
    return parsed
