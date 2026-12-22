"""Import: manifests generated from the channel's uploads, read-only.

Import runs in two steps. `propose` lists every upload with a proposed video ID and kind in
`import/video-ids.json`; the channel manager edits that list, and `write` then creates a
manifest and the last applied state for each listed video. Rerunning either step keeps what is
already there: edits in the list and manifests written earlier.
"""

import re
from dataclasses import dataclass
from datetime import timedelta
from itertools import batched, chain, count
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from youtube_manager import description, last_applied, manifest as manifest_schema, transliteration
from youtube_manager.errors import UserError
from youtube_manager.manifest import problem_from
from youtube_manager.problems import Problem
from youtube_manager.store import write_json
from youtube_manager.youtube import PAGE_SIZE

if TYPE_CHECKING:
    from youtube_manager.store import Repository
    from youtube_manager.youtube import ObservedVideo, YouTube

ID_LIST = "import/video-ids.json"
FORMAT_VERSION: Literal[1] = 1
# YouTube takes Shorts up to three minutes long; longer uploads are long videos.
LONGEST_SHORT = timedelta(minutes=3)
VIDEO_ID = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Entry(_Model):
    """One upload in the list: its proposed video ID and kind; the title is for reading only."""

    youtube_id: str
    video_id: str | None
    kind: Literal["long", "short"]
    title: str


class IdList(_Model):
    """The proposed video IDs, one list for the channel manager to review."""

    format_version: Literal[1] = FORMAT_VERSION
    videos: list[Entry]


def propose(repo: Repository, youtube: YouTube) -> int:
    """Write the list of every upload with a proposed video ID; return how many it holds.

    Entries already in the list are kept as the channel manager left them. Proposed IDs are
    unique across the list and the repository; the older of two uploads gets the plain one.
    """
    id_list = _read_list(repo)
    earlier = {entry.youtube_id: entry for entry in id_list.videos} if id_list else {}
    # The listing was seen to repeat uploads across pages; each is listed once.
    upload_ids = list(dict.fromkeys(youtube.upload_ids()))
    taken = set(repo.video_ids()) | {entry.video_id for entry in earlier.values() if entry.video_id}
    new: dict[str, Entry] = {}
    unlisted = [youtube_id for youtube_id in upload_ids if youtube_id not in earlier]
    for video in reversed(youtube.videos(unlisted)):
        new[video.youtube_id] = _proposal(video, taken)
    entries = [earlier.get(youtube_id) or new.get(youtube_id) for youtube_id in upload_ids]
    proposed = IdList(videos=[entry for entry in entries if entry is not None])
    write_json(repo.root / ID_LIST, proposed.model_dump(mode="json"))
    return len(proposed.videos)


def _proposal(video: ObservedVideo, taken: set[str]) -> Entry:
    title = video.fields.title
    base = transliteration.proposed_id(_without_hashtags(title))
    suffixed = (f"{base}-{n}" for n in count(2))
    video_id = next(candidate for candidate in chain([base], suffixed) if candidate not in taken)
    taken.add(video_id)
    kind: Literal["long", "short"] = "short" if video.duration <= LONGEST_SHORT else "long"
    return Entry(youtube_id=video.youtube_id, video_id=video_id, kind=kind, title=title)


def _without_hashtags(title: str) -> list[str]:
    """Return the title's words without hashtags, or all of them if it holds nothing else."""
    words = title.split()
    return [word for word in words if not word.startswith("#")] or words


@dataclass(frozen=True)
class Written:
    """What `write` did: videos it imported and videos imported earlier that it left alone."""

    imported: list[str]
    kept: list[str]


class InvalidListError(UserError):
    """The list has problems, so nothing was written."""

    def __init__(self, problems: list[Problem]) -> None:
        """Keep every problem found in the list."""
        super().__init__("; ".join(str(problem) for problem in problems))
        self.problems = problems


