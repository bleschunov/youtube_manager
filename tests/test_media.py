import hashlib
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli

VIDEO = "pervyy-serf"


@pytest.fixture(autouse=True)
def _no_media_root_in_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YOUTUBE_MANAGER_MEDIA_ROOT", raising=False)


@pytest.fixture
def media(tmp_path: Path) -> Path:
    path = tmp_path / "media"
    path.mkdir()
    return path


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _video_with_finished_file(cli: Cli, path: str, sha256: str) -> None:
    cli("new", "первый", "серф")
    manifest = cli.read_manifest(VIDEO)
    manifest["finished_file"] = {"path": path, "sha256": sha256}
    cli.write_manifest(VIDEO, manifest)


def test_check_reports_a_finished_file_missing_from_the_media_root(cli: Cli, media: Path) -> None:
    _video_with_finished_file(cli, "finished/pervyy-serf.mp4", _sha256(b"video"))

    result = cli("check", "--media-root", str(media), "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "errors": [
            {
                "video": VIDEO,
                "field": "finished_file",
                "problem": "file finished/pervyy-serf.mp4 does not exist",
            }
        ],
        "skipped": [],
    }


def _media_errors(cli: Cli, media: Path | None) -> list[dict[str, str]]:
    options = [] if media is None else ["--media-root", str(media)]
    result = cli("check", *options, "--json")
    data = result.json()
    assert isinstance(data, dict)
    errors: list[dict[str, str]] = data["errors"]  # type: ignore[assignment]
    return errors


def test_check_reports_a_finished_file_whose_checksum_differs(cli: Cli, media: Path) -> None:
    (media / "finished").mkdir()
    (media / "finished" / "pervyy-serf.mp4").write_bytes(b"altered video")
    _video_with_finished_file(cli, "finished/pervyy-serf.mp4", _sha256(b"video"))

    assert _media_errors(cli, media) == [
        {
            "video": VIDEO,
            "field": "finished_file",
            "problem": "checksum of finished/pervyy-serf.mp4 does not match",
        }
    ]


def test_check_accepts_a_finished_file_with_the_recorded_checksum(cli: Cli, media: Path) -> None:
    (media / "finished").mkdir()
    (media / "finished" / "pervyy-serf.mp4").write_bytes(b"video")
    _video_with_finished_file(cli, "finished/pervyy-serf.mp4", _sha256(b"video"))

    result = cli("check", "--media-root", str(media), "--json")

    assert result.exit_code == 0
    assert result.json() == {"ok": True, "errors": [], "skipped": []}


def test_check_skips_media_when_the_media_root_is_not_connected(cli: Cli, tmp_path: Path) -> None:
    _video_with_finished_file(cli, "finished/pervyy-serf.mp4", _sha256(b"video"))
    unplugged = tmp_path / "unplugged-drive"

    result = cli("check", "--media-root", str(unplugged), "--json")

    assert result.exit_code == 0
    assert result.json() == {
        "ok": True,
        "errors": [],
        "skipped": [
            {
                "video": VIDEO,
                "field": "finished_file",
                "problem": f"media root {unplugged} is unavailable",
            }
        ],
    }


def test_check_skips_media_when_no_media_root_is_configured(cli: Cli) -> None:
    _video_with_finished_file(cli, "finished/pervyy-serf.mp4", _sha256(b"video"))

    result = cli("check", "--json")

    assert result.exit_code == 0
    assert result.json() == {
        "ok": True,
        "errors": [],
        "skipped": [
            {"video": VIDEO, "field": "finished_file", "problem": "no media root is configured"}
        ],
    }


def test_check_takes_the_media_root_from_the_environment(
    cli: Cli, media: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("YOUTUBE_MANAGER_MEDIA_ROOT", str(media))
    _video_with_finished_file(cli, "finished/pervyy-serf.mp4", _sha256(b"video"))

    assert _media_errors(cli, media=None) == [
        {
            "video": VIDEO,
            "field": "finished_file",
            "problem": "file finished/pervyy-serf.mp4 does not exist",
        }
    ]


def test_check_tells_people_which_media_checks_were_skipped(cli: Cli) -> None:
    _video_with_finished_file(cli, "finished/pervyy-serf.mp4", _sha256(b"video"))

    result = cli("check")

    assert result.exit_code == 0
    assert result.out == (
        "all manifests are valid\n"
        "skipped: pervyy-serf: finished_file: no media root is configured\n"
    )


@pytest.mark.parametrize("path", ["/Volumes/drive/serf.mp4", "../serf.mp4", "finished/../../x"])
def test_check_reports_a_media_path_outside_the_media_root(cli: Cli, path: str) -> None:
    _video_with_finished_file(cli, path, _sha256(b"video"))

    assert _media_errors(cli, media=None) == [
        {
            "video": VIDEO,
            "field": "finished_file.path",
            "problem": "must be a path inside the media root",
        }
    ]


@pytest.mark.parametrize("sha256", ["abc", "Z" * 64, _sha256(b"video").upper()])
def test_check_reports_a_checksum_that_is_not_a_sha256_digest(cli: Cli, sha256: str) -> None:
    _video_with_finished_file(cli, "finished/pervyy-serf.mp4", sha256)

    assert _media_errors(cli, media=None) == [
        {
            "video": VIDEO,
            "field": "finished_file.sha256",
            "problem": "must be 64 lowercase hexadecimal digits",
        }
    ]
