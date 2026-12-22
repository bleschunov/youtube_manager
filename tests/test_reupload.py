import hashlib
from typing import TYPE_CHECKING, cast

from conftest import CHANNEL, FILM, ready_to_upload

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli
    from fake_youtube import FakeYouTube

RECUT = FILM + b" recut"
REASON = "перемонтировал начало"


def _uploaded(cli: Cli, youtube: FakeYouTube, tmp_path: Path) -> str:
    """Upload pervyy-serf, then give it a recut finished file; return the first YouTube ID."""
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    saved = tmp_path / "first.json"
    assert cli("plan", "--out", str(saved)).exit_code == 0
    assert cli("apply", str(saved), "--yes", "--media-root", str(media)).exit_code == 0
    [youtube_id] = youtube.channels[CHANNEL].uploads
    (media / "finished" / "pervyy-serf.mp4").write_bytes(RECUT)
    manifest = cli.read_manifest("pervyy-serf")
    manifest["finished_file"] = {
        "path": "finished/pervyy-serf.mp4",
        "sha256": hashlib.sha256(RECUT).hexdigest(),
    }
    cli.write_manifest("pervyy-serf", manifest)
    return youtube_id


def test_a_reupload_makes_the_old_upload_history_and_the_new_one_current(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    old_id = _uploaded(cli, connected, tmp_path)
    old_upload = cast("dict[str, str]", cli.read_manifest("pervyy-serf")["upload"])
    saved = tmp_path / "reupload.json"
    planned = cli("plan", "--reupload", "pervyy-serf", "--reason", REASON, "--out", str(saved))
    assert planned.exit_code == 0
    assert "+ re-upload pervyy-serf: finished/pervyy-serf.mp4 «Мой первый серф»" in planned.out
    assert f"replaces {old_id}: {REASON}" in planned.out

    result = cli("apply", str(saved), "--yes", "--media-root", str(tmp_path / "media"))

    assert result.exit_code == 0, result.err
    [new_id] = [i for i in connected.channels[CHANNEL].uploads if i != old_id]
    assert old_id in connected.channels[CHANNEL].uploads
    assert connected.videos[new_id].content == RECUT
    assert connected.videos[old_id].content == FILM
    manifest = cli.read_manifest("pervyy-serf")
    assert cast("dict[str, str]", manifest["upload"])["youtube_id"] == new_id
    assert manifest["previous_uploads"] == [old_upload | {"reason": REASON}]
    plan = cast("dict[str, dict[str, list[object]]]", cli("plan", "--json").json())["plan"]
    assert (plan["videos"], plan["uploads"]) == ([], [])


def test_a_changed_finished_file_is_never_uploaded_again_without_reupload(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _uploaded(cli, connected, tmp_path)

    plan = cast("dict[str, dict[str, list[object]]]", cli("plan", "--json").json())["plan"]

    assert plan["uploads"] == []
    assert "re-upload" not in cli("plan").out


def test_a_reupload_needs_an_explicit_yes_like_a_new_upload(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    old_id = _uploaded(cli, connected, tmp_path)
    saved = tmp_path / "reupload.json"
    planned = cli("plan", "--reupload", "pervyy-serf", "--reason", REASON, "--out", str(saved))
    assert planned.exit_code == 0
    before = len(connected.modifying_requests())

    result = cli("apply", str(saved), "--media-root", str(tmp_path / "media"))

    assert result.exit_code == 1
    assert "--yes" in result.err
    assert len(connected.modifying_requests()) == before
    manifest = cli.read_manifest("pervyy-serf")
    assert cast("dict[str, str]", manifest["upload"])["youtube_id"] == old_id
    assert manifest["previous_uploads"] == []


def test_a_reupload_is_refused_without_a_reason_or_an_upload_to_replace(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    ready_to_upload(cli, tmp_path / "media")

    no_reason = cli("plan", "--reupload", "pervyy-serf")
    no_upload = cli("plan", "--reupload", "pervyy-serf", "--reason", REASON)
    unknown = cli("plan", "--reupload", "vtoroy-serf", "--reason", REASON)
    stray = cli("plan", "--reason", REASON)

    assert no_reason.exit_code == no_upload.exit_code == unknown.exit_code == 1
    assert stray.exit_code == 1
    assert "--reupload needs --reason" in no_reason.err
    assert "pervyy-serf: there is no upload to replace" in no_upload.err
    assert "no such video to re-upload: vtoroy-serf" in unknown.err
    assert "--reason is only for --reupload" in stray.err
    assert connected.modifying_requests() == []


def test_a_reupload_with_a_blank_reason_is_refused_as_missing_one(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _uploaded(cli, connected, tmp_path)

    result = cli("plan", "--reupload", "pervyy-serf", "--reason", "   ")

    assert result.exit_code == 1
    assert "--reupload needs --reason" in result.err


def test_a_second_reupload_keeps_every_earlier_upload_in_order(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    first_id = _uploaded(cli, connected, tmp_path)
    media = str(tmp_path / "media")
    for number, reason in enumerate(["звук", "цвет"]):
        saved = tmp_path / f"reupload{number}.json"
        planned = cli("plan", "--reupload", "pervyy-serf", "--reason", reason, "--out", str(saved))
        assert planned.exit_code == 0
        assert cli("apply", str(saved), "--yes", "--media-root", media).exit_code == 0

    manifest = cli.read_manifest("pervyy-serf")
    history = cast("list[dict[str, str]]", manifest["previous_uploads"])
    assert [(u["youtube_id"], u["reason"]) for u in history] == [
        (first_id, "звук"),
        ("uploaded002", "цвет"),
    ]
    assert cast("dict[str, str]", manifest["upload"])["youtube_id"] == "uploaded003"
    assert len(connected.channels[CHANNEL].uploads) == 3


def test_a_rejected_upload_being_reuploaded_is_planned_only_as_the_reupload(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    old_id = _uploaded(cli, connected, tmp_path)
    connected.videos[old_id].status |= {"uploadStatus": "rejected", "rejectionReason": "duplicate"}
    manifest = cli.read_manifest("pervyy-serf")
    manifest["titles"] = ["Новое название"]
    cli.write_manifest("pervyy-serf", manifest)

    result = cli("plan", "--reupload", "pervyy-serf", "--reason", "отклонено", "--json")

    plan = cast("dict[str, dict[str, list[dict[str, object]]]]", result.json())["plan"]
    assert (plan["rejected"], plan["videos"]) == ([], [])
    [upload] = plan["uploads"]
    assert upload["replaces"] == {
        "youtube_id": old_id,
        "uploaded_on": cast("dict[str, str]", manifest["upload"])["uploaded_on"],
        "reason": "отклонено",
    }


def test_a_reupload_needs_a_finished_file(cli: Cli, connected: FakeYouTube, tmp_path: Path) -> None:
    _uploaded(cli, connected, tmp_path)
    manifest = cli.read_manifest("pervyy-serf")
    manifest["finished_file"] = None
    cli.write_manifest("pervyy-serf", manifest)

    result = cli("plan", "--reupload", "pervyy-serf", "--reason", REASON)

    assert result.exit_code == 1
    assert "pervyy-serf: there is no finished file to re-upload" in result.err
