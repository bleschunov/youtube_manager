"""Validation of every manifest in the data repository, before YouTube is involved."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from youtube_manager import manifest as manifest_schema
from youtube_manager.media import MediaFile, MediaStore, Verdict
from youtube_manager.problems import Problem

if TYPE_CHECKING:
    from youtube_manager.store import Repository


@dataclass
class Report:
    """What check found: problems, and checks that could not run, such as media off the drive."""

    errors: list[Problem] = field(default_factory=list)
    skipped: list[Problem] = field(default_factory=list)


def check(repo: Repository, media: MediaStore) -> Report:
    """Check the data repository; problems are sorted by video and field."""
    report = Report()
    for video in repo.video_ids():
        _check_video(repo, media, video, report)
    report.errors.sort()
    report.skipped.sort()
    return report


def _check_video(repo: Repository, media: MediaStore, video: str, report: Report) -> None:
    parsed = manifest_schema.parse(video, repo.read_manifest_text(video))
    if isinstance(parsed, list):
        report.errors.extend(parsed)
        return
    if parsed.video_id != video:
        report.errors.append(Problem(video, "video_id", f"must match the folder name {video!r}"))
    if not repo.text_file(video, parsed.description_file).is_file():
        report.errors.append(Problem(video, "description_file", "file does not exist"))
    if parsed.finished_file is not None:
        file = MediaFile(parsed.finished_file.path, parsed.finished_file.sha256)
        _check_media(media, file, video, "finished_file", report)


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