def write(repo: Repository, youtube: YouTube) -> Written:
    """Create the manifest and last applied state of every listed video not imported yet."""
    id_list = _read_list(repo)
    if id_list is None:
        msg = f"there is no {ID_LIST} yet; run `youtube-manager import` to propose one"
        raise UserError(msg)
    entries = id_list.videos
    problems = _problems(repo, entries)
    if problems:
        raise InvalidListError(problems)
    listed = {
        entry.youtube_id: (entry.video_id, entry.kind)
        for entry in entries
        if entry.video_id is not None
    }
    kept = [video_id for video_id, _ in listed.values() if repo.has_manifest(video_id)]
    pending = [youtube_id for youtube_id, (video_id, _) in listed.items() if video_id not in kept]
    imported: list[str] = []
    # Each batch is written before the next is fetched, so an interrupted import keeps its work.
    for batch in batched(pending, PAGE_SIZE, strict=False):
        for video in youtube.videos(list(batch)):
            video_id, kind = listed[video.youtube_id]
            _write_video(repo, video_id, kind, video)
            imported.append(video_id)
    return Written(imported, kept)


def _problems(repo: Repository, entries: list[Entry]) -> list[Problem]:
    problems: list[Problem] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        if entry.video_id is None:
            continue
        problem = _problem(repo, entry, entry.video_id, seen)
        if problem:
            problems.append(Problem(ID_LIST, f"videos.{index}.video_id", problem))
        seen.add(entry.video_id)
    return problems


def _problem(repo: Repository, entry: Entry, video_id: str, seen: set[str]) -> str | None:
    if video_id in seen:
        return f"{video_id} is listed twice"
    if not VIDEO_ID.fullmatch(video_id):
        return "must be lowercase Latin words joined by hyphens"
    if repo.has_manifest(video_id) and _upload_of(repo, video_id) != entry.youtube_id:
        return f"{video_id} already exists for another video"
    return None


def _upload_of(repo: Repository, video_id: str) -> str | None:
    manifest = manifest_schema.parse(video_id, repo.read_manifest_text(video_id))
    upload = None if isinstance(manifest, list) else manifest.upload
    return upload.youtube_id if upload else None


def _read_list(repo: Repository) -> IdList | None:
    path = repo.root / ID_LIST
    if not path.is_file():
        return None
    try:
        return IdList.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as error:
        problems = [problem_from(ID_LIST, detail) for detail in error.errors()]
        raise InvalidListError(problems) from error


def _write_video(
    repo: Repository, video_id: str, kind: Literal["long", "short"], video: ObservedVideo
) -> None:
    fields = video.fields
    new = _valid(manifest_schema.new_manifest(video_id, fields.title, kind))
    # Chapters YouTube shows become the list, so the text renders back to YouTube's exactly.
    text, chapters = description.unrender(fields.description)
    data = manifest_schema.dump(new) | {
        "chapters": [chapter.model_dump() for chapter in chapters],
        "tags": fields.tags,
        # Videos made before manifests have no timeline (ADR 0005).
        "timeline": None,
        "access": fields.access,
        "release_at": fields.release_at,
        "category_id": fields.category_id,
        "default_language": fields.default_language,
        "default_audio_language": fields.default_audio_language,
        "license": fields.license,
        "embeddable": fields.embeddable,
        "made_for_kids": fields.made_for_kids,
        "upload": {"youtube_id": video.youtube_id, "uploaded_on": video.published_on},
    }
    manifest = _valid(manifest_schema.validate(video_id, data))
    # No cover or captions are known to be applied until import --fill records local ones.
    state = last_applied.LastApplied(
        youtube_id=video.youtube_id, cover=None, captions={}, **fields.model_dump()
    )
    last_applied.write(repo, video_id, state)
    repo.write_video(manifest, text)


def _valid(manifest: manifest_schema.Manifest | list[Problem]) -> manifest_schema.Manifest:
    if isinstance(manifest, list):
        problems = "; ".join(str(problem) for problem in manifest)
        msg = f"YouTube holds values a manifest cannot: {problems}"
        raise UserError(msg)
    return manifest
