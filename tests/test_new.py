import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli


def test_new_creates_video_folder_named_by_transliterated_id(cli: Cli, repo: Path) -> None:
    result = cli("new", "Первый", "серф")

    assert result.exit_code == 0
    manifest = json.loads((repo / "videos" / "pervyy-serf" / "manifest.json").read_text())
    assert manifest["video_id"] == "pervyy-serf"


def test_new_refuses_an_id_that_already_exists(cli: Cli, repo: Path) -> None:
    cli("new", "первый", "серф", "--title", "Мой первый серф")

    result = cli("new", "Первый", "СЕРФ")

    assert result.exit_code == 1
    assert "pervyy-serf" in result.err
    manifest = json.loads((repo / "videos" / "pervyy-serf" / "manifest.json").read_text())
    assert manifest["title"] == "Мой первый серф"


def test_new_refuses_words_with_nothing_to_transliterate(cli: Cli, repo: Path) -> None:
    result = cli("new", "!!!")

    assert result.exit_code == 1
    assert not (repo / "videos").exists()


def test_new_refuses_a_blank_title(cli: Cli, repo: Path) -> None:
    result = cli("new", "первый", "серф", "--title", " ")

    assert result.exit_code == 1
    assert result.err == "error: pervyy-serf: title: must not be empty\n"
    assert not (repo / "videos").exists()


def test_new_reports_the_created_video_as_json(cli: Cli, repo: Path) -> None:
    result = cli("new", "Первый", "серф", "--json")

    assert result.exit_code == 0
    assert result.json() == {
        "ok": True,
        "video_id": "pervyy-serf",
        "path": str(repo / "videos" / "pervyy-serf"),
    }


def test_new_reports_a_refusal_as_json(cli: Cli) -> None:
    cli("new", "первый", "серф")

    result = cli("new", "первый", "серф", "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "error": "video pervyy-serf already exists; choose other words",
    }


def test_new_writes_a_manifest_with_format_version_and_empty_description(
    cli: Cli, repo: Path
) -> None:
    cli("new", "первый", "серф")

    folder = repo / "videos" / "pervyy-serf"
    assert json.loads((folder / "manifest.json").read_text()) == {
        "format_version": 1,
        "video_id": "pervyy-serf",
        "title": "первый серф",
        "description_file": "description.md",
        "tags": [],
        "origins": [],
        "assets": [],
        "timeline": "timeline.otio",
    }
    assert (folder / "description.md").read_text() == ""
    assert sorted(path.name for path in folder.iterdir()) == [
        "description.md",
        "manifest.json",
        "timeline.otio",
    ]
    timeline = json.loads((folder / "timeline.otio").read_text())
    assert timeline["OTIO_SCHEMA"] == "Timeline.1"
    assert timeline["tracks"]["children"] == []
