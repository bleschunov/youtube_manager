"""Test harness: run CLI commands against a temporary data repository and a fake YouTube."""

import hashlib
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

    from fake_youtube import FakeVideo

CHANNEL = "UCfakechannel0000000001"
FILM = b"\x00\x00\x00\x18ftypmp42 the finished film" * 40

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


@pytest.fixture(autouse=True)
def no_media_root_in_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YOUTUBE_MANAGER_MEDIA_ROOT", raising=False)


def upload(
    youtube: FakeYouTube, youtube_id: str = "aaaaaaaaaa1", title: str = "Первый серф"
) -> FakeVideo:
    """Put a video in Russian on the channel."""
    video = youtube.add_video(CHANNEL, youtube_id, title=title)
    video.snippet |= {"defaultLanguage": "ru", "defaultAudioLanguage": "ru"}
    return video


def import_channel(cli: Cli) -> None:
    """Import every upload of the channel with the proposed video IDs."""
    assert cli("import").exit_code == 0
    assert cli("import", "--write").exit_code == 0


def edit(cli: Cli, video_id: str, **fields: object) -> None:
    manifest = cli.read_manifest(video_id)
    manifest |= fields
    cli.write_manifest(video_id, manifest)


def save_plan(cli: Cli, tmp_path: Path) -> str:
    """Save a plan for apply and return its path."""
    saved = tmp_path / "plan.json"
    assert cli("plan", "--out", str(saved)).exit_code == 0
    return str(saved)


def ready_to_upload(cli: Cli, media: Path, content: bytes = FILM) -> None:
    """Create pervyy-serf with a finished file on the drive and no upload."""
    assert cli("new", "Первый", "серф", "--title", "Мой первый серф").exit_code == 0
    path = media / "finished" / "pervyy-serf.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    edit(
        cli,
        "pervyy-serf",
        finished_file={
            "path": "finished/pervyy-serf.mp4",
            "sha256": hashlib.sha256(content).hexdigest(),
        },
        default_language="ru",
        default_audio_language="ru",
        tags=["серф"],
    )
    cli.video_dir("pervyy-serf").joinpath("description.md").write_text("Едем на океан.")
