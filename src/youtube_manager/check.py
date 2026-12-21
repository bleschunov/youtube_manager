"""Validation of every manifest in the data repository, before YouTube is involved."""

from typing import TYPE_CHECKING

from youtube_manager import manifest as manifest_schema
from youtube_manager.problems import Problem

if TYPE_CHECKING:
    from youtube_manager.store import Repository


def check(repo: Repository) -> list[Problem]:
    """Return every problem in the data repository, sorted by video and field."""
    problems: list[Problem] = []
    for video in repo.video_ids():
        problems.extend(_check_video(repo, video))
    return sorted(problems)


def _check_video(repo: Repository, video: str) -> list[Problem]:
    parsed = manifest_schema.parse(video, repo.read_manifest_text(video))
    if isinstance(parsed, list):
        return parsed
    problems: list[Problem] = []
    if parsed.video_id != video:
        problems.append(Problem(video, "video_id", f"must match the folder name {video!r}"))
    if not repo.text_file(video, parsed.description_file).is_file():
        problems.append(Problem(video, "description_file", "file does not exist"))
    return problems
