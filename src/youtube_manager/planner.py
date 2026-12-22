"""The planner: a pure three-way comparison of intent, last applied and observed state.

Per field, the manifest differing from the last applied state is a pending change, YouTube
differing from it is drift, and both differing in different ways is a conflict, which is
reported and never applied. The planner does no I/O; `states` gathers its input.

A plan keeps the states it was made from (`basis`), so apply can refuse a saved plan when the
manifest or YouTube has changed since.
"""

import json
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from youtube_manager.managed import UNOBSERVABLE, ManagedFields, ObservableFields
from youtube_manager.manifest import FinishedFile, PreviousUpload

if TYPE_CHECKING:
    from datetime import datetime

FORMAT_VERSION: Literal[1] = 1
# The last applied value of a video that has no last applied state.
_UNKNOWN = object()

type Kind = Literal["pending", "drift", "conflict"]
KINDS: tuple[Kind, ...] = ("pending", "drift", "conflict")
# What a running Test & Compare decides; left alone, neither planned nor reported, until it ends.
TESTED = ("title", "cover")
# Fields YouTube keeps once set; clearing one in the manifest is never planned.
UNCLEARABLE = ("cover", "default_language")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class VideoState(_Model):
    """The three states of one uploaded video.

    `last_applied` is None when none is recorded, `observed` when YouTube no longer has the upload.
    `test` is true while a Test & Compare runs on the video. `problem` says why YouTube
    rejected the upload or failed to process it, if it did.
    """

    video_id: str
    youtube_id: str
    intent: ManagedFields
    last_applied: ManagedFields | None
    observed: ObservableFields | None
    test: bool
    problem: str | None = None


class NewUpload(_Model):
    """A video to upload from its finished file with its intent.

    `replaces` is set for a deliberate re-upload: the current upload, with the reason, that
    becomes history once the new one is up. The old video stays on YouTube. The whole model is
    the basis apply compares, so a changed manifest or file refuses the plan.
    """

    video_id: str
    finished_file: FinishedFile
    intent: ManagedFields
    replaces: PreviousUpload | None = None


class Upload(_Model):
    """A video's upload, named by both IDs."""

    video_id: str
    youtube_id: str


class Rejected(Upload):
    """An upload YouTube rejected or failed to process, and why; upload the video again."""

    problem: str


class Change(_Model):
    """One field of one video that differs.

    A pending change goes from `old` (on YouTube) to `new` (in the manifest); drift went from
    `old` (last applied) to `new` (on YouTube); a conflict has the last applied value as `old`,
    the manifest's as `new` and YouTube's as `observed`. `attention` marks a video becoming
    public or a release date moving.
    """

    field: str
    kind: Kind
    old: object
    new: object
    observed: object = None
    attention: bool = False


class PlannedVideo(Upload):
    """The changes of one video and the states they were worked out from."""

    changes: list[Change]
    basis: VideoState


class Plan(_Model):
    """What would change on the channel; only videos with changes are listed.

    `gone_uploads` lists uploads YouTube no longer has and `rejected` those it rejected or failed to
    process; nothing is planned for either. `uploads` lists
    videos to upload, which only an explicit yes lets apply carry out.
    """

    format_version: Literal[1] = FORMAT_VERSION
    channel_id: str
    videos: list[PlannedVideo]
    gone_uploads: list[Upload]
    uploads: list[NewUpload] = []
    rejected: list[Rejected] = []

    def count(self, kind: Kind) -> int:
        """Return how many changes of a kind the plan holds."""
        return sum(change.kind == kind for video in self.videos for change in video.changes)


def plan(
    channel_id: str,
    states: list[VideoState],
    now: datetime,
    uploads: list[NewUpload] | None = None,
) -> Plan:
    """Compare every video's states and return the plan, with the new uploads given.

    A video being re-uploaded gets no changes planned for its old upload, which it replaces.
    """
    videos: list[PlannedVideo] = []
    gone: list[Upload] = []
    rejected: list[Rejected] = []
    replaced = {new.video_id for new in uploads or [] if new.replaces is not None}
    for state in states:
        if state.video_id in replaced:
            continue
        if state.observed is None:
            gone.append(Upload(video_id=state.video_id, youtube_id=state.youtube_id))
            continue
        if state.problem is not None:
            upload = Upload(video_id=state.video_id, youtube_id=state.youtube_id)
            rejected.append(Rejected(**upload.model_dump(), problem=state.problem))
            continue
        video = _plan_video(state, state.observed, now)
        if video.changes:
            videos.append(video)
    return Plan(
        channel_id=channel_id,
        videos=videos,
        gone_uploads=gone,
        uploads=uploads or [],
        rejected=rejected,
    )


