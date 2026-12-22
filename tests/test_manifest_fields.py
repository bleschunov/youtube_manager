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


COVER = {"path": "covers/pervyy-serf-a.jpg", "sha256": "a" * 64}


def _video_with(cli: Cli, *flags: str, **changes: object) -> None:
    cli("new", "первый", "серф", *flags)
    manifest = cli.read_manifest(VIDEO)
    manifest.update(changes)
    cli.write_manifest(VIDEO, manifest)


def _errors(cli: Cli) -> list[dict[str, str]]:
    data = cli("check", "--json").json()
    assert isinstance(data, dict)
    errors: list[dict[str, str]] = data["errors"]  # type: ignore[assignment]
    return errors


def _error(field: str, problem: str) -> dict[str, str]:
    return {"video": VIDEO, "field": field, "problem": problem}


def test_a_long_video_may_have_three_title_and_cover_variants(cli: Cli) -> None:
    _video_with(
        cli, titles=["Один", "Два", "Три"], covers=[COVER] * 3, active_title=2, active_cover=1
    )

    assert _errors(cli) == []


def test_a_long_video_may_not_have_four_variants(cli: Cli) -> None:
    _video_with(cli, titles=["1", "2", "3", "4"], covers=[COVER] * 4, active_cover=0)

    assert _errors(cli) == [
        _error("covers", "a long video has at most 3 variants"),
        _error("titles", "a long video has at most 3 variants"),
    ]


def test_a_short_has_one_title_and_one_cover(cli: Cli) -> None:
    _video_with(cli, "--short", titles=["Один", "Два"], covers=[COVER] * 2, active_cover=0)

    assert _errors(cli) == [
        _error("covers", "a Short has at most 1 variant"),
        _error("titles", "a Short has at most 1 variant"),
    ]


def test_a_video_needs_at_least_one_title(cli: Cli) -> None:
    _video_with(cli, titles=[])

    assert _errors(cli) == [_error("titles", "at least one title is required")]


def test_the_active_variant_must_be_one_of_the_variants(cli: Cli) -> None:
    _video_with(cli, titles=["Один", "Два"], active_title=2, covers=[COVER], active_cover=1)

    assert _errors(cli) == [
        _error("active_cover", "must be the index of a cover, from 0 to 0"),
        _error("active_title", "must be the index of a title, from 0 to 1"),
    ]


def test_covers_need_an_active_variant_and_no_covers_have_none(cli: Cli) -> None:
    _video_with(cli, covers=[COVER], active_cover=None)
    assert _errors(cli) == [_error("active_cover", "must be the index of a cover, from 0 to 0")]

    cli.write_manifest(VIDEO, {**cli.read_manifest(VIDEO), "covers": [], "active_cover": 0})
    assert _errors(cli) == [_error("active_cover", "must be null when there are no covers")]


def test_a_cover_names_its_file_and_checksum(cli: Cli) -> None:
    _video_with(cli, covers=[{"path": "a.jpg", "sha256": "nope"}], active_cover=0)

    [error] = _errors(cli)
    assert error["field"] == "covers.0.sha256"


def test_a_test_runs_only_on_a_long_video_with_several_variants(cli: Cli) -> None:
    _video_with(cli, titles=["Один", "Два"], test=True)
    assert _errors(cli) == []

    cli.write_manifest(VIDEO, {**cli.read_manifest(VIDEO), "titles": ["Один"]})
    assert _errors(cli) == [_error("test", "a test needs at least 2 title or cover variants")]


def test_a_short_cannot_run_a_test(cli: Cli) -> None:
    _video_with(cli, "--short", test=True)

    assert _errors(cli) == [_error("test", "a test needs at least 2 title or cover variants")]


def _chapters(*starts: str) -> list[dict[str, str]]:
    return [{"start": start, "title": f"Глава {n}"} for n, start in enumerate(starts, 1)]


def _describe(cli: Cli, text: str) -> None:
    (cli.video_dir(VIDEO) / "description.md").write_text(text, encoding="utf-8")


def test_chapters_fill_the_placeholder_in_the_description(cli: Cli) -> None:
    _video_with(cli, chapters=_chapters("00:00", "00:10", "1:02:03"))
    _describe(cli, "Про серф.\n\n{{chapters}}\n")

    assert _errors(cli) == []


