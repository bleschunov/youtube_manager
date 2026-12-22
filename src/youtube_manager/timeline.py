"""OpenTimelineIO timelines, read as the JSON they are stored in (ADR 0005).

The opentimelineio package has no wheels for this Python, and the native `.otio` format is
plain JSON in which every object names its `OTIO_SCHEMA`, so the few parts needed are read here.
"""

import json
import unicodedata
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


class TimelineError(Exception):
    """A timeline that cannot be read; the message says why."""


class NeedsMediaRootError(TimelineError):
    """A timeline refers to a file by an absolute path and no media root is given."""


class OutsideMediaRootError(TimelineError):
    """A timeline refers to a file by an absolute path outside the media root."""


def empty(name: str) -> dict[str, object]:
    """Return an OpenTimelineIO timeline with no tracks."""
    return with_tracks(name, [])


def with_tracks(name: str, tracks: list[dict[str, object]]) -> dict[str, object]:
    """Return an OpenTimelineIO timeline holding the given tracks."""
    return {
        "OTIO_SCHEMA": "Timeline.1",
        "metadata": {},
        "name": name,
        "global_start_time": None,
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "metadata": {},
            "name": "tracks",
            "source_range": None,
            "effects": [],
            "markers": [],
            "enabled": True,
            "children": tracks,
        },
    }


def normalise(path: str) -> str:
    """Return a path in one spelling: URL escapes decoded, Unicode composed (macOS decomposes)."""
    return unicodedata.normalize("NFC", unquote(path))


@dataclass
class Used:
    """The media paths a timeline's clips use, and the references that name no media path."""

    files: set[str] = field(default_factory=set)
    # Why each absolute reference outside the media root names no media path.
    outside: list[str] = field(default_factory=list)
    # Whether some reference is absolute and there was no media root to resolve it against.
    needs_media_root: bool = False


def used_files(text: str, media_root: Path | None) -> Used:
    """Return every media path the clips of a timeline refer to, normalised.

    Absolute references are made relative to the media root.

    Raises:
        TimelineError: the timeline is not valid JSON or a clip cannot be read.
    """
    used = Used()
    for name, reference in _references(_load(text)):
        schema = _schema(reference)
        if schema.startswith("ExternalReference."):
            try:
                used.files.add(media_path(_target_url(name, reference), media_root, name))
            except NeedsMediaRootError:
                used.needs_media_root = True
            except OutsideMediaRootError as error:
                used.outside.append(str(error))
        elif schema.startswith("ImageSequenceReference.") and isinstance(
            reference.get("target_url_base"), str
        ):
            used.files.add(normalise(str(reference["target_url_base"])))
        elif not schema.startswith(_NO_FILE):
            msg = f"clip {name!r} has an unknown media reference {schema!r}"
            raise TimelineError(msg)
    return used


def from_plan(text: str, media_root: Path | None) -> tuple[dict[str, object], list[str]]:
    """Return an OpenTimelineIO edit plan as a timeline, and the media paths its clips use.

    The plan is kept as it is, except that absolute file references become media paths.

    Raises:
        TimelineError: the plan is not an OpenTimelineIO timeline, or a clip uses something
            other than a file under the media root or a generator.
    """
    data = _timeline_document(text)
    used: list[str] = []
    outside: list[str] = []
    for name, reference in _references(data):
        try:
            path = _plan_file(name, reference, media_root)
        except OutsideMediaRootError as error:
            outside.append(str(error))
            continue
        if path is not None and path not in used:
            used.append(path)
    if outside:
        msg = "; ".join([*outside, "move the files under it, point the plan at them and rerun"])
        raise TimelineError(msg)
    return data, used


def _timeline_document(text: str) -> dict[str, object]:
    data = _load(text)
    if not isinstance(data, dict):
        msg = "is not an OpenTimelineIO timeline"
        raise TimelineError(msg)
    if not _schema(data).startswith("Timeline."):
        msg = f"is not an OpenTimelineIO timeline: its schema is {_schema(data)!r}"
        raise TimelineError(msg)
    tracks = data.get("tracks")
    if not isinstance(tracks, dict) or not _schema(tracks).startswith("Stack."):
        msg = "has no tracks stack"
        raise TimelineError(msg)
    return data