def _plan_video(
    state: VideoState, observed_fields: ObservableFields, now: datetime
) -> PlannedVideo:
    intent = state.intent.model_dump(mode="json")
    if state.last_applied is None:
        # Who changed what cannot be told, so every difference is a conflict.
        # Of what YouTube does not report, nothing is known to be there.
        nothing: dict[str, object] = {"cover": None, "captions": {}}
        observed = observed_fields.model_dump(mode="json") | nothing
        last: dict[str, object] = dict.fromkeys(intent, _UNKNOWN)
    else:
        released = _released(observed_fields, state.last_applied, now)
        last = state.last_applied.model_dump(mode="json")
        # What YouTube does not report is taken to be what was last applied.
        observed = released.model_dump(mode="json") | {name: last[name] for name in UNOBSERVABLE}
    changes: list[Change] = []
    for name in ManagedFields.model_fields:
        if state.test and name in TESTED:
            continue
        change = _compare(name, intent[name], last[name], observed[name])
        # YouTube cannot take these away: a video without covers keeps its last one, and an
        # update that leaves the default language out keeps the one it had. Drift still shows.
        cleared = name in UNCLEARABLE and intent[name] is None
        if change is not None and not (cleared and change.kind == "pending"):
            changes.append(change)
    return PlannedVideo(
        video_id=state.video_id, youtube_id=state.youtube_id, changes=changes, basis=state
    )


def _released(observed: ObservableFields, last: ManagedFields, now: datetime) -> ObservableFields:
    """Return observed state with a release that happened on time read as the expected one.

    Once a scheduled video goes public, YouTube stops reporting its release time.
    """
    release_at = last.release_at
    on_time = release_at is not None and release_at <= now
    if on_time and observed.access == "public" and observed.release_at is None:
        return observed.model_copy(update={"release_at": release_at})
    return observed


def _compare(name: str, intent: object, last: object, observed: object) -> Change | None:
    if intent == observed:
        # Unchanged, or changed the same way on both sides: nothing to do.
        return None
    if last is _UNKNOWN:
        change = Change(field=name, kind="conflict", old=None, new=intent, observed=observed)
    elif observed == last:
        change = Change(field=name, kind="pending", old=last, new=intent)
    elif intent == last:
        change = Change(field=name, kind="drift", old=last, new=observed)
    else:
        change = Change(field=name, kind="conflict", old=last, new=intent, observed=observed)
    return change.model_copy(update={"attention": _attention(change) is not None})


def _attention(change: Change) -> str | None:
    """Return why a change must not go unnoticed, if it must not."""
    if change.field == "access" and change.new == "public":
        return "goes public"
    if change.field == "release_at":
        return "release date moves"
    return None


def describe(plan: Plan) -> str:
    """Return the plan as text for people."""
    if not plan.videos and not plan.gone_uploads and not plan.uploads and not plan.rejected:
        return "no changes: YouTube matches the manifests"
    lines = [_describe_upload(upload) for upload in plan.uploads]
    lines += [
        f"{upload.video_id} ({upload.youtube_id}): YouTube no longer has this upload"
        for upload in plan.gone_uploads
    ]
    lines += [
        f"{upload.video_id} ({upload.youtube_id}): YouTube {upload.problem}"
        for upload in plan.rejected
    ]
    for video in plan.videos:
        lines.append(f"{video.video_id} ({video.youtube_id})")
        lines += [_describe(change) for change in video.changes]
    counts = [f"{kind} {plan.count(kind)}" for kind in KINDS]
    if plan.uploads:
        counts.append(f"new uploads {len(plan.uploads)}")
    lines.append(", ".join(counts))
    return "\n".join(lines)


def _describe_upload(upload: NewUpload) -> str:
    what = "new upload" if upload.replaces is None else "re-upload"
    line = f"+ {what} {upload.video_id}: {upload.finished_file.path} «{upload.intent.title}»"
    if upload.replaces is not None:
        line += f" (replaces {upload.replaces.youtube_id}: {upload.replaces.reason})"
    return line


def _describe(change: Change) -> str:
    if change.kind == "conflict":
        values = (
            f"last applied {_value(change.old)}, manifest {_value(change.new)}, "
            f"YouTube {_value(change.observed)}"
        )
    else:
        values = f"{_value(change.old)} -> {_value(change.new)}"
    reason = _attention(change)
    mark, note = ("!", f"  ({reason})") if reason else (" ", "")
    return f"{mark} {change.kind:<9} {change.field}: {values}{note}"


def _value(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)
