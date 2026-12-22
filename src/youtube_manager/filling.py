"""Import: what the API does not give, filled from older files, and the rest listed as missing.

Old metadata files (upload receipts, metadata kept next to the videos) are JSON; a record names
its upload by a YouTube ID anywhere in its top-level text values, such as `youtube_id` or a
watch URL. Older files are only read, never changed. A field is filled only while the manifest
leaves it empty, so rerunning keeps what is already there. What is still missing afterwards is
listed per video in `import/missing.json`, for an agent to fetch through the browser.
"""

import csv
import json
import re
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from youtube_manager import last_applied, managed, manifest as manifest_schema
from youtube_manager.store import write_atomically, write_json

if TYPE_CHECKING:
    from collections.abc import Iterator

    from youtube_manager.media import MediaStore
    from youtube_manager.store import Repository

MISSING = "import/missing.json"
DEFAULT_CAPTIONS_LANGUAGE = "ru"
# Takeout names its folders, files and possibly its columns in the account's language, so its
# video metadata is found by its columns. Known names, lowercased, map to old metadata keys.
TAKEOUT_COLUMNS = {
    "youtube_id": ("video id", "идентификатор видео", "id видео"),
    "title": (
        "video title (original)",
        "video title",
        "название видео (оригинал)",
        "название видео",
    ),
    "description": (
        "video description (original)",
        "video description",
        "описание видео (оригинал)",
        "описание видео",
    ),
    "tags": ("tags", "tag", "video tags", "теги", "тег"),
    "thumbnail_url": ("thumbnail url", "url значка", "значок видео"),
}
type Lack = Literal["cover", "captions", "finished_file"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Missing(_Model):
    """What no automatic route provided for one video."""

    video_id: str
    youtube_id: str
    missing: list[Lack]
    thumbnail_url: str | None = None


class MissingList(_Model):
    """Everything still missing, one list for fetching through the browser."""

    format_version: Literal[1] = 1
    videos: list[Missing]


@dataclass(frozen=True)
class Fill:
    """A manifest field filled from an older file."""

    video_id: str
    field: str
    source: str


@dataclass(frozen=True)
class Unread:
    """An older file, or part of one, that could not be used."""

    source: str
    problem: str


@dataclass(frozen=True)
class Disagreement:
    """An older file holding another value than the one kept, which came from the API."""

    video_id: str
    field: str
    kept: object
    other: object
    source: str


@dataclass
class Filled:
    """What filling did."""

    filled: list[Fill] = field(default_factory=list)
    disagreements: list[Disagreement] = field(default_factory=list)
    unread: list[Unread] = field(default_factory=list)
    missing: list[Missing] = field(default_factory=list)


@dataclass(frozen=True)
class _Record:
    """One record of an old metadata file: its fields and where it came from."""

    data: dict[str, object]
    source: str
    folder: Path


def fill(repo: Repository, media: MediaStore, metadata: list[Path], takeout: Path | None) -> Filled:
    """Fill empty fields from Takeout and old metadata; list what each video still lacks."""
    result = Filled()
    thumbnails: dict[str, str] = {}
    manifests = _imported(repo)
    by_upload = {
        manifest.upload.youtube_id: video_id
        for video_id, manifest in manifests.items()
        if manifest.upload
    }
    takeout_records = _takeout(takeout, result.unread) if takeout else iter(())
    for record in chain(takeout_records, _records(metadata, result.unread)):
        youtube_ids = sorted(_youtube_ids(record.data) & by_upload.keys())
        if len(youtube_ids) != 1:
            problem = "names no imported upload" if not youtube_ids else "names several uploads"
            result.unread.append(Unread(record.source, problem))
            continue
        video_id = by_upload[youtube_ids[0]]
        _compare(repo, video_id, record, result)
        thumbnail = _text(record.data, "thumbnail_url")
        if thumbnail:
            thumbnails.setdefault(video_id, thumbnail)
        manifests[video_id] = _fill_from(repo, media, manifests[video_id], record, result)
    for video_id, manifest in manifests.items():
        lacking = _lacking(manifest)
        if lacking and manifest.upload:
            youtube_id = manifest.upload.youtube_id
            result.missing.append(
                Missing(
                    video_id=video_id,
                    youtube_id=youtube_id,
                    missing=lacking,
                    thumbnail_url=thumbnails.get(video_id),
                )
            )
    write_json(repo.root / MISSING, MissingList(videos=result.missing).model_dump(mode="json"))
    return result


def _fill_from(
    repo: Repository,
    media: MediaStore,
    manifest: manifest_schema.Manifest,
    record: _Record,
    result: Filled,
) -> manifest_schema.Manifest:
    """Fill the fields the manifest leaves empty from one record; return the manifest."""
    update: dict[str, object] = {}
    old_name = _text(record.data, "old_name", "name")
    if manifest.old_name is None and old_name:
        update["old_name"] = old_name
    if not manifest.captions:
        update |= _copy_captions(repo, manifest.video_id, record, result)
    if manifest.transcript_file is None:
        update |= _copy_transcript(repo, manifest.video_id, record, result)
    if not manifest.covers:
        update |= _cover(media, record, result)
    if not update:
        return manifest
    filled = manifest.model_copy(update=update)
    repo.write_manifest(filled)
    _record_applied(repo, filled)
    result.filled += [
        Fill(manifest.video_id, name, record.source) for name in update if name != "active_cover"
    ]
    return filled


def _record_applied(repo: Repository, manifest: manifest_schema.Manifest) -> None:
    """Record filled covers and captions as applied: they are what the upload went out with.

    YouTube does not return either, so without this the plan after import would upload them.
    """
    state = last_applied.read(repo, manifest.video_id)
    if state is None:
        return
    cover = None if manifest.active_cover is None else manifest.covers[manifest.active_cover]
    captions = {
        track.language: managed.checksum(repo.text_file(manifest.video_id, track.file).read_bytes())
        for track in manifest.captions
    }
    applied = {"cover": cover.sha256 if cover else state.cover, "captions": captions}
    last_applied.write(repo, manifest.video_id, state.model_copy(update=applied))


def _copy_captions(
    repo: Repository, video_id: str, record: _Record, result: Filled
) -> dict[str, object]:
    captions = []
    for language, path in _captions(record.data):
        text = _read(record, path, result)
        if text is not None:
            name = f"captions.{language}{PurePosixPath(path).suffix}"
            write_atomically(repo.text_file(video_id, name), text)
            captions.append(manifest_schema.Captions(language=language, file=name))
    return {"captions": captions} if captions else {}


def _copy_transcript(
    repo: Repository, video_id: str, record: _Record, result: Filled
) -> dict[str, object]:
    path = _text(record.data, "transcript", "transcript_file")
    text = _read(record, path, result) if path else None
    if path is None or text is None:
        return {}
    name = f"transcript{PurePosixPath(path).suffix}"
    write_atomically(repo.text_file(video_id, name), text)
    return {"transcript_file": name}


def _cover(media: MediaStore, record: _Record, result: Filled) -> dict[str, object]:
    cover = _text(record.data, "cover", "thumbnail")
    if cover is None:
        return {}
    path = media.media_path(record.folder / cover)
    if path is None:
        result.unread.append(Unread(record.source, f"cover {cover} is not on the media drive"))
        return {}
    covers = [manifest_schema.FinishedFile(path=path, sha256=media.checksum(path))]
    return {"covers": covers, "active_cover": 0}


def _compare(repo: Repository, video_id: str, record: _Record, result: Filled) -> None:
    """Report where the record disagrees with what the API gave; the API value is kept."""
    api = last_applied.read(repo, video_id)
    if api is None:
        return
    title = _text(record.data, "title")
    description = _text(record.data, "description")
    tags = _tags(record.data.get("tags"))
    differing: list[tuple[str, object, object]] = []
    if title is not None and title.strip() != api.title.strip():
        differing.append(("title", api.title, title))
    if description is not None and description.strip() != api.description.strip():
        differing.append(("description", api.description, description))
    if tags is not None and set(tags) != set(api.tags):
        differing.append(("tags", api.tags, tags))
    result.disagreements += [
        Disagreement(video_id, name, kept, other, record.source) for name, kept, other in differing
    ]


def _tags(value: object) -> list[str] | None:
    """Return tags given as a list or as text separated by commas or semicolons."""
    if isinstance(value, str):
        value = re.split(r"[,;]", value)
    if not isinstance(value, list):
        return None
    return [tag.strip() for tag in value if isinstance(tag, str) and tag.strip()]


def _lacking(manifest: manifest_schema.Manifest) -> list[Lack]:
    lacking: list[Lack] = []
    if not manifest.covers:
        lacking.append("cover")
    if not manifest.captions:
        lacking.append("captions")
    if manifest.finished_file is None:
        lacking.append("finished_file")
    return lacking


def _takeout(root: Path, unread: list[Unread]) -> Iterator[_Record]:
    """Yield a record per row of every table in the Takeout that has a Video ID column."""
    found = False
    for path in sorted(root.rglob("*.csv")) if root.is_dir() else []:
        try:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
        except (OSError, UnicodeDecodeError, csv.Error) as error:
            unread.append(Unread(path.relative_to(root).as_posix(), f"is not CSV: {error}"))
            continue
        columns = {name.strip().lower(): name for name in (rows[0] if rows else {})}
        keys = {
            key: columns[next(alias for alias in aliases if alias in columns)]
            for key, aliases in TAKEOUT_COLUMNS.items()
            if any(alias in columns for alias in aliases)
        }
        if "youtube_id" not in keys:
            continue
        found = True
        source = path.relative_to(root).as_posix()
        for row in rows:
            data: dict[str, object] = {key: row.get(column) or "" for key, column in keys.items()}
            yield _Record(data, source, path.parent)
    if not found:
        unread.append(Unread(str(root), "holds no video metadata table with a Video ID column"))


def _records(folders: list[Path], unread: list[Unread]) -> Iterator[_Record]:
    for folder in folders:
        if not folder.is_dir():
            unread.append(Unread(str(folder), "is not a folder"))
            continue
        for path in sorted(folder.rglob("*.json")):
            if path.name.startswith(".") or not path.is_file():
                continue
            source = path.relative_to(folder).as_posix()
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                unread.append(Unread(source, f"is not JSON: {error}"))
                continue
            items = data if isinstance(data, list) else [data]
            for item in items:
                if isinstance(item, dict):
                    yield _Record(item, source, path.parent)
                else:
                    unread.append(Unread(source, "holds something other than an object"))


def _youtube_ids(data: dict[str, object]) -> set[str]:
    tokens: set[str] = set()
    for value in data.values():
        if isinstance(value, str):
            tokens |= set(re.split(r"[^A-Za-z0-9_-]+", value))
    return tokens


def _text(data: dict[str, object], *keys: str) -> str | None:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _captions(data: dict[str, object]) -> list[tuple[str, str]]:
    """Return (language, path) pairs, whether given as a path, a mapping or a list of tracks."""
    value = data.get("captions", data.get("subtitles"))
    if isinstance(value, str):
        return [(DEFAULT_CAPTIONS_LANGUAGE, value)]
    if isinstance(value, dict):
        return [(str(lang), path) for lang, path in value.items() if isinstance(path, str)]
    if isinstance(value, list):
        tracks = [track for track in value if isinstance(track, dict)]
        pairs = [
            (
                _text(track, "language", "lang") or DEFAULT_CAPTIONS_LANGUAGE,
                _text(track, "file", "path"),
            )
            for track in tracks
        ]
        return [(language, path) for language, path in pairs if path]
    return []


def _read(record: _Record, path: str, result: Filled) -> str | None:
    file = record.folder / path
    try:
        return file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        result.unread.append(Unread(record.source, f"cannot read {path}: {error}"))
        return None


def _imported(repo: Repository) -> dict[str, manifest_schema.Manifest]:
    manifests: dict[str, manifest_schema.Manifest] = {}
    for video_id in repo.video_ids():
        parsed = manifest_schema.parse(video_id, repo.read_manifest_text(video_id))
        # Invalid manifests are left to `check`; videos not on YouTube have nothing to fetch.
        if not isinstance(parsed, list) and parsed.upload is not None:
            manifests[video_id] = parsed
    return manifests
