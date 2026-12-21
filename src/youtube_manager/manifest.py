"""The manifest schema: the description of one video, with a format version."""

import json
import re
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationError, model_validator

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


class FinishedFile(BaseModel):
    """A media file referred to by its path relative to the media root and its checksum."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    path: MediaPath
    sha256: Sha256


class Origin(BaseModel):
    """A source or another video that a video was made from."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    source: NonEmptyStr | None = None
    video: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _names_exactly_one(self) -> Self:
        if (self.source is None) == (self.video is None):
            msg = "must name exactly one of source or video"
            raise ValueError(msg)
        return self


class Asset(BaseModel):
    """Anything other than origins that went into a video, such as music, by its media path."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    path: NonEmptyStr


class Manifest(BaseModel):
    """One video. Unknown fields are errors, so a typo never passes silently."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    format_version: Literal[1]
    video_id: NonEmptyStr
    title: NonEmptyStr
    description_file: NonEmptyStr
    tags: list[NonEmptyStr]
    origins: list[Origin]
    assets: list[Asset]
    # The OpenTimelineIO file next to the manifest; null marks a video that has none (ADR 0005).
    timeline: NonEmptyStr | None
    finished_file: FinishedFile | None = None


def new_manifest(video_id: str, title: str) -> Manifest | list[Problem]:
    """Return the manifest of a freshly created video, or the problems with what was given."""
    return validate(
        video_id,
        {
            "format_version": FORMAT_VERSION,
            "video_id": video_id,
            "title": title,
            "description_file": "description.md",
            "tags": [],
            "origins": [],
            "assets": [],
            "timeline": "timeline.otio",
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