def _plan_file(name: str, reference: dict[str, object], media_root: Path | None) -> str | None:
    """Return the media path a plan's clip uses, None for a generator; absolute ones rewritten."""
    schema = _schema(reference)
    if schema.startswith("ExternalReference."):
        url = _target_url(name, reference)
        path = media_path(url, media_root, name)
        if _is_absolute(url):
            reference["target_url"] = path
        return path
    if schema.startswith("GeneratorReference."):
        return None
    if schema.startswith("MissingReference."):
        msg = f"clip {name!r} has a missing media reference"
    elif schema.startswith("ImageSequenceReference."):
        msg = f"clip {name!r} uses an image sequence, which cannot be listed as one file"
    else:
        msg = f"clip {name!r} has an unknown media reference {schema!r}"
    raise TimelineError(msg)


def media_path(url: str, media_root: Path | None, clip: str) -> str:
    """Return the media path a file reference names: relative to the media root, normalised.

    A reference may be a relative path, an absolute one or a `file://` URL, percent-encoded.

    Raises:
        NeedsMediaRootError: the reference is absolute and there is no media root.
        TimelineError: the reference is not a file, or lies outside the media root.
    """
    path = PurePosixPath(normalise(_file_path(url, clip)))
    if not path.is_absolute():
        return path.as_posix()
    if media_root is None:
        msg = f"clip {clip!r} uses {url!r}, an absolute path; give the media root it is under"
        raise NeedsMediaRootError(msg)
    root = PurePosixPath(normalise(media_root.as_posix()))
    if not path.is_relative_to(root):
        shown = path.as_posix()
        msg = f"clip {clip!r} uses {shown!r}, which is outside the media root {media_root}"
        raise OutsideMediaRootError(msg)
    return path.relative_to(root).as_posix()


def _file_path(url: str, clip: str) -> str:
    parts = urlsplit(url)
    if parts.scheme == "file" and parts.netloc in {"", "localhost"}:
        return parts.path
    if len(parts.scheme) > 1:  # one letter is a Windows drive, not a scheme
        msg = f"clip {clip!r} uses {url!r}, which is not a file"
        raise TimelineError(msg)
    return url


def _is_absolute(url: str) -> bool:
    return url.startswith(("file:", "/"))


def _load(text: str) -> object:
    try:
        data: object = json.loads(text)
    except json.JSONDecodeError as error:
        msg = f"is not valid JSON: {error}"
        raise TimelineError(msg) from error
    return data


# Media reference schemas that point at no file.
_NO_FILE = ("MissingReference.", "GeneratorReference.")


def _references(node: object) -> Iterator[tuple[str, dict[str, object]]]:
    """Yield the name and active media reference of every clip, however deeply nested."""
    if isinstance(node, list):
        for child in node:
            yield from _references(child)
    elif isinstance(node, dict):
        if _schema(node).startswith("Clip."):
            yield str(node.get("name")), _active_reference(node)
            return
        for value in node.values():
            yield from _references(value)


def _schema(node: dict[str, object]) -> str:
    return str(node.get("OTIO_SCHEMA", ""))


def _target_url(clip: str, reference: dict[str, object]) -> str:
    url = reference.get("target_url")
    if not isinstance(url, str) or not url:
        msg = f"clip {clip!r} has no target_url"
        raise TimelineError(msg)
    return url


def _active_reference(clip: dict[str, object]) -> dict[str, object]:
    if "media_reference" in clip:  # Clip.1 has a single reference
        references: object = {None: clip["media_reference"]}
        key: object = None
    else:
        references = clip.get("media_references")
        key = clip.get("active_media_reference_key", "DEFAULT_MEDIA")
    if not isinstance(references, dict) or not isinstance(references.get(key), dict):
        msg = f"clip {clip.get('name')!r} has no media reference {key!r}"
        raise TimelineError(msg)
    reference: dict[str, object] = references[key]
    return reference
