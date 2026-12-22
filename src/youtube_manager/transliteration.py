"""Video IDs from Russian words, by one fixed transliteration table."""

import re
import unicodedata

from youtube_manager.errors import UserError

# Fixed forever: changing a letter would spell the same word two ways across the repository.
TABLE = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
    "я": "ya",
    # Ukrainian and Belarusian letters Russian lacks.
    "і": "i", "ї": "yi", "є": "ye", "ґ": "g", "ў": "w",
}  # fmt: skip


def video_id(words: list[str]) -> str:
    """Return the video ID for the given words: lowercase Latin, joined by hyphens.

    Punctuation, spaces and symbols separate words; Latin letters lose their diacritics.
    A letter or digit the table cannot spell is refused rather than dropped.
    """
    latin, unknown = _transliterate(" ".join(words))
    if unknown:
        names = ", ".join(repr(char) for char in unknown)
        msg = f"cannot transliterate {names}; use Russian or Latin letters and digits"
        raise UserError(msg)
    return latin


def proposed_id(words: list[str]) -> str:
    """Return an ID to propose for review, leaving out letters the table cannot spell."""
    latin, _ = _transliterate(" ".join(words))
    return latin


def _transliterate(text: str) -> tuple[str, list[str]]:
    parts: list[str] = []
    unknown: list[str] = []
    for char in text.lower():
        spelled = TABLE.get(char)
        if spelled is None:
            spelled = _fold(char)
            if spelled is None:
                spelled = " "
                if char not in unknown:
                    unknown.append(char)
        parts.append(spelled)
    return "-".join(re.findall(r"[a-z0-9]+", "".join(parts))), unknown


def _fold(char: str) -> str | None:
    """Return a character as ASCII, a space for a separator, or None for a foreign letter."""
    folded = "".join(c for c in unicodedata.normalize("NFKD", char) if not unicodedata.combining(c))
    if re.fullmatch(r"[a-z0-9]*", folded):
        return folded
    if not unicodedata.category(char).startswith(("L", "N")):
        return " "
    return None
