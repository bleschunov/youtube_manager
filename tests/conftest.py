"""Test harness: run CLI commands against a temporary data repository and a fake YouTube."""

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, override

import keyring
import keyring.backend
import pytest
from fake_youtube import CLIENT_ID, CLIENT_SECRET, FakeYouTube

from youtube_manager.cli import Services, main

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

CHANNEL = "UCfakechannel0000000001"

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
    youtube: FakeYouTube
    # Seconds the tool waited, as between retries; tests never really wait.
    waits: list[float] = field(default_factory=list)

    def __call__(self, *args: str) -> Result:
        self.capsys.readouterr()
        command, *rest = args
        services = Services(self.youtube.transport(), self.youtube.open_browser, self.waits.append)
        exit_code = main([command, "--repo", str(self.repo), *rest], services)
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


class MemoryKeyring(keyring.backend.KeyringBackend):
    """The system keyring, kept in memory so tests never touch the real one."""

    priority = 1

    def __init__(self) -> None:
        # The base initializer reads keyring settings from the environment; none apply here.
        self.entries: dict[tuple[str, str], str] = {}

    @override
    def get_password(self, service: str, username: str) -> str | None:
        return self.entries.get((service, username))

    @override
    def set_password(self, service: str, username: str, password: str) -> None:
        self.entries[(service, username)] = password

    @override
    def delete_password(self, service: str, username: str) -> None:
        del self.entries[(service, username)]


@pytest.fixture(autouse=True)
def memory_keyring() -> Iterator[MemoryKeyring]:
    previous = keyring.get_keyring()
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(previous)


@pytest.fixture(autouse=True)
def no_ci_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN"):
        monkeypatch.delenv(f"YOUTUBE_MANAGER_{name}", raising=False)


@pytest.fixture
def youtube() -> FakeYouTube:
    return FakeYouTube()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "data"
    path.mkdir()
    return path


@pytest.fixture
def cli(repo: Path, capsys: pytest.CaptureFixture[str], youtube: FakeYouTube) -> Cli:
    return Cli(repo, capsys, youtube)


@pytest.fixture
def connected(youtube: FakeYouTube, repo: Path, monkeypatch: pytest.MonkeyPatch) -> FakeYouTube:
    """A configured channel with CI credentials for it."""
    youtube.add_channel(CHANNEL, "Серф")
    (repo / "channel.json").write_text(
        json.dumps({"format_version": 1, "channel_id": CHANNEL}), encoding="utf-8"
    )
    monkeypatch.setenv("YOUTUBE_MANAGER_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("YOUTUBE_MANAGER_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("YOUTUBE_MANAGER_REFRESH_TOKEN", youtube.grant_refresh_token(CHANNEL))
    return youtube