def test_chapters_need_the_placeholder_and_the_placeholder_needs_chapters(cli: Cli) -> None:
    _video_with(cli, chapters=_chapters("00:00", "00:10", "00:20"))
    _describe(cli, "Про серф.")
    assert _errors(cli) == [
        _error("description_file", "must contain {{chapters}} once, where chapters go")
    ]

    _describe(cli, "{{chapters}}\n{{chapters}}")
    assert _errors(cli) == [
        _error("description_file", "must contain {{chapters}} once, where chapters go")
    ]

    cli.write_manifest(VIDEO, {**cli.read_manifest(VIDEO), "chapters": []})
    _describe(cli, "{{chapters}}")
    assert _errors(cli) == [
        _error("description_file", "contains {{chapters}} but the video has no chapters")
    ]


def test_chapters_follow_youtube_rules(cli: Cli) -> None:
    _video_with(cli, chapters=_chapters("00:05", "00:20"))
    _describe(cli, "{{chapters}}")
    assert _errors(cli) == [
        _error("chapters", "YouTube needs at least 3 chapters"),
        _error("chapters.0.start", "the first chapter must start at 00:00"),
    ]

    cli.write_manifest(
        VIDEO, {**cli.read_manifest(VIDEO), "chapters": _chapters("00:00", "00:09", "00:30")}
    )
    assert _errors(cli) == [_error("chapters.0", "a chapter must last at least 10 seconds")]

    cli.write_manifest(
        VIDEO, {**cli.read_manifest(VIDEO), "chapters": _chapters("00:00", "00:30", "00:20")}
    )
    assert _errors(cli) == [_error("chapters.1", "a chapter must last at least 10 seconds")]


def test_a_chapter_start_is_a_timestamp(cli: Cli) -> None:
    _video_with(cli, chapters=[*_chapters("00:00", "00:10"), {"start": "1:5", "title": "Три"}])
    _describe(cli, "{{chapters}}")

    [error] = _errors(cli)
    assert error["field"] == "chapters.2.start"


def test_titles_are_at_most_100_characters_without_angle_brackets(cli: Cli) -> None:
    _video_with(cli, titles=["я" * 100, "я" * 101, "a <b>"])

    assert _errors(cli) == [
        _error("titles.1", "YouTube allows at most 100 characters, this has 101"),
        _error("titles.2", "YouTube does not allow < or >"),
    ]


def test_the_description_with_chapters_is_at_most_5000_characters(cli: Cli) -> None:
    chapters = _chapters("00:00", "00:10", "00:20")  # 3 lines of 13 characters, 2 newlines
    _video_with(cli, chapters=chapters)
    _describe(cli, "я" * (5000 - 41) + "{{chapters}}")
    assert _errors(cli) == []

    _describe(cli, "я" * (5000 - 40) + "{{chapters}}")
    assert _errors(cli) == [
        _error("description_file", "YouTube allows at most 5000 characters, this has 5001")
    ]


def test_the_description_has_no_angle_brackets(cli: Cli) -> None:
    _video_with(cli)
    _describe(cli, "see <here>")

    assert _errors(cli) == [_error("description_file", "YouTube does not allow < or >")]


def test_tags_are_at_most_500_characters_counting_commas_and_quotes(cli: Cli) -> None:
    # 166 + 166 + 164 characters, 2 commas, quotes around the tag with a space: 500.
    tags = ["я" * 166, "я" * 166, "я" * 81 + " " + "я" * 82]
    _video_with(cli, tags=tags)
    assert _errors(cli) == []

    cli.write_manifest(VIDEO, {**cli.read_manifest(VIDEO), "tags": [*tags[:2], tags[2] + "я"]})
    assert _errors(cli) == [_error("tags", "YouTube allows at most 500 characters, this has 501")]


def test_tags_have_no_angle_brackets(cli: Cli) -> None:
    _video_with(cli, tags=["серф", "<волна>"])

    assert _errors(cli) == [_error("tags.1", "YouTube does not allow < or >")]


def test_captions_and_transcript_are_files_in_the_video_folder(cli: Cli) -> None:
    _video_with(
        cli,
        captions=[{"language": "ru", "file": "captions.ru.srt"}],
        transcript_file="transcript.md",
    )
    assert _errors(cli) == [
        _error("captions.0.file", "file does not exist"),
        _error("transcript_file", "file does not exist"),
    ]

    for name in ("captions.ru.srt", "transcript.md"):
        (cli.video_dir(VIDEO) / name).write_text("текст", encoding="utf-8")
    assert _errors(cli) == []


