"""CMX 3600 edit decision lists, the plain-text edit plan editors export, read as timelines.

Only what can be read without guessing is converted: cuts between stretches of files named by
`* SOURCE FILE:` comments, and black. Dissolves, wipes, speed changes, drop-frame timecode and
lines of any other kind make the whole list unreadable, so a half-right timeline is never made.
"""

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from youtube_manager import timeline

if TYPE_CHECKING:
    from collections.abc import Callable

_TIMECODE = r"(\d{2}):(\d{2}):(\d{2}):(\d{2})"
_EVENT = re.compile(
    rf"(?P<number>\d+)\s+(?P<reel>\S+)\s+(?P<channels>\S+)\s+(?P<transition>\S+)"
    rf"(?:\s+\d+)?\s+(?P<times>{_TIMECODE}\s+{_TIMECODE}\s+{_TIMECODE}\s+{_TIMECODE})"
)
_SOURCE_FILE = "* SOURCE FILE:"
_CLIP_NAME = "* FROM CLIP NAME:"
_BLACK = frozenset({"BL", "BLK", "BLACK"})


class EditPlanError(Exception):
    """An edit plan that cannot be read without guessing; the message says why."""


@dataclass
class _Event:
    number: str
    reel: str
    tracks: list[str]
    frames: tuple[int, int, int, int]
    file: str | None = None
    name: str | None = None


@dataclass
class _Track:
    position: int = 0
    children: list[dict[str, object]] = field(default_factory=list)


def convert(
    text: str, name: str, rate: int, media_path: Callable[[str], str]
) -> tuple[dict[str, object], list[str]]:
    """Return the timeline an edit decision list describes and the media paths it uses.

    `media_path` turns a file named in the list into a media path or raises `EditPlanError`.

    Raises:
        EditPlanError: the list holds something that cannot be read without guessing.
    """
    tracks: dict[str, _Track] = {}
    used: list[str] = []
    for event in _events(text, rate):
        if event.reel.upper() not in _BLACK:
            if event.file is None:
                msg = f"event {event.number} names no source file"
                raise EditPlanError(msg)
            event.file = media_path(event.file)
            used.append(event.file)
        for name_ in event.tracks:
            _place(event, tracks.setdefault(name_, _Track()), name_, rate)
    ordered = sorted(tracks, key=lambda track: (track[0] != "V", int(track[1:])))
    built = [
        timeline.track(track, "Video" if track[0] == "V" else "Audio", tracks[track].children)
        for track in ordered
    ]
    return timeline.with_tracks(name, built), used


def _place(event: _Event, track: _Track, track_name: str, rate: int) -> None:
    source_in, source_out, record_in, record_out = event.frames
    if record_out - record_in != source_out - source_in:
        msg = f"event {event.number} changes speed, which cannot be read"
        raise EditPlanError(msg)
    if record_in < track.position:
        msg = f"event {event.number} overlaps the event before it on track {track_name}"
        raise EditPlanError(msg)
    if record_in > track.position:
        track.children.append(
            timeline.gap(timeline.time_range(0, record_in - track.position, rate))
        )
    duration = record_out - record_in
    if event.file is None:
        track.children.append(timeline.gap(timeline.time_range(0, duration, rate)))
    else:
        source_range = timeline.time_range(source_in, duration, rate)
        clip_name = event.name or event.file.rsplit("/", 1)[-1]
        track.children.append(timeline.clip(clip_name, event.file, source_range))
    track.position = record_out


def _events(text: str, rate: int) -> list[_Event]:
    events: list[_Event] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("TITLE:") or line == "FCM: NON-DROP FRAME":
            continue
        if line.startswith("*"):
            if events:
                _comment(events[-1], line)
            continue
        match = _EVENT.fullmatch(line)
        if match is None:
            msg = f"line {number} cannot be read: {line!r}"
            raise EditPlanError(msg)
        events.append(_event(match, rate))
    if not events:
        msg = "holds no events"
        raise EditPlanError(msg)
    return events


def _comment(event: _Event, line: str) -> None:
    if line.startswith(_SOURCE_FILE):
        event.file = line.removeprefix(_SOURCE_FILE).strip()
    elif line.startswith(_CLIP_NAME):
        event.name = line.removeprefix(_CLIP_NAME).strip()


def _event(match: re.Match[str], rate: int) -> _Event:
    number = match["number"]
    if match["transition"].upper() != "C":
        msg = f"event {number} has transition {match['transition']!r}; only cuts can be read"
        raise EditPlanError(msg)
    values = [int(value) for value in re.findall(r"\d{2}", match["times"])]
    frames = [
        ((hours * 60 + minutes) * 60 + seconds) * rate + frame
        for hours, minutes, seconds, frame in zip(*[iter(values)] * 4, strict=True)
    ]
    for frame in values[3::4]:
        if frame >= rate:
            msg = f"event {number} has frame {frame}, too many for {rate} frames a second"
            raise EditPlanError(msg)
    source_in, source_out, record_in, record_out = frames
    return _Event(
        number,
        match["reel"],
        _tracks(number, match["channels"]),
        (source_in, source_out, record_in, record_out),
    )


def _tracks(number: str, channels: str) -> list[str]:
    tracks: list[str] = []
    for part in channels.upper().split("/"):
        if part == "V":
            tracks.append("V1")
        elif part == "B":
            tracks += ["V1", "A1"]
        elif part == "AA":
            tracks += ["A1", "A2"]
        elif part == "A":
            tracks.append("A1")
        elif re.fullmatch(r"A[1-9]\d*", part):
            tracks.append(part)
        else:
            msg = f"event {number} has channels {channels!r}, which cannot be read"
            raise EditPlanError(msg)
    return tracks
