"""Video IDs from Russian words, by one fixed transliteration table."""

import re

# Fixed forever: changing a letter would spell the same word two ways across the repository.
TABLE = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
    "я": "ya",
}  # fmt: skip


def video_id(words: list[str]) -> str:
    """Return the video ID for the given words: lowercase Latin, joined by hyphens."""
    latin = "".join(TABLE.get(char, char) for char in " ".join(words).lower())
    return "-".join(re.findall(r"[a-z0-9]+", latin))
