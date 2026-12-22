"""Validation of every manifest in the data repository, before YouTube is involved."""

from dataclasses import dataclass, field
from itertools import pairwise
from typing import TYPE_CHECKING

from youtube_manager import (
    description,
    manifest as manifest_schema,
    sources as sources_list,
    timeline,
)
from youtube_manager.description import CHAPTERS_PLACEHOLDER, MIN_CHAPTER_SECONDS, MIN_CHAPTERS
from youtube_manager.media import MediaFile, MediaStore, Verdict
from youtube_manager.problems import Problem

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from youtube_manager.manifest import Manifest
    from youtube_manager.sources import Source
    from youtube_manager.store import Repository

    type Rule = Callable[[Repository, str, Manifest], Iterator[Problem]]

MAX_VARIANTS = {"long": 3, "short": 1}
MAX_TITLE = 100
MAX_DESCRIPTION = 5000
MAX_TAGS = 500


@dataclass
class Report:
    """What check found: problems, and checks that could not run, such as media off the drive."""

    errors: list[Problem] = field(default_factory=list)
    skipped: list[Problem] = field(default_factory=list)


@dataclass(frozen=True)
class _Known:
    """What manifests may refer to: the other videos, their finished files and the sources."""

    videos: frozenset[str]
    sources: dict[str, Source]
    finished_files: dict[str, str]


def check(repo: Repository, media: MediaStore) -> Report:
    """Check the data repository; problems are sorted by video and field."""
    sources, errors = sources_list.parse(repo.read_sources_text())
    report = Report(errors=errors)
    parsed = {
        video: manifest_schema.parse(video, repo.read_manifest_text(video))
        for video in sorted(repo.video_ids())
    }
    finished = {
        video: manifest.finished_file.path
        for video, manifest in parsed.items()
        if not isinstance(manifest, list) and manifest.finished_file is not None
    }
    known = _Known(frozenset(parsed), sources, finished)
    for video, manifest in parsed.items():
        if isinstance(manifest, list):
            report.errors.extend(manifest)
        else:
            report.errors.extend(_check_video(repo, video, manifest, known))
            errors, skipped = _check_timeline(repo, video, manifest, known, media.root)
            report.errors += errors
            report.skipped += skipped
            _check_files(media, video, manifest, report)
    report.errors.sort()
    report.skipped.sort()
    return report


def _check_video(repo: Repository, video: str, parsed: Manifest, known: _Known) -> list[Problem]:
    problems = [problem for rule in RULES for problem in rule(repo, video, parsed)]
    # Origins refer to other videos and the shared sources, beyond one manifest.
    problems += _check_origins(video, parsed, known)
    return problems


def changed_manifest_problems(
    repo: Repository, manifest: Manifest, description_text: str
) -> list[Problem]:
    """Return the problems of a manifest about to be written with the given description text.

    Origins are not checked: they refer beyond the manifest and a change of fields keeps them.
    """
    video = manifest.video_id
    rules = [rule for rule in RULES if rule is not _text_files]
    problems = [problem for rule in rules for problem in rule(repo, video, manifest)]
    problems += _description(video, manifest, description_text)
    return sorted(problems)


def _check_files(media: MediaStore, video: str, parsed: Manifest, report: Report) -> None:
    files = {f"covers.{index}": cover for index, cover in enumerate(parsed.covers)}
    if parsed.finished_file is not None:
        files["finished_file"] = parsed.finished_file
    for name, file in files.items():
        _check_media(media, MediaFile(file.path, file.sha256), video, name, report)


def _check_origins(video: str, manifest: Manifest, known: _Known) -> list[Problem]:
    problems: list[Problem] = []
    for index, origin in enumerate(manifest.origins):
        if origin.source is not None and origin.source not in known.sources:
            problems.append(
                Problem(
                    video,
                    f"origins.{index}.source",
                    f"source {origin.source!r} is not in {sources_list.SOURCES_FILE}",
                )
            )
        name = f"origins.{index}.video"
        if origin.video == video:
            problems.append(Problem(video, name, "a video cannot be its own origin"))
        elif origin.video is not None and origin.video not in known.videos:
            problems.append(Problem(video, name, f"video {origin.video!r} does not exist"))
    return problems


