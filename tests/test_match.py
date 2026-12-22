import hashlib
import json
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli

MATCHES = "import/file-matches.json"


@pytest.fixture(autouse=True)
def _no_media_root_in_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YOUTUBE_MANAGER_MEDIA_ROOT", raising=False)


@pytest.fixture
def media(tmp_path: Path) -> Path:
    path = tmp_path / "media"
    path.mkdir()
    return path


def _put(media: Path, path: str, content: bytes = b"video") -> str:
    file = media / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def _video(cli: Cli, words: str, title: str, youtube_id: str | None = None) -> str:
    result = cli("new", *words.split(), "--title", title, "--json")
    data = result.json()
    assert isinstance(data, dict)
    video_id = str(data["video_id"])
    if youtube_id is not None:
        manifest = cli.read_manifest(video_id)
        manifest["upload"] = {"youtube_id": youtube_id, "uploaded_on": "2024-01-01"}
        cli.write_manifest(video_id, manifest)
    return video_id


def _match(cli: Cli, media: Path) -> dict[str, object]:
    result = cli("import", "--match", "--media-root", str(media), "--json")
    data = result.json()
    assert isinstance(data, dict)
    assert result.exit_code == 0, data
    return data


def test_a_file_named_after_the_title_fills_in_the_finished_file(cli: Cli, media: Path) -> None:
    _video(cli, "первый серф", "Первый серф!")
    _video(cli, "волна", "Волна")
    sha256 = _put(media, "finished/Первый серф.mp4")

    data = _match(cli, media)
    del data["missing_pairs"]

    assert data == {
        "ok": True,
        "matched": [{"video_id": "pervyy-serf", "path": "finished/Первый серф.mp4"}],
        "doubtful": 0,
        "list": MATCHES,
        "sources_added": 0,
    }
    assert cli.read_manifest("pervyy-serf")["finished_file"] == {
        "path": "finished/Первый серф.mp4",
        "sha256": sha256,
    }
    assert "finished_file" not in cli.read_manifest("volna")
    assert cli("check", "--media-root", str(media)).exit_code == 0


def test_a_file_named_with_the_youtube_id_matches_its_upload(cli: Cli, media: Path) -> None:
    _video(cli, "первый серф", "Первый серф", youtube_id="aaaaaaaaaa1")
    _video(cli, "волна", "Волна", youtube_id="aaaaaaaaaa2")
    _put(media, "finished/Old name [aaaaaaaaaa2].MP4")

    data = _match(cli, media)

    assert data["matched"] == [{"video_id": "volna", "path": "finished/Old name [aaaaaaaaaa2].MP4"}]


def _read_matches(repo: Path) -> list[dict[str, object]]:
    data = json.loads((repo / MATCHES).read_text(encoding="utf-8"))
    assert data["format_version"] == 1
    files: list[dict[str, object]] = data["files"]
    return files


def test_a_file_that_fits_several_videos_is_listed_as_doubtful(
    cli: Cli, media: Path, repo: Path
) -> None:
    _video(cli, "серф бали", "Серф")
    _video(cli, "серф португалия", "Серф")
    _put(media, "finished/Серф.mp4")

    data = _match(cli, media)

    assert (data["matched"], data["doubtful"]) == ([], 1)
    assert _read_matches(repo) == [
        {
            "path": "finished/Серф.mp4",
            "candidates": ["serf-bali", "serf-portugaliya"],
            "decision": None,
        }
    ]
    assert "finished_file" not in cli.read_manifest("serf-bali")


def test_two_files_that_fit_one_video_are_both_doubtful(cli: Cli, media: Path, repo: Path) -> None:
    _video(cli, "первый серф", "Первый серф")
    _put(media, "finished/Первый серф.mp4")
    _put(media, "finished/2024/Первый серф.mov")

    data = _match(cli, media)

    assert (data["matched"], data["doubtful"]) == ([], 2)
    assert [(e["path"], e["candidates"]) for e in _read_matches(repo)] == [
        ("finished/2024/Первый серф.mov", ["pervyy-serf"]),
        ("finished/Первый серф.mp4", ["pervyy-serf"]),
    ]
    assert "finished_file" not in cli.read_manifest("pervyy-serf")


