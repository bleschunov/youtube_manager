"""The managed fields of a video in one shape, so intent, last applied and observed state compare.

Values are in the manifest's terms, not YouTube's: a private video scheduled to go out is
`access: public` with `release_at` set, and the description is the full text YouTube holds,
chapters included.
"""

import hashlib
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from youtube_manager import description
from youtube_manager.manifest import IsoDateTime

if TYPE_CHECKING:
    from youtube_manager.manifest import Manifest
    from youtube_manager.store import Repository


class ObservableFields(BaseModel):
    """The managed fields YouTube reports, so they can be observed and compared three ways."""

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


# Managed fields YouTube does not report: it is taken to hold what was last applied.
UNOBSERVABLE = ("cover", "captions")


class ManagedFields(ObservableFields):
    """What the tool keeps in step on YouTube for one video.

    `cover` is the checksum of the active cover: YouTube never returns the uploaded file, so a
    cover change is told by comparing it with the last applied one. `captions` maps each
    language to the checksum of its captions file, compared the same way, as reading tracks
    back costs too much quota.
    """

    cover: str | None
    captions: dict[str, str]


def observable(fields: ManagedFields) -> ObservableFields:
    """Return the managed fields YouTube reports, leaving out cover, captions and the rest."""
    return ObservableFields.model_validate(
        fields.model_dump(include=set(ObservableFields.model_fields))
    )


def checksum(content: bytes) -> str:
    """Return the checksum a file is compared by."""
    return hashlib.sha256(content).hexdigest()


def covers_and_captions(repo: Repository, manifest: Manifest) -> tuple[str | None, dict[str, str]]:
    """Return the checksum of a manifest's active cover and of each language's captions file."""
    cover = None if manifest.active_cover is None else manifest.covers[manifest.active_cover]
    captions = {
        track.language: checksum(repo.text_file(manifest.video_id, track.file).read_bytes())
        for track in manifest.captions
    }
    return (None if cover is None else cover.sha256), captions


def intent(repo: Repository, manifest: Manifest) -> ManagedFields:
    """Return what a manifest says YouTube should hold, its texts read from the repository."""
    text = repo.text_file(manifest.video_id, manifest.description_file).read_text(encoding="utf-8")
    cover, captions = covers_and_captions(repo, manifest)
    return ManagedFields(
        title=manifest.titles[manifest.active_title],
        description=description.render(text, manifest.chapters),
        tags=manifest.tags,
        category_id=manifest.category_id,
        default_language=manifest.default_language,
        default_audio_language=manifest.default_audio_language,
        access=manifest.access,
        release_at=manifest.release_at,
        license=manifest.license,
        embeddable=manifest.embeddable,
        made_for_kids=manifest.made_for_kids,
        cover=cover,
        captions=captions,
    )
