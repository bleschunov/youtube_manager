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

    @property
    def root(self) -> Path | None:
        """Return the local folder media paths are relative to, or None when none is set."""
        ...

    def unavailable(self) -> str | None:
        """Return why the media cannot be reached now, or None when it can."""
        ...

    def verify(self, file: MediaFile) -> Verdict:
        """Return whether an available file exists with the expected checksum."""
        ...

    def files(self, folder: str) -> list[str]:
        """Return the paths of the visible files under a folder of an available store, sorted."""
        ...

    def checksum(self, path: str) -> str:
        """Return the SHA-256 checksum of an available file."""
        ...

    def media_path(self, file: Path) -> str | None:
        """Return the media path of an existing local file in the store, or None if it is not."""
        ...

    def read(self, path: str) -> bytes:
        """Return the content of an available file."""
        ...

    def size(self, path: str) -> int:
        """Return the size in bytes of an available file."""
        ...

    def read_range(self, path: str, offset: int, length: int) -> bytes:
        """Return up to length bytes of an available file from offset on."""
        ...


def open_media_store(root: Path | None) -> MediaStore:
    """Return the media store for the configured root; None means none is configured."""
    return _Unconfigured() if root is None else LocalMediaStore(root)


class _Unconfigured:
    root = None

    def unavailable(self) -> str:
        return "no media root is configured"

    def verify(self, file: MediaFile) -> Verdict:
        raise NotImplementedError(file)

    def files(self, folder: str) -> list[str]:
        raise NotImplementedError(folder)

    def checksum(self, path: str) -> str:
        raise NotImplementedError(path)

    def media_path(self, file: Path) -> None:
        del file

    def read(self, path: str) -> bytes:
        raise NotImplementedError(path)

    def size(self, path: str) -> int:
        raise NotImplementedError(path)

    def read_range(self, path: str, offset: int, length: int) -> bytes:
        raise NotImplementedError(path, offset, length)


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
        if not (self.root / file.path).is_file():
            return Verdict.MISSING
        return Verdict.OK if self.checksum(file.path) == file.sha256 else Verdict.CHECKSUM_MISMATCH

    def files(self, folder: str) -> list[str]:
        """Return the paths of the visible files under a folder, sorted; none if it is absent."""
        found = (self.root / folder).rglob("*")
        return sorted(
            path.relative_to(self.root).as_posix()
            for path in found
            # Hidden files include the ._ companions macOS leaves on external drives.
            if path.is_file() and not path.name.startswith(".")
        )

    def checksum(self, path: str) -> str:
        """Return the SHA-256 checksum of a file."""
        with (self.root / path).open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    def read(self, path: str) -> bytes:
        """Return the content of a file."""
        return (self.root / path).read_bytes()

    def size(self, path: str) -> int:
        """Return the size in bytes of a file."""
        return (self.root / path).stat().st_size

    def read_range(self, path: str, offset: int, length: int) -> bytes:
        """Return up to length bytes of a file from offset on, without reading the rest."""
        with (self.root / path).open("rb") as stream:
            stream.seek(offset)
            return stream.read(length)

    def media_path(self, file: Path) -> str | None:
        """Return the media path of an existing file under the root, or None if it is not."""
        if not file.is_file() or not self.root.is_dir():
            return None
        resolved = file.resolve()
        if not resolved.is_relative_to(self.root.resolve()):
            return None
        return resolved.relative_to(self.root.resolve()).as_posix()