def _check_timeline(
    repo: Repository,
    video: str,
    manifest: Manifest,
    known: _Known,
    media_root: Path | None,
) -> tuple[list[Problem], list[Problem]]:
    """Return the timeline's problems and the checks of it skipped without a media root."""
    if manifest.timeline is None:
        return [], []
    path = repo.text_file(video, manifest.timeline)
    if not path.is_file():
        return [Problem(video, "timeline", "file does not exist")], []
    listed = (
        {timeline.normalise(asset.path) for asset in manifest.assets}
        | {
            timeline.normalise(known.sources[origin.source].path)
            for origin in manifest.origins
            if origin.source in known.sources
        }
        | {
            timeline.normalise(known.finished_files[origin.video])
            for origin in manifest.origins
            if origin.video in known.finished_files
        }
    )
    try:
        used = timeline.used_files(path.read_text(encoding="utf-8"), media_root)
    except timeline.TimelineError as error:
        return [Problem(video, "timeline", str(error))], []
    errors = [Problem(video, "timeline", problem) for problem in used.outside]
    errors += [
        Problem(video, "timeline", f"uses {file!r}, which the manifest does not list")
        for file in sorted(used.files - listed)
    ]
    skipped = []
    if used.needs_media_root:
        problem = "uses absolute paths; give the media root to check them"
        skipped.append(Problem(video, "timeline", problem))
    return errors, skipped


def _check_media(media: MediaStore, file: MediaFile, video: str, name: str, report: Report) -> None:
    if (reason := media.unavailable()) is not None:
        report.skipped.append(Problem(video, name, reason))
        return
    match media.verify(file):
        case Verdict.MISSING:
            report.errors.append(Problem(video, name, f"file {file.path} does not exist"))
        case Verdict.CHECKSUM_MISMATCH:
            report.errors.append(Problem(video, name, f"checksum of {file.path} does not match"))
        case Verdict.OK:
            pass


def _identity(_repo: Repository, video: str, manifest: Manifest) -> Iterator[Problem]:
    if manifest.video_id != video:
        yield Problem(video, "video_id", f"must match the folder name {video!r}")


def _text_files(repo: Repository, video: str, manifest: Manifest) -> Iterator[Problem]:
    path = repo.text_file(video, manifest.description_file)
    if not path.is_file():
        yield Problem(video, "description_file", "file does not exist")
        return
    yield from _description(video, manifest, path.read_text(encoding="utf-8"))


def _description(video: str, manifest: Manifest, text: str) -> Iterator[Problem]:
    yield from _youtube_text(
        video, "description_file", description.render(text, manifest.chapters), MAX_DESCRIPTION
    )
    placeholders = text.count(CHAPTERS_PLACEHOLDER)
    if manifest.chapters and placeholders != 1:
        problem = f"must contain {CHAPTERS_PLACEHOLDER} once, where chapters go"
        yield Problem(video, "description_file", problem)
    if not manifest.chapters and placeholders:
        problem = f"contains {CHAPTERS_PLACEHOLDER} but the video has no chapters"
        yield Problem(video, "description_file", problem)


def _other_text_files(repo: Repository, video: str, manifest: Manifest) -> Iterator[Problem]:
    files = {f"captions.{index}.file": track.file for index, track in enumerate(manifest.captions)}
    if manifest.transcript_file is not None:
        files["transcript_file"] = manifest.transcript_file
    for name, file in files.items():
        if not repo.text_file(video, file).is_file():
            yield Problem(video, name, "file does not exist")
    seen: set[str] = set()
    for index, track in enumerate(manifest.captions):
        if track.language in seen:
            problem = "only one captions track per language"
            yield Problem(video, f"captions.{index}.language", problem)
        seen.add(track.language)


def _chapters(_repo: Repository, video: str, manifest: Manifest) -> Iterator[Problem]:
    if not manifest.chapters:
        return
    if len(manifest.chapters) < MIN_CHAPTERS:
        yield Problem(video, "chapters", f"YouTube needs at least {MIN_CHAPTERS} chapters")
    starts = [description.seconds(chapter.start) for chapter in manifest.chapters]
    if starts[0] != 0:
        yield Problem(video, "chapters.0.start", "the first chapter must start at 00:00")
    for index, (start, end) in enumerate(pairwise(starts)):
        if end - start < MIN_CHAPTER_SECONDS:
            problem = f"a chapter must last at least {MIN_CHAPTER_SECONDS} seconds"
            yield Problem(video, f"chapters.{index}", problem)


