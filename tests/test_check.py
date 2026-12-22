from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from conftest import Cli


def test_a_new_video_passes_check(cli: Cli) -> None:
    cli("new", "первый", "серф")

    result = cli("check", "--json")

    assert result.exit_code == 0
    assert result.json() == {"ok": True, "errors": [], "skipped": []}


def test_check_reports_an_empty_title_with_video_field_and_problem(cli: Cli) -> None:
    cli("new", "первый", "серф")
    manifest = cli.read_manifest("pervyy-serf")
    manifest["titles"] = ["   "]
    cli.write_manifest("pervyy-serf", manifest)

    result = cli("check", "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "errors": [{"video": "pervyy-serf", "field": "titles.0", "problem": "must not be empty"}],
        "skipped": [],
    }


def _new_video_with(cli: Cli, **changes: object) -> None:
    cli("new", "первый", "серф")
    manifest = cli.read_manifest("pervyy-serf")
    manifest.update(changes)
    cli.write_manifest("pervyy-serf", manifest)


def _errors(cli: Cli) -> list[dict[str, str]]:
    result = cli("check", "--json")
    assert result.exit_code == 1
    data = result.json()
    assert isinstance(data, dict)
    errors: list[dict[str, str]] = data["errors"]  # type: ignore[assignment]
    return errors


def test_check_reports_a_missing_description_file(cli: Cli) -> None:
    cli("new", "первый", "серф")
    (cli.video_dir("pervyy-serf") / "description.md").unlink()

    assert _errors(cli) == [
        {"video": "pervyy-serf", "field": "description_file", "problem": "file does not exist"}
    ]


def test_check_reports_each_bad_tag_by_position(cli: Cli) -> None:
    _new_video_with(cli, tags=["серфинг", "", 7])

    assert _errors(cli) == [
        {"video": "pervyy-serf", "field": "tags.1", "problem": "must not be empty"},
        {"video": "pervyy-serf", "field": "tags.2", "problem": "input should be a valid string"},
    ]


def test_check_reports_unknown_fields(cli: Cli) -> None:
    _new_video_with(cli, titel="Опечатка")

    assert _errors(cli) == [{"video": "pervyy-serf", "field": "titel", "problem": "unknown field"}]


def test_check_reports_missing_fields(cli: Cli) -> None:
    cli("new", "первый", "серф")
    manifest = cli.read_manifest("pervyy-serf")
    del manifest["kind"]
    cli.write_manifest("pervyy-serf", manifest)

    assert _errors(cli) == [{"video": "pervyy-serf", "field": "kind", "problem": "is required"}]


def test_check_reports_an_unsupported_format_version(cli: Cli) -> None:
    _new_video_with(cli, format_version=99)

    assert _errors(cli) == [
        {"video": "pervyy-serf", "field": "format_version", "problem": "input should be 1"}
    ]


def test_check_reports_a_video_id_that_differs_from_its_folder(cli: Cli) -> None:
    _new_video_with(cli, video_id="vtoroy-serf")

    assert _errors(cli) == [
        {
            "video": "pervyy-serf",
            "field": "video_id",
            "problem": "must match the folder name 'pervyy-serf'",
        }
    ]


def test_check_reports_a_manifest_that_is_not_json(cli: Cli) -> None:
    cli("new", "первый", "серф")
    (cli.video_dir("pervyy-serf") / "manifest.json").write_text("{", encoding="utf-8")

    [error] = _errors(cli)
    assert error["field"] == "manifest.json"
    assert error["problem"].startswith("is not valid JSON")


def test_check_reports_problems_of_every_video(cli: Cli) -> None:
    for words, video in [(("первый", "серф"), "pervyy-serf"), (("второй", "серф"), "vtoroy-serf")]:
        cli("new", *words)
        manifest = cli.read_manifest(video)
        manifest["titles"] = [""]
        cli.write_manifest(video, manifest)

    assert _errors(cli) == [
        {"video": "pervyy-serf", "field": "titles.0", "problem": "must not be empty"},
        {"video": "vtoroy-serf", "field": "titles.0", "problem": "must not be empty"},
    ]


def test_check_prints_one_line_per_problem_for_people(cli: Cli) -> None:
    _new_video_with(cli, titles=[""])

    result = cli("check")

    assert result.exit_code == 1
    assert result.err == "pervyy-serf: titles.0: must not be empty\n"


def test_check_of_a_valid_repository_says_so_for_people(cli: Cli) -> None:
    cli("new", "первый", "серф")

    result = cli("check")

    assert result.exit_code == 0
    assert result.out == "all manifests are valid\n"


def test_check_of_an_empty_repository_passes(cli: Cli) -> None:
    result = cli("check", "--json")

    assert result.exit_code == 0
    assert result.json() == {"ok": True, "errors": [], "skipped": []}


UPLOAD = {"youtube_id": "aaaaaaaaaa1", "uploaded_on": "2025-01-01"}


def test_check_reports_an_uploaded_video_without_audio_language(cli: Cli) -> None:
    _new_video_with(cli, upload=UPLOAD, default_audio_language=None)

    assert _errors(cli) == [
        {
            "video": "pervyy-serf",
            "field": "default_audio_language",
            "problem": (
                "must be set for a video to upload or uploaded; "
                "YouTube sets en-US when an update leaves it out"
            ),
        }
    ]


def test_an_uploaded_video_with_audio_language_passes_check(cli: Cli) -> None:
    _new_video_with(cli, upload=UPLOAD, default_audio_language="ru")

    assert cli("check").exit_code == 0


def test_check_reports_a_new_video_without_a_timeline(cli: Cli) -> None:
    _new_video_with(cli, timeline=None)
    (cli.video_dir("pervyy-serf") / "timeline.otio").unlink()

    assert _errors(cli) == [
        {
            "video": "pervyy-serf",
            "field": "timeline",
            "problem": "a video that is not uploaded yet needs a timeline",
        }
    ]