def test_captions_have_one_track_per_language(cli: Cli) -> None:
    track = {"language": "ru", "file": "description.md"}
    _video_with(cli, captions=[track, track])

    assert _errors(cli) == [_error("captions.1.language", "only one captions track per language")]


def test_languages_are_language_codes(cli: Cli) -> None:
    _video_with(cli, default_language="ru", default_audio_language="Russian")

    [error] = _errors(cli)
    assert error["field"] == "default_audio_language"


def test_a_release_date_schedules_a_public_video(cli: Cli) -> None:
    _video_with(cli, access="public", release_at="2027-01-05T18:00:00+03:00")
    assert _errors(cli) == []

    cli.write_manifest(VIDEO, {**cli.read_manifest(VIDEO), "access": "unlisted"})
    assert _errors(cli) == [
        _error("release_at", "a release date makes the video public then; set access to public")
    ]


def test_a_release_date_names_its_time_zone(cli: Cli) -> None:
    _video_with(cli, access="public", release_at="2027-01-05T18:00:00")

    [error] = _errors(cli)
    assert error["field"] == "release_at"


def test_access_is_private_unlisted_or_public(cli: Cli) -> None:
    _video_with(cli, access="secret")

    [error] = _errors(cli)
    assert error["field"] == "access"


UPLOAD = {"youtube_id": "dQw4w9WgXcQ", "uploaded_on": "2024-05-01"}
EARLIER = {"youtube_id": "aaaaaaaaaaa", "uploaded_on": "2024-04-01", "reason": "плохой звук"}


def test_a_video_keeps_its_current_and_previous_uploads(cli: Cli) -> None:
    _video_with(cli, upload=UPLOAD, previous_uploads=[EARLIER], default_audio_language="ru")

    assert _errors(cli) == []


def test_a_previous_upload_needs_a_reason_and_a_date(cli: Cli) -> None:
    _video_with(cli, upload=UPLOAD, previous_uploads=[{"youtube_id": "aaaaaaaaaaa"}])

    assert _errors(cli) == [
        _error("previous_uploads.0.reason", "is required"),
        _error("previous_uploads.0.uploaded_on", "is required"),
    ]


def test_an_upload_has_a_youtube_id_and_a_real_date(cli: Cli) -> None:
    _video_with(cli, upload={"youtube_id": "short", "uploaded_on": "2024-13-01"})

    assert [error["field"] for error in _errors(cli)] == ["upload.uploaded_on", "upload.youtube_id"]


def test_an_upload_appears_once_in_a_video_history(cli: Cli) -> None:
    _video_with(
        cli,
        upload=UPLOAD,
        previous_uploads=[{**UPLOAD, "reason": "повтор"}],
        default_audio_language="ru",
    )

    assert _errors(cli) == [
        _error("previous_uploads.0.youtube_id", "upload dQw4w9WgXcQ is listed twice")
    ]


def test_a_video_waiting_for_a_re_upload_has_only_previous_uploads(cli: Cli) -> None:
    _video_with(cli, previous_uploads=[EARLIER])

    assert _errors(cli) == []


def test_covers_are_verified_on_the_media_drive(cli: Cli, tmp_path: Path) -> None:
    media = tmp_path / "media"
    (media / "covers").mkdir(parents=True)
    (media / "covers" / "b.jpg").write_bytes(b"cover")
    good = {"path": "covers/b.jpg", "sha256": hashlib.sha256(b"cover").hexdigest()}
    _video_with(cli, titles=["Один", "Два"], covers=[COVER, good], active_cover=1)

    data = cli("check", "--media-root", str(media), "--json").json()

    assert isinstance(data, dict)
    assert data["errors"] == [_error("covers.0", "file covers/pervyy-serf-a.jpg does not exist")]


def test_covers_are_skipped_without_the_media_drive(cli: Cli, tmp_path: Path) -> None:
    _video_with(cli, covers=[COVER], active_cover=0)

    data = cli("check", "--media-root", str(tmp_path / "absent"), "--json").json()

    assert isinstance(data, dict)
    assert data["errors"] == []
    skipped = data["skipped"]
    assert isinstance(skipped, list)
    assert [problem["field"] for problem in skipped] == ["covers.0"]
