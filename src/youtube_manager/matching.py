"""Import: finished files on the media drive matched to videos, so nothing is downloaded twice.

A file whose name holds the YouTube ID of a video's upload, as downloaded files often do, is
a confident match. So is a file whose name gives the same words as exactly one video's title,
provided no other file fits that video. A file whose name holds all of a title's words, or
only some of them, fits that video too, but never confidently.
A confident match fills in the manifest's finished file with its path and checksum. Any other
file that fits videos is doubtful: it is listed in `import/file-matches.json` with its
candidates, and the channel manager decides.

Recordings under the drive's sources folder that `sources.json` does not list yet are added to
it, each with an ID transliterated from its path.
"""

import re
from collections import Counter
from dataclasses import dataclass
from itertools import chain, count
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from youtube_manager import manifest as manifest_schema, sources as sources_list, transliteration
from youtube_manager.errors import UserError
from youtube_manager.importer import InvalidListError
from youtube_manager.problems import Problem
from youtube_manager.store import write_json

if TYPE_CHECKING:
    from youtube_manager.media import MediaStore
    from youtube_manager.store import Repository

MATCHES = "import/file-matches.json"
FINISHED_DIR = "finished"
SOURCES_DIR = "sources"
VIDEO_SUFFIXES = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"})
RECORDING_SUFFIXES = VIDEO_SUFFIXES | {".wav", ".mp3", ".m4a", ".aac", ".flac"}


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Doubtful(_Model):
    """A file that may be a video's finished file, waiting for the channel manager's decision.

    The decision is null while undecided, a video ID for a match, or false for no video.
    """

    path: str
    candidates: list[str]
    decision: str | Literal[False] | None = None


class MatchList(_Model):
    """The doubtful matches, one list for the channel manager to decide."""

    format_version: Literal[1] = 1
    files: list[Doubtful]


@dataclass(frozen=True)
class Match:
    """A finished file recorded in a video's manifest."""

    video_id: str
    path: str


@dataclass(frozen=True)
class Matched:
    """What matching did."""

    matched: list[Match]
    doubtful: int
    sources_added: int


def match(repo: Repository, media: MediaStore) -> Matched:
    """Record confident and decided finished files; list the doubtful ones for a decision.

    Decided entries in the list are kept as the channel manager left them.
    """
    reason = media.unavailable()
    if reason:
        raise UserError(reason)
    known_sources, problems = sources_list.parse(repo.read_sources_text())
    if problems:
        raise InvalidListError(problems)
    manifests = _manifests(repo)
    entries = _read_list(repo)
    on_drive = media.files(FINISHED_DIR)
    invalid = _decision_problems(entries, manifests, set(on_drive))
    if invalid:
        raise InvalidListError(invalid)
    decided = [entry for entry in entries if entry.decision is not None]
    matched: list[Match] = []

    def record(video_id: str, path: str) -> None:
        finished = manifest_schema.FinishedFile(path=path, sha256=media.checksum(path))
        manifests[video_id] = manifests[video_id].model_copy(update={"finished_file": finished})
        repo.write_manifest(manifests[video_id])
        matched.append(Match(video_id, path))

    for entry in decided:
        video_id = entry.decision
        if isinstance(video_id, str) and manifests[video_id].finished_file is None:
            record(video_id, entry.path)
    known = {entry.path for entry in decided} | {
        manifest.finished_file.path for manifest in manifests.values() if manifest.finished_file
    }
    unmatched = {
        video_id: manifest
        for video_id, manifest in manifests.items()
        if manifest.finished_file is None
    }
    candidates = {
        path: _candidates(PurePosixPath(path).stem, unmatched)
        for path in _videos(on_drive)
        if path not in known
    }
    fits = Counter(video_id for _, videos in candidates.values() for video_id in videos)
    doubtful: list[Doubtful] = []
    for path, (confident, videos) in candidates.items():
        if confident and len(videos) == 1 and fits[videos[0]] == 1:
            record(videos[0], path)
        elif videos:
            doubtful.append(Doubtful(path=path, candidates=videos))
    files = sorted([*decided, *doubtful], key=lambda entry: entry.path)
    write_json(repo.root / MATCHES, MatchList(files=files).model_dump(mode="json"))
    added = _add_sources(repo, media, known_sources)
    return Matched(matched, doubtful=len(doubtful), sources_added=added)


