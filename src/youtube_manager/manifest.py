"""The manifest schema: the description of one video, with a format version."""

import json
import re
from datetime import date
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    Strict,
    ValidationError,
    model_validator,
)

from youtube_manager.problems import WHOLE_MANIFEST, Problem

if TYPE_CHECKING:
    from pydantic_core import ErrorDetails

FORMAT_VERSION = 1


def _not_blank(value: str) -> str:
    if not value.strip():
        msg = "must not be empty"
        raise ValueError(msg)
    return value


NonEmptyStr = Annotated[str, AfterValidator(_not_blank)]
# Dates and times are ISO strings in JSON, so they are parsed leniently from text.
IsoDate = Annotated[date, Strict(strict=False)]
IsoDateTime = Annotated[AwareDatetime, Strict(strict=False)]
YouTubeId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{11}$")]
Language = Annotated[str, Field(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")]
# MM:SS or H:MM:SS, as YouTube shows chapter starts in a description.
Timestamp = Annotated[str, Field(pattern=r"^(\d+:)?[0-5]?\d:[0-5]\d$")]


def _inside_media_root(value: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        msg = "must be a path inside the media root"
        raise ValueError(msg)
    return value


MediaPath = Annotated[NonEmptyStr, AfterValidator(_inside_media_root)]


def _sha256_digest(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        msg = "must be 64 lowercase hexadecimal digits"
        raise ValueError(msg)
    return value


Sha256 = Annotated[str, AfterValidator(_sha256_digest)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class FinishedFile(_Strict):
    """A media file referred to by its path relative to the media root and its checksum."""

    path: MediaPath
    sha256: Sha256


class Origin(_Strict):
    """A source or another video that a video was made from."""

    source: NonEmptyStr | None = None
    video: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _names_exactly_one(self) -> Self:
        if (self.source is None) == (self.video is None):
            msg = "must name exactly one of source or video"
            raise ValueError(msg)
        return self


class Asset(_Strict):
    """Anything other than origins that went into a video, such as music, by its media path."""

    path: NonEmptyStr


class Chapter(_Strict):
    """One chapter, rendered into the description as `start title`."""

    start: Timestamp
    title: NonEmptyStr


class Captions(_Strict):
    """A captions track kept in the video's folder."""

    language: Language
    file: NonEmptyStr


class Upload(_Strict):
    """The current appearance of the video on YouTube."""

    youtube_id: YouTubeId
    uploaded_on: IsoDate


class PreviousUpload(Upload):
    """An upload the current one replaced, kept as history."""

    reason: NonEmptyStr


class Manifest(_Strict):
    """One video. Unknown fields are errors, so a typo never passes silently."""

    format_version: Literal[1]
    video_id: NonEmptyStr
    kind: Literal["long", "short"]
    old_name: NonEmptyStr | None
    titles: list[NonEmptyStr]
    active_title: int
    covers: list[FinishedFile]
    active_cover: int | None
    test: bool
    description_file: NonEmptyStr
    chapters: list[Chapter]
    tags: list[NonEmptyStr]
    origins: list[Origin]
    assets: list[Asset]
    # The OpenTimelineIO file next to the manifest; null marks a video that has none (ADR 0005).
    timeline: NonEmptyStr | None
    captions: list[Captions]
    transcript_file: NonEmptyStr | None
    access: Literal["private", "unlisted", "public"]
    release_at: IsoDateTime | None
    category_id: Annotated[str, Field(pattern=r"^\d+$")]
    default_language: Language | None
    default_audio_language: Language | None
    license: Literal["youtube", "creativeCommon"]
    embeddable: bool
    made_for_kids: bool
    upload: Upload | None
    previous_uploads: list[PreviousUpload]
    finished_file: FinishedFile | None = None


def new_manifest(
    video_id: str, title: str, kind: Literal["long", "short"]
) -> Manifest | list[Problem]:
    """Return the manifest of a freshly created video, or the problems with what was given."""
    return validate(
        video_id,
        {
            "format_version": FORMAT_VERSION,
            "video_id": video_id,
            "kind": kind,
            "old_name": None,
            "titles": [title],
            "active_title": 0,
            "covers": [],
            "active_cover": None,
            "test": False,
            "description_file": "description.md",
            "chapters": [],
            "tags": [],
            "origins": [],
            "assets": [],
            "timeline": "timeline.otio",
            "captions": [],
            "transcript_file": None,
            "access": "private",
            "release_at": None,
            "category_id": "22",  # People & Blogs, YouTube's default
            "default_language": None,
            "default_audio_language": None,
            "license": "youtube",
            "embeddable": True,
            "made_for_kids": False,
            "upload": None,
            "previous_uploads": [],
        },
    )


def dump(manifest: Manifest) -> dict[str, object]:
    """Return the manifest as JSON data."""
    return manifest.model_dump(mode="json", exclude_unset=True)


def parse(video: str, text: str) -> Manifest | list[Problem]:
    """Parse and validate manifest text, returning the manifest or every problem found."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        return [Problem(video, WHOLE_MANIFEST, f"is not valid JSON: {error}")]
    return validate(video, data)


def validate(video: str, data: object) -> Manifest | list[Problem]:
    """Validate manifest data, returning the manifest or every problem found."""
    try:
        return Manifest.model_validate(data)
    except ValidationError as error:
        return [problem_from(video, detail) for detail in error.errors()]


def problem_from(video: str, detail: ErrorDetails) -> Problem:
    """Turn one pydantic error into a problem naming the field and what is wrong."""
    field = ".".join(str(part) for part in detail["loc"]) or WHOLE_MANIFEST
    match detail["type"]:
        case "value_error":
            problem = str(detail.get("ctx", {}).get("error", detail["msg"]))
        case "extra_forbidden":
            problem = "unknown field"
        case "missing":
            problem = "is required"
        case _:
            problem = detail["msg"][0].lower() + detail["msg"][1:]
    return Problem(video, field, problem)
