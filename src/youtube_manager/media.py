"""Media store: finds the files manifests refer to and verifies their checksums (ADR 0004).

Media lives outside git. Manifests refer to a file by a path relative to the media root plus
its checksum. Everything else asks a `MediaStore`, so another storage can be added later.
"""

import hashlib
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path


class Verdict(Enum):
    """What verifying one media file found."""

    OK = "ok"
    MISSING = "missing"
    CHECKSUM_MISMATCH = "checksum mismatch"


@dataclass(frozen=True)
class MediaFile:
    """A reference to a media file: its path relative to the media root and its checksum."""

    path: str
    sha256: str


class MediaStore(Protocol):
    """Where media files are kept. It may be unavailable, as the drive is to CI."""

    def unavailable(self) -> str | None:
        """Return why the media cannot be reached now, or None when it can."""
        ...

    def verify(self, file: MediaFile) -> Verdict:
        """Return whether an available file exists with the expected checksum."""
        ...


def open_media_store(root: Path | None) -> MediaStore:
    """Return the media store for the configured root; None means none is configured."""
    return _Unconfigured() if root is None else LocalMediaStore(root)


class _Unconfigured:
    def unavailable(self) -> str:
        return "no media root is configured"

    def verify(self, file: MediaFile) -> Verdict:
        raise NotImplementedError(file)


class LocalMediaStore:
    """Media in a local folder, such as an external drive."""

    def __init__(self, root: Path) -> None:
        """Open the media store rooted at root."""
        self.root = root

    def unavailable(self) -> str | None:
        """Return why the media cannot be reached now, or None when it can."""
        if not self.root.is_dir():
            return f"media root {self.root} is unavailable"
        return None

    def verify(self, file: MediaFile) -> Verdict:
        """Return whether an available file exists with the expected checksum."""
        path = self.root / file.path
        if not path.is_file():
            return Verdict.MISSING
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        return Verdict.OK if digest == file.sha256 else Verdict.CHECKSUM_MISMATCH
