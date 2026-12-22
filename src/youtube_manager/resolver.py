"""Resolve drift: accept YouTube's value into the manifest, or restore the manifest's value.

Accepting writes the observed value into the manifest and the last applied state, so the field
is in step again. A description is written back into its text file, with a chapter list YouTube
would show turned into the placeholder and the manifest's chapters. Restoring records the
observed value as last applied, which turns the field into a pending change from YouTube's value
to the manifest's: plan and apply then carry it out like any other change.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from youtube_manager import description, last_applied, manifest as manifest_schema, planner
from youtube_manager.check import changed_manifest_problems
from youtube_manager.errors import UserError

if TYPE_CHECKING:
    from datetime import datetime

    from youtube_manager.planner import VideoState
    from youtube_manager.store import Repository

type How = Literal["accept", "restore"]

# Fields that check judges together, so accepting one alone may leave a broken manifest.
PAIRS = (("access", "release_at"),)


@dataclass
class Resolved:
    """The fields of one video accepted or restored."""

    video_id: str
    accepted: list[str] = field(default_factory=list)
    restored: list[str] = field(default_factory=list)


def resolve(  # noqa: PLR0913 - the video, its states and what to do with them
    repo: Repository,
    channel_id: str,
    state: VideoState,
    *,
    fields: list[str],
    how: How,
    now: datetime,
) -> Resolved:
    """Accept or restore the named drifted fields of a video, all of them when none are named."""
    video_id = state.video_id
    last = last_applied.read(repo, video_id)
    if state.observed is None:
        msg = f"{video_id}: YouTube no longer has upload {state.youtube_id}"
        raise UserError(msg)
    if last is None:
        msg = f"{video_id} has no last applied state, so drift cannot be told; import it again"
        raise UserError(msg)
    drifted = _drifted(channel_id, state, now)
    if not drifted:
        msg = f"{video_id} has no drift"
        raise UserError(msg)
    unknown = [name for name in fields if name not in drifted]
    if unknown:
        msg = f"{video_id} has no drift in: {', '.join(unknown)}"
        raise UserError(msg)
    observed = {name: drifted[name] for name in fields or drifted}
    if how == "accept":
        _accept(repo, video_id, observed)
    state_data = last.model_dump(mode="json") | observed
    last_applied.write(repo, video_id, last_applied.LastApplied.model_validate(state_data))
    result = Resolved(video_id)
    (result.accepted if how == "accept" else result.restored).extend(observed)
    return result


def _drifted(channel_id: str, state: VideoState, now: datetime) -> dict[str, object]:
    """Return YouTube's value of every field that drifted or conflicts, in plan order."""
    plan = planner.plan(channel_id, [state], now)
    return {
        change.field: change.new if change.kind == "drift" else change.observed
        for video in plan.videos
        for change in video.changes
        if change.kind != "pending"
    }


def _accept(repo: Repository, video_id: str, observed: dict[str, object]) -> None:
    """Write YouTube's values into the manifest, refusing before writing if check would fail."""
    manifest = manifest_schema.parse(video_id, repo.read_manifest_text(video_id))
    if isinstance(manifest, list):  # pragma: no cover - states are gathered only after check
        raise UserError("; ".join(str(problem) for problem in manifest))
    data = manifest_schema.dump(manifest)
    text = repo.text_file(video_id, manifest.description_file).read_text(encoding="utf-8")
    for name, value in observed.items():
        if name == "title":
            titles = list(manifest.titles)
            titles[manifest.active_title] = str(value)
            data["titles"] = titles
        elif name == "description":
            text, chapters = description.unrender(str(value))
            data["chapters"] = [chapter.model_dump() for chapter in chapters]
        else:
            data[name] = value
    updated = manifest_schema.validate(video_id, data)
    if isinstance(updated, list):  # pragma: no cover - YouTube's values fit the schema
        raise UserError("; ".join(str(problem) for problem in updated))
    problems = changed_manifest_problems(repo, updated, text)
    if problems:
        found = "; ".join(f"{problem.field}: {problem.problem}" for problem in problems)
        msg = (
            f"{video_id}: accepting these fields alone would leave the manifest with problems "
            f"({found})"
        )
        pairs = [pair for pair in PAIRS if len(set(pair) & observed.keys()) == 1]
        if pairs:
            msg += "; " + "; ".join(f"accept {a} and {b} together" for a, b in pairs)
        raise UserError(msg)
    if "description" in observed:
        repo.write_text(video_id, manifest.description_file, text)
    repo.write_manifest(updated)
