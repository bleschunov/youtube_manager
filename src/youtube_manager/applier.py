"""Apply: carry out the pending changes of a saved plan on YouTube.

A plan is applied only as it was approved: apply gathers the states again and refuses when any
planned video's states differ from those the plan was made from. Drift and conflicts are never
applied. Each video with pending changes gets one videos.update with its complete snippet and
status; a failure is recorded and the others go on, except when the quota is spent.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pydantic import ValidationError

from youtube_manager import last_applied, states
from youtube_manager.errors import UserError
from youtube_manager.planner import Plan, PlannedVideo
from youtube_manager.youtube import YouTubeError

if TYPE_CHECKING:
    from datetime import datetime

    from youtube_manager.managed import ManagedFields
    from youtube_manager.store import Repository
    from youtube_manager.youtube import YouTube


@dataclass
class Applied:
    """What apply did: videos updated, videos YouTube refused and videos not tried."""

    applied: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    not_attempted: list[str] = field(default_factory=list)


def load(text: str) -> Plan:
    """Return a plan saved by `plan --out`."""
    try:
        return Plan.model_validate_json(text)
    except ValidationError as error:
        msg = "the plan file is not a plan saved by `youtube-manager plan --out`"
        raise UserError(msg) from error


def apply(
    repo: Repository, youtube: YouTube, plan: Plan, now: datetime, chosen: list[str] | None = None
) -> Applied:
    """Apply the plan's pending changes, to the chosen videos only when some are named."""
    videos = _choose(plan, chosen)
    current = {state.video_id: state for state in states.gather(repo, youtube)}
    changed = [video.video_id for video in videos if current.get(video.video_id) != video.basis]
    if changed:
        msg = (
            f"the manifest or YouTube changed since the plan was made ({', '.join(changed)}); "
            "make a new plan"
        )
        raise UserError(msg)
    result = Applied()
    updates = [update for video in videos if (update := _update(video)) is not None]
    for index, update in enumerate(updates):
        try:
            _apply_update(repo, youtube, update, now)
        except UserError as error:
            result.failed[update.video_id] = str(error)
            if isinstance(error, YouTubeError) and error.reason == "quotaExceeded":
                result.not_attempted = [later.video_id for later in updates[index + 1 :]]
                break
        else:
            result.applied.append(update.video_id)
    return result


def _choose(plan: Plan, chosen: list[str] | None) -> list[PlannedVideo]:
    if chosen is None:
        return plan.videos
    planned = {video.video_id for video in plan.videos}
    unknown = [video_id for video_id in chosen if video_id not in planned]
    if unknown:
        msg = f"not in the plan: {', '.join(unknown)}"
        raise UserError(msg)
    return [video for video in plan.videos if video.video_id in chosen]


@dataclass(frozen=True)
class _Update:
    """One video's update: what YouTube is to hold and the last applied state after it."""

    video_id: str
    youtube_id: str
    target: ManagedFields
    last_applied: last_applied.LastApplied


def _update(video: PlannedVideo) -> _Update | None:
    """Return the update a video's pending changes call for; drift and conflicts are left be."""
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
    state = last.model_dump() | pending | {"youtube_id": video.youtube_id}
    return _Update(
        video.video_id,
        video.youtube_id,
        observed.model_copy(update=pending),
        last_applied.LastApplied.model_validate(state),
    )


def _apply_update(repo: Repository, youtube: YouTube, update: _Update, now: datetime) -> None:
    if update.target.default_audio_language is None:
        msg = (
            "default_audio_language is not set; YouTube sets en-US when an update leaves it out, "
            "so set it in the manifest"
        )
        raise UserError(msg)
    youtube.update(update.youtube_id, update.target, now)
    last_applied.write(repo, update.video_id, update.last_applied)
