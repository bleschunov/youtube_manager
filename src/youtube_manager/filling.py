"""Import: what the API does not give, filled from older files, and the rest listed as lacking.

Old metadata files (upload receipts, metadata kept next to the videos) are JSON; a record names
its upload by a YouTube ID anywhere in its top-level text values, such as `youtube_id` or a
watch URL. Older files are only read, never changed. A field is filled only while the manifest
leaves it empty, so rerunning keeps what is already there. What is still lacking afterwards is
listed per video in `import/lacking.json`, for an agent to fetch through the browser.

Takeout gives only its video metadata tables and its uploaded media, which is named by title;
it holds neither captions nor covers of uploaded videos.
"""

import csv
import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from youtube_manager import last_applied, managed, manifest as manifest_schema
from youtube_manager.matching import VIDEO_SUFFIXES
from youtube_manager.store import write_atomically, write_json

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from youtube_manager.media import MediaStore
    from youtube_manager.store import Repository

LACKING = "import/lacking.json"
DEFAULT_CAPTIONS_LANGUAGE = "ru"
# Takeout splits each video metadata table into parts with different column sets, such as
# `videos.csv` and `videos(1).csv`; a video's row lies in one part, found by its `Video ID`.
# `videos` gives title, description, tags (spread over `Tag k` columns) and audio language.
# `video texts` only gives the titles of videos `videos` lacks, as its description segments do
# not rebuild the description. `video recordings` holds location data and is never read.
TAKEOUT_TABLE = re.compile(r"^(videos|video texts|video recordings)(?:\(\d+\))?\.csv$")
VIDEO_ID = "Video ID"
TAKEOUT_COLUMNS = {
    "title": "Video Title (Original)",
    "description": "Video Description (Original)",
    "default_audio_language": "Video Audio Language",
}
TAG_COLUMN = re.compile(r"^Tag (\d+)$")
TITLE_SEGMENT = re.compile(r"^Video Title Text Segments (\d+)$")
# Takeout keeps the video metadata tables in `YouTube and YouTube Music/video metadata/`;
# other folders (playlists, comments, channels) hold CSVs with video IDs that are not about it.
TAKEOUT_FOLDER = "YouTube and YouTube Music"
TAKEOUT_METADATA = "video metadata"
# Takeout names uploaded media by title in `videos/`: characters file names cannot hold become
# `_`, and repeated titles get a counter before the extension, as in `X.mp4`, `X(1).mp4`.
TAKEOUT_VIDEOS = "videos"
NOT_IN_FILE_NAMES = re.compile(r'[\\/:*?"<>|]')
LANGUAGE: TypeAdapter[str] = TypeAdapter(manifest_schema.Language)
type Lack = Literal["cover", "captions", "finished_file"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Lacking(_Model):
    """What no automatic route provided for one video."""

    video_id: str
    youtube_id: str
    lacks: list[Lack]
    thumbnail_url: str | None = None
    takeout_files: list[str] = []


class LackingList(_Model):
    """Everything still lacking, one list for fetching through the browser."""

    format_version: Literal[1] = 1
    videos: list[Lacking]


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
    lacking: list[Lacking] = field(default_factory=list)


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
    takeout_videos = _takeout_videos(takeout) if takeout else {}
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
    takeout_files = {
        video_id: _named_after(repo, manifest, takeout_videos)
        for video_id, manifest in manifests.items()
        if takeout and manifest.finished_file is None
    }
    fits = Counter(path for paths in takeout_files.values() for path in paths)
    for video_id, paths in takeout_files.items():
        if takeout and len(paths) == 1 and fits[paths[0]] == 1:
            filled = _finished_from_takeout(repo, media, manifests[video_id], takeout / paths[0])
            if filled:
                manifests[video_id] = filled
                result.filled.append(Fill(video_id, "finished_file", paths[0]))
    for video_id, manifest in manifests.items():
        lacking = _lacking(manifest)
        if lacking and manifest.upload:
            youtube_id = manifest.upload.youtube_id
            result.lacking.append(
                Lacking(
                    video_id=video_id,
                    youtube_id=youtube_id,
                    lacks=lacking,
                    thumbnail_url=thumbnails.get(video_id),
                    takeout_files=takeout_files.get(video_id, [])
                    if "finished_file" in lacking
                    else [],
                )
            )
    write_json(repo.root / LACKING, LackingList(videos=result.lacking).model_dump(mode="json"))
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
    update |= _audio_language(manifest, record, result)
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
    _record_applied(repo, filled, update)
    result.filled += [
        Fill(manifest.video_id, name, record.source) for name in update if name != "active_cover"
    ]
    return filled


def _audio_language(
    manifest: manifest_schema.Manifest, record: _Record, result: Filled
) -> dict[str, object]:
    """Fill an empty audio language; report one that differs from the manifest's."""
    language = _text(record.data, "default_audio_language")
    if language is None:
        return {}
    try:
        LANGUAGE.validate_python(language)
    except ValidationError:
        problem = f"{TAKEOUT_COLUMNS['default_audio_language']} {language} is not a language code"
        result.unread.append(Unread(record.source, problem))
        return {}
    kept = manifest.default_audio_language
    if kept is None:
        return {"default_audio_language": language}
    if kept != language:
        field = "default_audio_language"
        result.disagreements.append(
            Disagreement(manifest.video_id, field, kept, language, record.source)
        )
    return {}


def _finished_from_takeout(
    repo: Repository,
    media: MediaStore,
    manifest: manifest_schema.Manifest,
    file: Path,
) -> manifest_schema.Manifest | None:
    """Record a Takeout media file as the finished file if it lies on the media drive."""
    path = media.media_path(file)
    if path is None:
        return None
    finished = manifest_schema.FinishedFile(path=path, sha256=media.checksum(path))
    filled = manifest.model_copy(update={"finished_file": finished})
    repo.write_manifest(filled)
    return filled


def _record_applied(
    repo: Repository, manifest: manifest_schema.Manifest, update: dict[str, object]
) -> None:
    """Record the covers and captions this fill wrote as applied: the upload went out with them.

    YouTube does not return either, so without this the plan after import would upload them.
    Covers and captions already in the manifest are left as they were: they may not be applied.
    """
    state = last_applied.read(repo, manifest.video_id)
    if state is None:
        return
    cover, captions = managed.covers_and_captions(repo, manifest)
    applied: dict[str, object] = {}
    if "covers" in update:
        applied["cover"] = cover
    if "captions" in update:
        applied["captions"] = captions
    if applied:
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
    if title is not None and _plain(title) != _plain(api.title):
        differing.append(("title", api.title, title))
    if description is not None and _plain(description) != _plain(api.description):
        differing.append(("description", api.description, description))
    if tags is not None and set(tags) != set(api.tags):
        differing.append(("tags", api.tags, tags))
    result.disagreements += [
        Disagreement(video_id, name, kept, other, record.source) for name, kept, other in differing
    ]


def _plain(text: str) -> str:
    """Return text as compared: CSV line ends and surrounding whitespace do not count."""
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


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
    """Yield a record per video in the `videos` tables, then per video only `video texts` has."""
    parts: dict[str, list[Path]] = defaultdict(list)
    files = root.rglob(f"{TAKEOUT_METADATA}/*.csv") if root.is_dir() else []
    for path in sorted(files):
        match = TAKEOUT_TABLE.match(path.name)
        if match is None:
            source = path.relative_to(root).as_posix()
            unread.append(Unread(source, "is not a known video metadata table"))
            continue
        parts[match[1]].append(path)
    videos = _takeout_table(root, parts["videos"], _video_fields, unread)
    if not videos:
        problem = f"holds no {TAKEOUT_FOLDER}/{TAKEOUT_METADATA}/videos*.csv with a Video ID column"
        unread.append(Unread(str(root), problem))
    texts = _takeout_table(root, parts["video texts"], _text_fields, unread)
    yield from videos.values()
    yield from (record for youtube_id, record in texts.items() if youtube_id not in videos)


def _takeout_table(
    root: Path,
    parts: list[Path],
    fields: Callable[[dict[str, str]], dict[str, object]],
    unread: list[Unread],
) -> dict[str, _Record]:
    """Return a record per video ID across the parts of one table, the first part's winning."""
    records: dict[str, _Record] = {}
    for path in parts:
        source = path.relative_to(root).as_posix()
        try:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                reader = csv.DictReader(stream)
                headers = [name.strip() for name in reader.fieldnames or []]
                rows = [
                    {name.strip(): value or "" for name, value in row.items() if name}
                    for row in reader
                ]
        except (OSError, UnicodeDecodeError, csv.Error) as error:
            unread.append(Unread(source, f"is not CSV: {error}"))
            continue
        if VIDEO_ID not in headers:
            names = ", ".join(headers) or "none"
            unread.append(Unread(source, f"has no {VIDEO_ID} column; its columns: {names}"))
            continue
        for row in rows:
            data = {"youtube_id": row[VIDEO_ID]} | fields(row)
            records.setdefault(row[VIDEO_ID], _Record(data, source, path.parent))
    return records


def _video_fields(row: dict[str, str]) -> dict[str, object]:
    data: dict[str, object] = {key: row.get(column, "") for key, column in TAKEOUT_COLUMNS.items()}
    data["tags"] = [row[name] for name in _numbered(row, TAG_COLUMN) if row[name].strip()]
    return data


def _text_fields(row: dict[str, str]) -> dict[str, object]:
    return {"title": "".join(row[name] for name in _numbered(row, TITLE_SEGMENT))}


def _numbered(row: dict[str, str], pattern: re.Pattern[str]) -> list[str]:
    """Return the row's columns that the pattern numbers, in the order of their numbers."""
    matches = [(match, name) for name in row if (match := pattern.match(name))]
    return [name for match, name in sorted(matches, key=lambda pair: int(pair[0][1]))]


def _takeout_videos(root: Path) -> dict[str, list[str]]:
    """Return the Takeout's media files by the name their title became, counter removed."""
    by_name: dict[str, list[str]] = defaultdict(list)
    files = root.rglob(f"{TAKEOUT_VIDEOS}/*") if root.is_dir() else []
    for path in sorted(files):
        if path.name.startswith(".") or path.suffix.lower() not in VIDEO_SUFFIXES:
            continue
        stem = unicodedata.normalize("NFC", path.stem)
        source = path.relative_to(root).as_posix()
        by_name[stem].append(source)
        base = re.sub(r"\(\d+\)$", "", stem)
        if base != stem:
            by_name[base].append(source)
    return by_name


def _named_after(
    repo: Repository, manifest: manifest_schema.Manifest, by_name: dict[str, list[str]]
) -> list[str]:
    """Return the Takeout media files named after one of the video's titles or YouTube's."""
    api = last_applied.read(repo, manifest.video_id)
    titles = [*manifest.titles, *([api.title] if api else [])]
    names = {unicodedata.normalize("NFC", NOT_IN_FILE_NAMES.sub("_", title)) for title in titles}
    return sorted({path for name in names for path in by_name.get(name, [])})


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
