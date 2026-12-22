"""The shared sources list: every raw recording, in one file at the data repository's root."""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from youtube_manager.manifest import NonEmptyStr, problem_from
from youtube_manager.problems import Problem

SOURCES_FILE = "sources.json"


class Source(BaseModel):
    """A raw recording, named by an ID that videos refer to, with its path on the media drive."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    id: NonEmptyStr
    path: NonEmptyStr


class SourcesList(BaseModel):
    """The sources list. Unknown fields are errors."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    format_version: Literal[1]
    sources: list[Source]


def parse(text: str | None) -> tuple[dict[str, Source], list[Problem]]:
    """Return the sources by ID and every problem with the list; no file means no sources."""
    if text is None:
        return {}, []
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        return {}, [Problem(SOURCES_FILE, SOURCES_FILE, f"is not valid JSON: {error}")]
    try:
        parsed = SourcesList.model_validate(data)
    except ValidationError as error:
        return {}, [problem_from(SOURCES_FILE, detail) for detail in error.errors()]
    by_id: dict[str, Source] = {}
    problems: list[Problem] = []
    for index, source in enumerate(parsed.sources):
        if source.id in by_id:
            problem = f"source {source.id!r} is already listed"
            problems.append(Problem(SOURCES_FILE, f"sources.{index}.id", problem))
        by_id.setdefault(source.id, source)
    return by_id, problems
