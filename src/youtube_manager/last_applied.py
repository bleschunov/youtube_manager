"""The last applied state: what the tool last knew YouTube to hold for each video.

Kept as `videos/<video-id>/last_applied.json`, written by import and apply and never edited by
hand. Plan compares it with intent and observed state: the manifest differing from it is a
pending change, YouTube differing from it is drift, both differing in different ways a conflict.
"""

from typing import TYPE_CHECKING, Literal

from pydantic import Field, ValidationError

from youtube_manager.errors import UserError
from youtube_manager.managed import ManagedFields
from youtube_manager.store import write_json

if TYPE_CHECKING:
    from youtube_manager.store import Repository

LAST_APPLIED_FILE = "last_applied.json"
FORMAT_VERSION: Literal[1] = 1


class LastApplied(ManagedFields):
    """The managed fields last applied to one upload.

    `caption_ids` maps each language to the ID of the captions track apply made for it, so
    apply touches only its own tracks; tracks found at import are not listed.
    """

    format_version: Literal[1] = FORMAT_VERSION
    youtube_id: str
    caption_ids: dict[str, str] = Field(default_factory=dict)


def read(repo: Repository, video_id: str) -> LastApplied | None:
    """Return the last applied state of a video, or None when nothing was applied yet."""
    path = repo.text_file(video_id, LAST_APPLIED_FILE)
    if not path.is_file():
        return None
    try:
        return LastApplied.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as error:
        msg = f"{video_id}: {LAST_APPLIED_FILE} is invalid; it is written by import and apply only"
        raise UserError(msg) from error


def write(repo: Repository, video_id: str, state: LastApplied) -> None:
    """Record the last applied state of a video."""
    data = state.model_dump(mode="json")
    header = {key: data.pop(key) for key in ("format_version", "youtube_id")}
    write_json(repo.text_file(video_id, LAST_APPLIED_FILE), header | data)