def _decide(repo: Path, decisions: dict[str, str | bool]) -> None:
    files = [e | {"decision": decisions.get(str(e["path"]))} for e in _read_matches(repo)]
    (repo / MATCHES).write_text(
        json.dumps({"format_version": 1, "files": files}, ensure_ascii=False), encoding="utf-8"
    )


def test_decisions_on_doubtful_matches_are_applied_and_kept(
    cli: Cli, media: Path, repo: Path
) -> None:
    _video(cli, "серф бали", "Серф")
    _video(cli, "серф португалия", "Серф")
    sha256 = _put(media, "finished/Серф.mp4")
    _put(media, "finished/2024/Серф.mov")
    _match(cli, media)
    _decide(repo, {"finished/Серф.mp4": "serf-portugaliya", "finished/2024/Серф.mov": False})
    decided = _read_matches(repo)

    data = _match(cli, media)

    assert data["matched"] == [{"video_id": "serf-portugaliya", "path": "finished/Серф.mp4"}]
    assert data["doubtful"] == 0
    assert cli.read_manifest("serf-portugaliya")["finished_file"] == {
        "path": "finished/Серф.mp4",
        "sha256": sha256,
    }
    assert "finished_file" not in cli.read_manifest("serf-bali")
    assert _read_matches(repo) == decided

    again = _match(cli, media)

    assert (again["matched"], again["doubtful"]) == ([], 0)
    assert _read_matches(repo) == decided


def test_sources_on_the_drive_enter_the_shared_sources_list(
    cli: Cli, media: Path, repo: Path
) -> None:
    existing = {"id": "bali-gx010123", "path": "sources/Бали/GX010123.MP4"}
    (repo / "sources.json").write_text(
        json.dumps({"format_version": 1, "sources": [existing]}, ensure_ascii=False),
        encoding="utf-8",
    )
    _put(media, "sources/Бали/GX010123.MP4")
    _put(media, "sources/Бали/._GX010124.MP4")
    _put(media, "sources/Бали/GX010124.MP4")
    _put(media, "sources/Бали/GX010124.WAV")
    _put(media, "sources/Бали/notes.txt")
    _put(media, "sources/bali/gx010124.mov")

    data = _match(cli, media)

    assert data["sources_added"] == 3
    sources = json.loads((repo / "sources.json").read_text(encoding="utf-8"))
    assert sources == {
        "format_version": 1,
        "sources": [
            existing,
            {"id": "bali-gx010124", "path": "sources/bali/gx010124.mov"},
            {"id": "bali-gx010124-2", "path": "sources/Бали/GX010124.MP4"},
            {"id": "bali-gx010124-3", "path": "sources/Бали/GX010124.WAV"},
        ],
    }
    assert _match(cli, media)["sources_added"] == 0
    assert cli("check", "--media-root", str(media)).exit_code == 0


def test_matching_refuses_an_absent_drive_and_writes_nothing(
    cli: Cli, tmp_path: Path, repo: Path
) -> None:
    _video(cli, "первый серф", "Первый серф")
    absent = tmp_path / "unplugged"

    result = cli("import", "--match", "--media-root", str(absent))
    unconfigured = cli("import", "--match", "--json")

    assert (result.exit_code, result.err) == (1, f"error: media root {absent} is unavailable\n")
    assert unconfigured.json() == {"ok": False, "error": "no media root is configured"}
    assert not (repo / "import").exists()
    assert not (repo / "sources.json").exists()


def test_a_decision_for_an_unknown_video_is_reported_and_nothing_is_recorded(
    cli: Cli, media: Path, repo: Path
) -> None:
    _video(cli, "серф бали", "Серф")
    _video(cli, "серф португалия", "Серф")
    _put(media, "finished/Серф.mp4")
    _put(media, "finished/2024/Серф.mov")
    _match(cli, media)
    _decide(repo, {"finished/Серф.mp4": "serf-bali", "finished/2024/Серф.mov": "serf"})

    result = cli("import", "--match", "--media-root", str(media), "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "errors": [
            {"video": MATCHES, "field": "files.0.decision", "problem": "there is no video serf"}
        ],
    }
    assert "finished_file" not in cli.read_manifest("serf-bali")


