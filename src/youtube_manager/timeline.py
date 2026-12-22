"""OpenTimelineIO timelines, read as the JSON they are stored in (ADR 0005).

The opentimelineio package has no wheels for this Python, and the native `.otio` format is
plain JSON in which every object names its `OTIO_SCHEMA`, so the few parts needed are read here.
"""

import json
import unicodedata
from urllib.parse import unquote


class TimelineError(Exception):
    """A timeline that cannot be read; the message says why."""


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


def used_files(text: str) -> set[str]:
    """Return every media path the clips of a timeline refer to, normalised.

    Raises:
        TimelineError: the timeline is not valid JSON or a clip cannot be read.
    """
    try:
        data: object = json.loads(text)
    except json.JSONDecodeError as error:
        msg = f"is not valid JSON: {error}"
        raise TimelineError(msg) from error
    found: set[str] = set()
    _collect(data, found)
    return found


# Media reference schemas that point at no file.
_NO_FILE = ("MissingReference.", "GeneratorReference.")
# The field holding the file, by media reference schema.
_FILE_FIELD = {"ExternalReference.": "target_url", "ImageSequenceReference.": "target_url_base"}


def _collect(node: object, found: set[str]) -> None:
    if isinstance(node, list):
        for child in node:
            _collect(child, found)
        return
    if not isinstance(node, dict):
        return
    if _schema(node).startswith("Clip."):
        file = _file_of(node)
        if file is not None:
            found.add(normalise(file))
        return
    for value in node.values():
        _collect(value, found)


def _schema(node: dict[str, object]) -> str:
    return str(node.get("OTIO_SCHEMA", ""))


def _file_of(clip: dict[str, object]) -> str | None:
    reference = _active_reference(clip)
    schema = _schema(reference)
    if schema.startswith(_NO_FILE):
        return None
    for prefix, field in _FILE_FIELD.items():
        if schema.startswith(prefix) and isinstance(reference.get(field), str):
            return str(reference[field])
    msg = f"clip {clip.get('name')!r} has an unknown media reference {schema!r}"
    raise TimelineError(msg)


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


def rational_time(frames: float, rate: float) -> dict[str, object]:
    """Return an OpenTimelineIO time: a number of frames at a frame rate."""
    return {"OTIO_SCHEMA": "RationalTime.1", "value": float(frames), "rate": float(rate)}


def time_range(start: float, duration: float, rate: float) -> dict[str, object]:
    """Return an OpenTimelineIO time range, in frames at a frame rate."""
    return {
        "OTIO_SCHEMA": "TimeRange.1",
        "start_time": rational_time(start, rate),
        "duration": rational_time(duration, rate),
    }


def clip(name: str, path: str, source_range: dict[str, object]) -> dict[str, object]:
    """Return a clip of a stretch of one media file."""
    return {
        "OTIO_SCHEMA": "Clip.2",
        "metadata": {},
        "name": name,
        "source_range": source_range,
        "effects": [],
        "markers": [],
        "enabled": True,
        "media_references": {
            "DEFAULT_MEDIA": {
                "OTIO_SCHEMA": "ExternalReference.1",
                "metadata": {},
                "name": "",
                "available_range": None,
                "available_image_bounds": None,
                "target_url": path,
            }
        },
        "active_media_reference_key": "DEFAULT_MEDIA",
    }


def gap(source_range: dict[str, object]) -> dict[str, object]:
    """Return a stretch of a track with nothing in it."""
    return {
        "OTIO_SCHEMA": "Gap.1",
        "metadata": {},
        "name": "",
        "source_range": source_range,
        "effects": [],
        "markers": [],
        "enabled": True,
    }


def track(name: str, kind: str, children: list[dict[str, object]]) -> dict[str, object]:
    """Return a video or audio track holding clips and gaps in order."""
    return {
        "OTIO_SCHEMA": "Track.1",
        "metadata": {},
        "name": name,
        "source_range": None,
        "effects": [],
        "markers": [],
        "enabled": True,
        "kind": kind,
        "children": children,
    }
