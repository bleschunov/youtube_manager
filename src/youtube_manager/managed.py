"""The managed fields of a video in one shape, so intent, last applied and observed state compare.

Values are in the manifest's terms, not YouTube's: a private video scheduled to go out is
`access: public` with `release_at` set, and the description is the full text YouTube holds,
chapters included.
"""

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from youtube_manager import description
from youtube_manager.manifest import IsoDateTime

if TYPE_CHECKING:
    from youtube_manager.manifest import Manifest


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


def intent(manifest: Manifest, description_text: str) -> ManagedFields:
    """Return what a manifest says YouTube should hold, its description file given as text."""
    return ManagedFields(
        title=manifest.titles[manifest.active_title],
        description=description.render(description_text, manifest.chapters),
        tags=manifest.tags,
        category_id=manifest.category_id,
        default_language=manifest.default_language,
        default_audio_language=manifest.default_audio_language,
        access=manifest.access,
        release_at=manifest.release_at,
        license=manifest.license,
        embeddable=manifest.embeddable,
        made_for_kids=manifest.made_for_kids,
    )
