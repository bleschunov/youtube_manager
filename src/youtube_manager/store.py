"""Manifest store: reads and atomically writes the data repository. Knows nothing about YouTube."""

import json
import os
import tempfile
from pathlib import Path
from typing import Literal

from youtube_manager import manifest as manifest_schema, timeline
from youtube_manager.errors import UserError
from youtube_manager.sources import SOURCES_FILE

VIDEOS_DIR = "videos"
MANIFEST_FILE = "manifest.json"


def write_atomically(path: Path, text: str) -> None:
    """Write text so that readers see either the old file or the complete new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
            file.write(text)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_json(path: Path, data: object) -> None:
    """Write data as stable, human-diffable JSON."""
    write_atomically(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


class Repository:
    """A data repository holding one folder per video, named by its video ID."""

    def __init__(self, root: Path) -> None:
        """Open the data repository at root."""
        self.root = root

    def video_dir(self, video_id: str) -> Path:
        """Return the folder of a video."""
        return self.root / VIDEOS_DIR / video_id

    def video_ids(self) -> list[str]:
        """Return the IDs of all videos, sorted."""
        videos = self.root / VIDEOS_DIR
        if not videos.is_dir():
            return []
        return sorted(path.name for path in videos.iterdir() if (path / MANIFEST_FILE).is_file())

    def has_manifest(self, video_id: str) -> bool:
        """Return whether the video has a manifest."""
        return (self.video_dir(video_id) / MANIFEST_FILE).is_file()

    def write_video(self, manifest: manifest_schema.Manifest, description: str) -> None:
        """Write a video's description and then its manifest, which makes the video exist."""
        write_atomically(self.text_file(manifest.video_id, manifest.description_file), description)
        folder = self.video_dir(manifest.video_id)
        write_json(folder / MANIFEST_FILE, manifest_schema.dump(manifest))

    def write_manifest(self, manifest: manifest_schema.Manifest) -> None:
        """Replace a video's manifest."""
        path = self.video_dir(manifest.video_id) / MANIFEST_FILE
        write_json(path, manifest_schema.dump(manifest))

    def read_manifest_text(self, video_id: str) -> str:
        """Return the raw text of a video's manifest."""
        return (self.video_dir(video_id) / MANIFEST_FILE).read_text(encoding="utf-8")

    def read_sources_text(self) -> str | None:
        """Return the raw text of the shared sources list, or None if there is none yet."""
        path = self.root / SOURCES_FILE
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def text_file(self, video_id: str, name: str) -> Path:
        """Return the path of a text file kept in a video's folder."""
        return self.video_dir(video_id) / name

    def write_text(self, video_id: str, name: str, text: str) -> None:
        """Replace a text file kept in a video's folder."""
        write_atomically(self.text_file(video_id, name), text)

    def create_video(
        self, video_id: str, title: str, kind: Literal["long", "short"] = "long"
    ) -> Path:
        """Create a video folder with its manifest; video IDs are unique and never reused."""
        if not video_id:
            msg = "the words give an empty video ID; use Russian or Latin letters or digits"
            raise UserError(msg)
        folder = self.video_dir(video_id)
        if folder.exists():
            msg = f"video {video_id} already exists; choose other words"
            raise UserError(msg)
        manifest = manifest_schema.new_manifest(video_id, title, kind)
        if isinstance(manifest, list):
            raise UserError("; ".join(str(problem) for problem in manifest))
        write_atomically(self.text_file(video_id, manifest.description_file), "")
        if manifest.timeline is not None:
            write_json(self.text_file(video_id, manifest.timeline), timeline.empty(video_id))
        write_json(folder / MANIFEST_FILE, manifest_schema.dump(manifest))
        return folder
