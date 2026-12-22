"""The description as YouTube sees it: the text file with the chapters rendered into it."""

import re
from itertools import pairwise

from youtube_manager.manifest import Chapter

CHAPTERS_PLACEHOLDER = "{{chapters}}"
# YouTube shows chapters only when there are enough of them, the first at 00:00, none too short.
MIN_CHAPTERS = 3
MIN_CHAPTER_SECONDS = 10
_CHAPTER_LINE = re.compile(r"((?:\d+:)?[0-5]?\d:[0-5]\d) (\S.*)")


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


def unrender(rendered: str) -> tuple[str, list[Chapter]]:
    """Return the text and chapters that render to a description as YouTube holds it.

    The first run of `start title` lines that YouTube would show as chapters becomes the
    placeholder; a description without one is its own text, with no chapters.
    """
    lines = rendered.split("\n")
    start = 0
    while start < len(lines):
        end = start
        while end < len(lines) and _CHAPTER_LINE.fullmatch(lines[end]):
            end += 1
        if end == start:
            start += 1
            continue
        chapters = [_chapter(line) for line in lines[start:end]]
        if _shown_by_youtube(chapters):
            text = "\n".join([*lines[:start], CHAPTERS_PLACEHOLDER, *lines[end:]])
            return text, chapters
        start = end
    return rendered, []


def _chapter(line: str) -> Chapter:
    match = _CHAPTER_LINE.fullmatch(line)
    assert match is not None  # noqa: S101 - only matching lines are passed
    return Chapter(start=match[1], title=match[2])


def _shown_by_youtube(chapters: list[Chapter]) -> bool:
    starts = [seconds(chapter.start) for chapter in chapters]
    return (
        len(starts) >= MIN_CHAPTERS
        and starts[0] == 0
        and all(end - start >= MIN_CHAPTER_SECONDS for start, end in pairwise(starts))
    )