def test_a_malformed_match_list_is_reported(cli: Cli, media: Path, repo: Path) -> None:
    (repo / "import").mkdir()
    (repo / MATCHES).write_text(
        json.dumps({"format_version": 1, "files": [{"path": "finished/a.mp4", "decision": 1}]}),
        encoding="utf-8",
    )

    result = cli("import", "--match", "--media-root", str(media), "--json")

    assert result.exit_code == 1
    data = result.json()
    assert isinstance(data, dict)
    assert {"video": MATCHES, "field": "files.0.candidates", "problem": "is required"} in data[
        "errors"
    ]  # type: ignore[operator]


def test_a_file_named_with_more_or_fewer_words_than_a_title_is_doubtful(
    cli: Cli, media: Path, repo: Path
) -> None:
    _video(cli, "первый серф", "Первый серф")
    _video(cli, "волна", "Волна на рассвете")
    _put(media, "finished/Первый серф (финал).mp4")
    _put(media, "finished/волна.mp4")
    _put(media, "finished/Закат.mp4")

    data = _match(cli, media)

    assert (data["matched"], data["doubtful"]) == ([], 2)
    assert [(e["path"], e["candidates"]) for e in _read_matches(repo)] == [
        ("finished/Первый серф (финал).mp4", ["pervyy-serf"]),
        ("finished/волна.mp4", ["volna"]),
    ]


def test_a_broken_sources_list_is_reported_before_anything_is_recorded(
    cli: Cli, media: Path, repo: Path
) -> None:
    _video(cli, "первый серф", "Первый серф")
    _put(media, "finished/Первый серф.mp4")
    (repo / "sources.json").write_text('{"format_version": 1}', encoding="utf-8")

    result = cli("import", "--match", "--media-root", str(media), "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "errors": [{"video": "sources.json", "field": "sources", "problem": "is required"}],
    }
    assert "finished_file" not in cli.read_manifest("pervyy-serf")


def test_videos_with_invalid_manifests_are_left_to_check(cli: Cli, media: Path) -> None:
    _video(cli, "первый серф", "Первый серф")
    _video(cli, "волна", "Волна")
    broken = cli.read_manifest("volna") | {"kind": "medium"}
    cli.write_manifest("volna", broken)
    _put(media, "finished/Первый серф.mp4")
    _put(media, "finished/Волна.mp4")

    data = _match(cli, media)

    assert data["matched"] == [{"video_id": "pervyy-serf", "path": "finished/Первый серф.mp4"}]
    assert cli.read_manifest("volna") == broken


def test_a_decision_for_a_file_gone_from_the_drive_is_reported(
    cli: Cli, media: Path, repo: Path
) -> None:
    _video(cli, "серф бали", "Серф")
    _video(cli, "серф португалия", "Серф")
    _put(media, "finished/Серф.mp4")
    _match(cli, media)
    _decide(repo, {"finished/Серф.mp4": "serf-bali"})
    (media / "finished/Серф.mp4").unlink()

    result = cli("import", "--match", "--media-root", str(media), "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "errors": [
            {
                "video": MATCHES,
                "field": "files.0.path",
                "problem": "file finished/Серф.mp4 does not exist",
            }
        ],
    }
    assert "finished_file" not in cli.read_manifest("serf-bali")


def test_files_named_with_letters_it_cannot_spell_are_still_matched(
    cli: Cli, media: Path, repo: Path
) -> None:
    _video(cli, "первый серф", "Первый серф")
    _put(media, "finished/Первый серф 東京.mp4")
    _put(media, "sources/東京/GX01.MP4")

    data = _match(cli, media)

    assert data["matched"] == [{"video_id": "pervyy-serf", "path": "finished/Первый серф 東京.mp4"}]
    sources = json.loads((repo / "sources.json").read_text(encoding="utf-8"))
    assert sources["sources"] == [{"id": "gx01", "path": "sources/東京/GX01.MP4"}]