def _youtube_text(video: str, name: str, text: str, limit: int) -> Iterator[Problem]:
    if len(text) > limit:
        problem = f"YouTube allows at most {limit} characters, this has {len(text)}"
        yield Problem(video, name, problem)
    if "<" in text or ">" in text:
        yield Problem(video, name, "YouTube does not allow < or >")


def _limits(_repo: Repository, video: str, manifest: Manifest) -> Iterator[Problem]:
    for index, title in enumerate(manifest.titles):
        yield from _youtube_text(video, f"titles.{index}", title, MAX_TITLE)
    for index, tag in enumerate(manifest.tags):
        yield from _youtube_text(video, f"tags.{index}", tag, MAX_TAGS)
    # YouTube counts the commas between tags and the quotes around tags with spaces.
    joined = ",".join(f'"{tag}"' if " " in tag else tag for tag in manifest.tags)
    if len(joined) > MAX_TAGS:
        problem = f"YouTube allows at most {MAX_TAGS} characters, this has {len(joined)}"
        yield Problem(video, "tags", problem)


def _variants(_repo: Repository, video: str, manifest: Manifest) -> Iterator[Problem]:
    limit = MAX_VARIANTS[manifest.kind]
    what = "a long video has at most 3 variants" if limit > 1 else "a Short has at most 1 variant"
    for name, variants in (("titles", manifest.titles), ("covers", manifest.covers)):
        if len(variants) > limit:
            yield Problem(video, name, what)


def _active_variants(_repo: Repository, video: str, manifest: Manifest) -> Iterator[Problem]:
    if not manifest.titles:
        yield Problem(video, "titles", "at least one title is required")
    elif not 0 <= manifest.active_title < len(manifest.titles):
        yield _not_an_index(video, "title", len(manifest.titles))
    if not manifest.covers:
        if manifest.active_cover is not None:
            yield Problem(video, "active_cover", "must be null when there are no covers")
    elif manifest.active_cover is None or not 0 <= manifest.active_cover < len(manifest.covers):
        yield _not_an_index(video, "cover", len(manifest.covers))


def _not_an_index(video: str, variant: str, count: int) -> Problem:
    return Problem(
        video, f"active_{variant}", f"must be the index of a {variant}, from 0 to {count - 1}"
    )


def _test(_repo: Repository, video: str, manifest: Manifest) -> Iterator[Problem]:
    if manifest.test and max(len(manifest.titles), len(manifest.covers)) < 2:  # noqa: PLR2004
        yield Problem(video, "test", "a test needs at least 2 title or cover variants")


def _release(_repo: Repository, video: str, manifest: Manifest) -> Iterator[Problem]:
    # The release date is when YouTube makes the video public; until then it stays private.
    if manifest.release_at is not None and manifest.access != "public":
        problem = "a release date makes the video public then; set access to public"
        yield Problem(video, "release_at", problem)


def _uploads(_repo: Repository, video: str, manifest: Manifest) -> Iterator[Problem]:
    seen = {manifest.upload.youtube_id} if manifest.upload else set()
    for index, upload in enumerate(manifest.previous_uploads):
        if upload.youtube_id in seen:
            problem = f"upload {upload.youtube_id} is listed twice"
            yield Problem(video, f"previous_uploads.{index}.youtube_id", problem)
        seen.add(upload.youtube_id)


def _audio_language(_repo: Repository, video: str, manifest: Manifest) -> Iterator[Problem]:
    # Apply refuses too, but check says so before a plan is made. A video to upload needs it
    # as well: uploaded without it, the video could never be updated.
    to_upload = manifest.upload is None and manifest.finished_file is not None
    if (manifest.upload is not None or to_upload) and manifest.default_audio_language is None:
        problem = (
            "must be set for a video to upload or uploaded; "
            "YouTube sets en-US when an update leaves it out"
        )
        yield Problem(video, "default_audio_language", problem)


def _timeline_required(_repo: Repository, video: str, manifest: Manifest) -> Iterator[Problem]:
    # Only videos already on YouTube may lack a timeline; a new one is edited from its timeline.
    if manifest.upload is None and manifest.timeline is None:
        yield Problem(video, "timeline", "a video that is not uploaded yet needs a timeline")


RULES: list[Rule] = [
    _identity,
    _text_files,
    _other_text_files,
    _chapters,
    _limits,
    _variants,
    _active_variants,
    _test,
    _release,
    _uploads,
    _audio_language,
    _timeline_required,
]
