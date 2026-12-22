import json
from typing import TYPE_CHECKING, cast

from conftest import CHANNEL, import_channel, upload

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli
    from fake_youtube import FakeVideo, FakeYouTube


def _changes(cli: Cli) -> list[tuple[str, str]]:
    """Return the next plan's changes as (field, kind)."""
    plan = cli("plan", "--json").json()
    data = cast("dict[str, dict[str, list[dict[str, list[dict[str, str]]]]]]", plan)
    return [
        (change["field"], change["kind"])
        for video in data["plan"]["videos"]
        for change in video["changes"]
    ]


def _last_applied(cli: Cli) -> dict[str, object]:
    path = cli.video_dir("pervyy-serf") / "last_applied.json"
    data: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
    return data


def test_accepting_a_drifted_title_keeps_the_studio_edit_in_the_manifest(
    cli: Cli, connected: FakeYouTube
) -> None:
    video = upload(connected)
    import_channel(cli)
    video.snippet["title"] = "Серф в Португалии"

    result = cli("resolve", "pervyy-serf", "title", "--accept", "--json")

    assert result.exit_code == 0
    assert result.json() == {
        "ok": True,
        "video_id": "pervyy-serf",
        "accepted": ["title"],
        "restored": [],
    }
    assert cli.read_manifest("pervyy-serf")["titles"] == ["Серф в Португалии"]
    assert _last_applied(cli)["title"] == "Серф в Португалии"
    assert _changes(cli) == []
    assert connected.modifying_requests() == []


def test_restoring_a_drifted_title_makes_it_a_pending_change_that_apply_carries_out(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected)
    import_channel(cli)
    video.snippet["title"] = "Серф в Португалии"

    result = cli("resolve", "pervyy-serf", "--restore")

    assert result.exit_code == 0
    assert "plan and apply" in result.out
    assert connected.modifying_requests() == []
    assert cli.read_manifest("pervyy-serf")["titles"] == ["Первый серф"]
    assert _changes(cli) == [("title", "pending")]
    saved = tmp_path / "plan.json"
    assert cli("plan", "--out", str(saved)).exit_code == 0
    assert cli("apply", str(saved)).exit_code == 0
    assert video.snippet["title"] == "Первый серф"
    assert _changes(cli) == []


CHAPTERS = [
    {"start": "00:00", "title": "Сборы"},
    {"start": "01:30", "title": "Дорога"},
    {"start": "05:00", "title": "Волны"},
]


def _with_chapters(cli: Cli, video: FakeVideo, tmp_path: Path) -> None:
    """Import the video, then give it chapters and apply them, as a channel manager would."""
    import_channel(cli)
    manifest = cli.read_manifest("pervyy-serf")
    manifest["chapters"] = CHAPTERS
    cli.write_manifest("pervyy-serf", manifest)
    description = cli.video_dir("pervyy-serf") / "description.md"
    description.write_text("Едем на океан.\n\n{{chapters}}\n\nПодписывайтесь!", encoding="utf-8")
    saved = tmp_path / "plan.json"
    assert cli("plan", "--out", str(saved)).exit_code == 0
    assert cli("apply", str(saved)).exit_code == 0
    assert video.snippet["description"] == (
        "Едем на океан.\n\n00:00 Сборы\n01:30 Дорога\n05:00 Волны\n\nПодписывайтесь!"
    )


def test_accepting_a_drifted_description_writes_its_text_and_keeps_the_chapters_in_place(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected)
    _with_chapters(cli, video, tmp_path)
    video.snippet["description"] = (
        "Едем на океан в Португалию.\n\n00:00 Сборы\n01:30 Дорога\n05:00 Волны\n\nПодписывайтесь!"
    )

    result = cli("resolve", "pervyy-serf", "description", "--accept")

    assert result.exit_code == 0
    description = cli.video_dir("pervyy-serf") / "description.md"
    assert description.read_text(encoding="utf-8") == (
        "Едем на океан в Португалию.\n\n{{chapters}}\n\nПодписывайтесь!"
    )
    assert cli.read_manifest("pervyy-serf")["chapters"] == CHAPTERS
    assert _changes(cli) == []
    assert cli("check").exit_code == 0


def test_accepting_chapters_edited_in_studio_updates_the_manifests_chapters(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected)
    _with_chapters(cli, video, tmp_path)
    video.snippet["description"] = (
        "Едем на океан.\n\n0:00 Сборы\n1:30 Дорога\n4:40 Первые волны\n7:00 Обед\n\nПодписывайтесь!"
    )

    assert cli("resolve", "pervyy-serf", "--accept").exit_code == 0

    description = cli.video_dir("pervyy-serf") / "description.md"
    assert description.read_text(encoding="utf-8") == (
        "Едем на океан.\n\n{{chapters}}\n\nПодписывайтесь!"
    )
    assert cli.read_manifest("pervyy-serf")["chapters"] == [
        {"start": "0:00", "title": "Сборы"},
        {"start": "1:30", "title": "Дорога"},
        {"start": "4:40", "title": "Первые волны"},
        {"start": "7:00", "title": "Обед"},
    ]
    assert _changes(cli) == []
    assert cli("check").exit_code == 0


def test_accepting_a_description_whose_chapters_were_removed_drops_the_chapters(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected)
    _with_chapters(cli, video, tmp_path)
    # Two timestamps are not chapters to YouTube, so they stay text.
    video.snippet["description"] = "Едем на океан.\n\n00:00 Сборы\n01:30 Дорога"

    assert cli("resolve", "pervyy-serf", "--accept").exit_code == 0

    description = cli.video_dir("pervyy-serf") / "description.md"
    assert description.read_text(encoding="utf-8") == "Едем на океан.\n\n00:00 Сборы\n01:30 Дорога"
    assert cli.read_manifest("pervyy-serf")["chapters"] == []
    assert _changes(cli) == []
    assert cli("check").exit_code == 0


