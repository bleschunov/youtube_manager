import json
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli


@pytest.fixture(autouse=True)
def _no_media_root_in_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YOUTUBE_MANAGER_MEDIA_ROOT", raising=False)


@pytest.fixture
def media(tmp_path: Path) -> Path:
    path = tmp_path / "media"
    path.mkdir()
    return path


def _put(media: Path, path: str) -> None:
    file = media / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"media")


def _video(cli: Cli, words: str, title: str) -> str:
    data = cli("new", *words.split(), "--title", title, "--json").json()
    assert isinstance(data, dict)
    return str(data["video_id"])


def _missing(cli: Cli, media: Path) -> object:
    result = cli("import", "--match", "--media-root", str(media), "--json")
    data = result.json()
    assert isinstance(data, dict)
    assert result.exit_code == 0, data
    return data["missing_pairs"]


def test_videos_without_a_finished_file_are_reported(cli: Cli, media: Path) -> None:
    _video(cli, "первый серф", "Первый серф")
    _video(cli, "волна", "Волна")
    _put(media, "finished/Первый серф.mp4")

    missing = _missing(cli, media)

    assert isinstance(missing, dict)
    assert missing["videos_without_file"] == {"count": 1, "items": ["volna"]}


def test_finished_files_recorded_in_no_manifest_are_reported(cli: Cli, media: Path) -> None:
    _video(cli, "первый серф", "Первый серф")
    _video(cli, "волна", "Волна")
    _video(cli, "большая волна", "Большая волна")
    _put(media, "finished/Первый серф.mp4")
    _put(media, "finished/Закат.mov")
    _put(media, "finished/Большая.mp4")  # doubtful: fewer words than a title
    _put(media, "finished/notes.txt")

    missing = _missing(cli, media)

    assert isinstance(missing, dict)
    assert missing["files_without_video"] == {
        "count": 2,
        "items": ["finished/Большая.mp4", "finished/Закат.mov"],
    }


def _origins(cli: Cli, video_id: str, *origins: dict[str, str]) -> None:
    manifest = cli.read_manifest(video_id)
    manifest["origins"] = list(origins)
    cli.write_manifest(video_id, manifest)


def test_sources_no_video_is_made_from_are_reported(cli: Cli, media: Path) -> None:
    surf = _video(cli, "первый серф", "Первый серф")
    _put(media, "sources/Бали/GX010123.MP4")
    _put(media, "sources/Бали/GX010124.MP4")
    _put(media, "sources/Бали/GX010125.WAV")
    _missing(cli, media)
    _origins(cli, surf, {"source": "bali-gx010123"})

    missing = _missing(cli, media)

    assert isinstance(missing, dict)
    assert missing["sources_without_video"] == {
        "count": 2,
        "items": ["bali-gx010124", "bali-gx010125"],
    }


def test_videos_that_lead_back_to_no_source_are_reported(cli: Cli, media: Path, repo: Path) -> None:
    (repo / "sources.json").write_text(
        json.dumps({"format_version": 1, "sources": [{"id": "gx1", "path": "sources/gx1.mp4"}]}),
        encoding="utf-8",
    )
    surf = _video(cli, "серф", "Серф")
    surf_short = _video(cli, "серф шортс", "Серф шортс")
    talk = _video(cli, "разговор", "Разговор")
    talk_short = _video(cli, "разговор шортс", "Разговор шортс")
    loop_a = _video(cli, "петля а", "Петля А")
    loop_b = _video(cli, "петля б", "Петля Б")
    _origins(cli, surf, {"source": "gx1"})
    _origins(cli, surf_short, {"video": surf})
    _origins(cli, talk_short, {"video": talk})
    _origins(cli, loop_a, {"video": loop_b})
    _origins(cli, loop_b, {"video": loop_a})

    missing = _missing(cli, media)

    assert isinstance(missing, dict)
    assert missing["videos_without_source"] == {
        "count": 4,
        "items": ["petlya-a", "petlya-b", "razgovor", "razgovor-shorts"],
    }


def test_people_see_each_kind_of_missing_pair_with_its_count(cli: Cli, media: Path) -> None:
    _video(cli, "волна", "Волна")
    _put(media, "finished/Закат.mov")

    result = cli("import", "--match", "--media-root", str(media))

    assert result.exit_code == 0
    assert "videos without a file (1): volna" in result.out
    assert "files without a video (1): finished/Закат.mov" in result.out
    assert "sources without a video (0)" in result.out
    assert "videos without a source (1): volna" in result.out
