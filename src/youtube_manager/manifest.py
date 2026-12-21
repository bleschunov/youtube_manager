"""The manifest schema: the description of one video, with a format version."""

import json
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationError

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


class Manifest(BaseModel):
    """One video. Unknown fields are errors, so a typo never passes silently."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    format_version: Literal[1]
    video_id: NonEmptyStr
    title: NonEmptyStr
    description_file: NonEmptyStr
    tags: list[NonEmptyStr]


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
        },
    )


def dump(manifest: Manifest) -> dict[str, object]:
    """Return the manifest as JSON data."""
    return manifest.model_dump(mode="json")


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
        return [_problem(video, detail) for detail in error.errors()]


def _problem(video: str, detail: ErrorDetails) -> Problem:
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
