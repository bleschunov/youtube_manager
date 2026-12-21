"""The managed fields of a video in one shape, so intent, last applied and observed state compare.

Values are in the manifest's terms, not YouTube's: a private video scheduled to go out is
`access: public` with `release_at` set, and the description is the full text YouTube holds,
chapters included.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from youtube_manager.manifest import IsoDateTime


class ManagedFields(BaseModel):
    """What the tool keeps in step on YouTube for one video."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    title: str
    description: str
    tags: list[str]
    category_id: str
    default_language: str | None
    default_audio_language: str | None
    access: Literal["private", "unlisted", "public"]
    release_at: IsoDateTime | None
    license: Literal["youtube", "creativeCommon"]
    embeddable: bool
    made_for_kids: bool
