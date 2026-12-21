"""The description as YouTube sees it: the text file with the chapters rendered into it."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from youtube_manager.manifest import Chapter

CHAPTERS_PLACEHOLDER = "{{chapters}}"


def seconds(timestamp: str) -> int:
    """Return the number of seconds a `MM:SS` or `H:MM:SS` timestamp stands for."""
    total = 0
    for part in timestamp.split(":"):
        total = total * 60 + int(part)
    return total


def render(text: str, chapters: list[Chapter]) -> str:
    """Return the description with the placeholder replaced by one `start title` line each."""
    lines = "\n".join(f"{chapter.start} {chapter.title}" for chapter in chapters)
    return text.replace(CHAPTERS_PLACEHOLDER, lines)