def _add_sources(repo: Repository, media: MediaStore, known: dict[str, sources_list.Source]) -> int:
    listed = list(known.values())
    taken = set(known)
    paths = {source.path for source in listed}
    added = 0
    for path in media.files(SOURCES_DIR):
        relative = PurePosixPath(path).relative_to(SOURCES_DIR)
        if path in paths or relative.suffix.lower() not in RECORDING_SUFFIXES:
            continue
        base = transliteration.proposed_id([*relative.parent.parts, relative.stem])
        suffixed = (f"{base}-{n}" for n in count(2))
        source_id = next(id_ for id_ in chain([base], suffixed) if id_ not in taken)
        taken.add(source_id)
        listed.append(sources_list.Source(id=source_id, path=path))
        added += 1
    if added:
        data = sources_list.SourcesList(format_version=1, sources=listed)
        write_json(repo.root / sources_list.SOURCES_FILE, data.model_dump(mode="json"))
    return added


def _decision_problems(
    entries: list[Doubtful], manifests: dict[str, manifest_schema.Manifest], on_drive: set[str]
) -> list[Problem]:
    problems: list[Problem] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry.decision, str):
            continue
        if entry.decision not in manifests:
            problem = f"there is no video {entry.decision}"
            problems.append(Problem(MATCHES, f"files.{index}.decision", problem))
        elif entry.path not in on_drive:
            problem = f"file {entry.path} does not exist"
            problems.append(Problem(MATCHES, f"files.{index}.path", problem))
    return problems


def _read_list(repo: Repository) -> list[Doubtful]:
    path = repo.root / MATCHES
    if not path.is_file():
        return []
    try:
        return MatchList.model_validate_json(path.read_text(encoding="utf-8")).files
    except ValidationError as error:
        problems = [manifest_schema.problem_from(MATCHES, detail) for detail in error.errors()]
        raise InvalidListError(problems) from error


def _candidates(
    stem: str, manifests: dict[str, manifest_schema.Manifest]
) -> tuple[bool, list[str]]:
    """Return whether the file fits confidently, and the videos it fits."""
    tokens = set(re.split(r"[^A-Za-z0-9_-]+", stem))
    by_upload = [
        video_id
        for video_id, manifest in manifests.items()
        if manifest.upload and manifest.upload.youtube_id in tokens
    ]
    if by_upload:
        return True, by_upload
    words = _words(stem)
    titles = {
        video_id: _words(manifest.titles[manifest.active_title])
        for video_id, manifest in manifests.items()
    }
    same = [video_id for video_id, title in titles.items() if title == words]
    if same:
        return True, same
    return False, [
        video_id
        for video_id, title in titles.items()
        if words and title and (words <= title or title <= words)
    ]


def _words(text: str) -> frozenset[str]:
    return frozenset(transliteration.proposed_id([text]).split("-")) - {""}


def _videos(paths: list[str]) -> list[str]:
    return [path for path in paths if PurePosixPath(path).suffix.lower() in VIDEO_SUFFIXES]


def _manifests(repo: Repository) -> dict[str, manifest_schema.Manifest]:
    manifests: dict[str, manifest_schema.Manifest] = {}
    for video_id in repo.video_ids():
        parsed = manifest_schema.parse(video_id, repo.read_manifest_text(video_id))
        # Invalid manifests are left to `check`.
        if not isinstance(parsed, list):
            manifests[video_id] = parsed
    return manifests