def test_accepting_takes_youtubes_side_of_a_conflict_and_status_fields_too(
    cli: Cli, connected: FakeYouTube
) -> None:
    video = upload(connected)
    import_channel(cli)
    manifest = cli.read_manifest("pervyy-serf")
    manifest["tags"] = ["серф"]
    cli.write_manifest("pervyy-serf", manifest)
    video.snippet["tags"] = ["океан"]
    video.status |= {"privacyStatus": "unlisted", "embeddable": False}
    assert _changes(cli) == [
        ("tags", "conflict"),
        ("access", "drift"),
        ("embeddable", "drift"),
    ]

    result = cli("resolve", "pervyy-serf", "--accept", "--json")

    assert result.json() == {
        "ok": True,
        "video_id": "pervyy-serf",
        "accepted": ["tags", "access", "embeddable"],
        "restored": [],
    }
    manifest = cli.read_manifest("pervyy-serf")
    assert (manifest["tags"], manifest["access"], manifest["embeddable"]) == (
        ["океан"],
        "unlisted",
        False,
    )
    assert _changes(cli) == []


def test_restoring_a_conflict_sends_the_manifests_side(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected)
    import_channel(cli)
    manifest = cli.read_manifest("pervyy-serf")
    manifest["tags"] = ["серф"]
    cli.write_manifest("pervyy-serf", manifest)
    video.snippet["tags"] = ["океан"]

    assert cli("resolve", "pervyy-serf", "tags", "--restore").exit_code == 0

    assert _changes(cli) == [("tags", "pending")]
    saved = tmp_path / "plan.json"
    assert cli("plan", "--out", str(saved)).exit_code == 0
    assert cli("apply", str(saved)).exit_code == 0
    assert video.snippet["tags"] == ["серф"]
    assert _changes(cli) == []


def test_resolve_refuses_fields_that_have_not_drifted_and_changes_nothing(
    cli: Cli, connected: FakeYouTube
) -> None:
    video = upload(connected)
    import_channel(cli)
    manifest = cli.read_manifest("pervyy-serf")
    manifest["tags"] = ["серф"]
    cli.write_manifest("pervyy-serf", manifest)
    video.snippet["title"] = "Серф в Португалии"
    before = _last_applied(cli)

    fields = ("title", "tags", "license", "colour")
    result = cli("resolve", "pervyy-serf", *fields, "--accept", "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "error": "pervyy-serf has no drift in: tags, license, colour",
    }
    assert _last_applied(cli) == before
    assert cli.read_manifest("pervyy-serf")["titles"] == ["Первый серф"]


def test_resolve_refuses_a_video_without_drift_or_without_an_upload(
    cli: Cli, connected: FakeYouTube
) -> None:
    upload(connected)
    import_channel(cli)
    assert cli("new", "Ещё", "не", "загружено").exit_code == 0

    in_step = cli("resolve", "pervyy-serf", "--accept")
    not_uploaded = cli("resolve", "eshche-ne-zagruzheno", "--accept")
    unknown = cli("resolve", "net-takogo", "--restore")

    assert (in_step.exit_code, in_step.err.strip()) == (1, "error: pervyy-serf has no drift")
    assert (not_uploaded.exit_code, not_uploaded.err.strip()) == (
        1,
        "error: eshche-ne-zagruzheno has no upload",
    )
    assert (unknown.exit_code, unknown.err.strip()) == (1, "error: no video net-takogo")


def test_resolve_refuses_an_upload_youtube_no_longer_has_or_one_without_last_applied_state(
    cli: Cli, connected: FakeYouTube
) -> None:
    video = upload(connected)
    connected.add_video(CHANNEL, "aaaaaaaaaa2", title="Второй серф")
    import_channel(cli)
    video.snippet["title"] = "Серф в Португалии"
    del connected.videos["aaaaaaaaaa1"]
    (cli.video_dir("vtoroy-serf") / "last_applied.json").unlink()

    gone = cli("resolve", "pervyy-serf", "--accept")
    unknown = cli("resolve", "vtoroy-serf", "--accept")

    assert (gone.exit_code, gone.err.strip()) == (
        1,
        "error: pervyy-serf: YouTube no longer has upload aaaaaaaaaa1",
    )
    assert (unknown.exit_code, unknown.err.strip()) == (
        1,
        "error: vtoroy-serf has no last applied state, so drift cannot be told; import it again",
    )


def test_accepting_one_field_of_a_pair_that_would_break_the_manifest_is_refused(
    cli: Cli, connected: FakeYouTube
) -> None:
    video = upload(connected)
    video.status |= {"privacyStatus": "private", "publishAt": "2099-03-01T09:00:00Z"}
    import_channel(cli)
    description = cli.video_dir("pervyy-serf") / "description.md"
    before = (cli.read_manifest("pervyy-serf"), description.read_text(encoding="utf-8"))
    # Unscheduled in Studio: private with no release date.
    del video.status["publishAt"]
    video.snippet["description"] = "Новое описание."

    result = cli("resolve", "pervyy-serf", "description", "access", "--accept", "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "error": (
            "pervyy-serf: accepting these fields alone would leave the manifest with problems "
            "(release_at: a release date makes the video public then; set access to public); "
            "accept access and release_at together"
        ),
    }
    assert (cli.read_manifest("pervyy-serf"), description.read_text(encoding="utf-8")) == before

    assert cli("resolve", "pervyy-serf", "access", "release_at", "--accept").exit_code == 0
    manifest = cli.read_manifest("pervyy-serf")
    assert (manifest["access"], manifest["release_at"]) == ("private", None)
    assert cli("check").exit_code == 0
