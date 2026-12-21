"""Test harness: run CLI commands against a temporary data repository."""

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from youtube_manager.cli import main

if TYPE_CHECKING:
    from pathlib import Path

type JSON = dict[str, object] | list[object] | str | int | float | bool | None


@dataclass(frozen=True)
class Result:
    exit_code: int
    out: str
    err: str

    def json(self) -> JSON:
        parsed: JSON = json.loads(self.out)
        return parsed


@dataclass(frozen=True)
class Cli:
    """Runs `youtube-manager` in-process with `--repo` pointing at a temp data repo."""

    repo: Path
    capsys: pytest.CaptureFixture[str]

    def __call__(self, *args: str) -> Result:
        self.capsys.readouterr()
        command, *rest = args
        exit_code = main([command, "--repo", str(self.repo), *rest])
        captured = self.capsys.readouterr()
        return Result(exit_code, captured.out, captured.err)

    def video_dir(self, video_id: str) -> Path:
        return self.repo / "videos" / video_id

    def read_manifest(self, video_id: str) -> dict[str, object]:
        manifest: dict[str, object] = json.loads(
            (self.video_dir(video_id) / "manifest.json").read_text(encoding="utf-8")
        )
        return manifest

    def write_manifest(self, video_id: str, manifest: dict[str, object]) -> None:
        (self.video_dir(video_id) / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
        )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "data"
    path.mkdir()
    return path


@pytest.fixture
def cli(repo: Path, capsys: pytest.CaptureFixture[str]) -> Cli:
    return Cli(repo, capsys)
