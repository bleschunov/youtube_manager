import hashlib
import json
from typing import TYPE_CHECKING, cast

from conftest import CHANNEL, FILM, edit, ready_to_upload, save_plan
from fake_youtube import UPLOAD_API

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli
    from fake_youtube import FakeYouTube


def test_a_manifest_without_an_upload_is_planned_as_a_new_upload(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    ready_to_upload(cli, tmp_path / "media")

    result = cli("plan", "--json")

    assert result.exit_code == 0
    plan = cast("dict[str, dict[str, list[dict[str, object]]]]", result.json())["plan"]
    assert [(u["video_id"], u["finished_file"]) for u in plan["uploads"]] == [
        (
            "pervyy-serf",
            {"path": "finished/pervyy-serf.mp4", "sha256": hashlib.sha256(FILM).hexdigest()},
        )
    ]
    text = cli("plan").out
    assert "+ new upload pervyy-serf: finished/pervyy-serf.mp4 «Мой первый серф»" in text
    assert connected.modifying_requests() == []


def _plan_data(cli: Cli) -> dict[str, list[dict[str, object]]]:
    return cast("dict[str, dict[str, list[dict[str, object]]]]", cli("plan", "--json").json())[
        "plan"
    ]


def test_apply_uploads_nothing_without_an_explicit_yes(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)

    result = cli("apply", save_plan(cli, tmp_path), "--media-root", str(media))

    assert result.exit_code == 1
    assert "pervyy-serf" in result.err
    assert "--yes" in result.err
    assert connected.modifying_requests() == []
    assert cli.read_manifest("pervyy-serf")["upload"] is None


def test_after_yes_the_finished_file_is_uploaded_with_the_manifests_metadata(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media), "--json")

    assert result.json() == {
        "ok": True,
        "applied": ["pervyy-serf"],
        "failed": [],
        "not_attempted": [],
        "needs_local": [],
    }
    [youtube_id] = connected.channels[CHANNEL].uploads
    video = connected.videos[youtube_id]
    assert video.content == FILM
    assert video.snippet["title"] == "Мой первый серф"
    assert video.snippet["description"] == "Едем на океан."
    assert video.snippet["tags"] == ["серф"]
    assert video.snippet["defaultAudioLanguage"] == "ru"
    assert video.status["privacyStatus"] == "private"
    upload = cast("dict[str, str]", cli.read_manifest("pervyy-serf")["upload"])
    assert upload["youtube_id"] == youtube_id
    plan = _plan_data(cli)
    assert (plan["videos"], plan["uploads"]) == ([], [])


def _session_puts(youtube: FakeYouTube) -> list[str]:
    """Return the Content-Range of every request sent to an upload session."""
    return [
        request.headers["Content-Range"]
        for request in youtube.requests
        if request.method == "PUT" and "upload_id" in request.url.params
    ]


def _inserts(youtube: FakeYouTube) -> int:
    return sum(
        request.method == "POST" and request.url.path.endswith("/videos")
        for request in youtube.requests
    )


def test_an_upload_resumes_where_the_network_failed(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    connected.drop_upload_after = 100
    size = len(FILM)

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 0
    assert _session_puts(connected) == [
        f"bytes 0-{size - 1}/{size}",
        f"bytes */{size}",
        f"bytes 100-{size - 1}/{size}",
    ]
    assert cli.waits == [1]
    [youtube_id] = connected.channels[CHANNEL].uploads
    assert connected.videos[youtube_id].content == FILM


def test_a_lost_answer_does_not_upload_the_video_twice(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    connected.lose_responses = 1

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 0
    [youtube_id] = connected.channels[CHANNEL].uploads
    upload = cast("dict[str, str]", cli.read_manifest("pervyy-serf")["upload"])
    assert upload["youtube_id"] == youtube_id
    assert _inserts(connected) == 1


def test_an_upload_cut_off_in_one_apply_is_finished_by_the_next_without_starting_over(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    connected.drop_upload_after = 100
    connected.lose_responses = 100  # the network stays down

    first = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media), "--json")

    assert first.exit_code == 1
    failed = cast("dict[str, list[dict[str, str]]]", first.json())["failed"]
    assert failed[0]["video_id"] == "pervyy-serf"
    assert "apply again to resume" in failed[0]["error"]
    assert cli.read_manifest("pervyy-serf")["upload"] is None
    assert connected.channels[CHANNEL].uploads == []

    connected.lose_responses = 0
    second = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert second.exit_code == 0
    assert _inserts(connected) == 1
    size = len(FILM)
    assert _session_puts(connected)[-2:] == [f"bytes */{size}", f"bytes 100-{size - 1}/{size}"]
    [youtube_id] = connected.channels[CHANNEL].uploads
    assert connected.videos[youtube_id].content == FILM


def test_an_upload_finished_while_its_answer_was_lost_is_recorded_by_the_next_apply(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    connected.lose_responses = 100

    assert (
        cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media)).exit_code == 1
    )
    [youtube_id] = connected.channels[CHANNEL].uploads
    assert cli.read_manifest("pervyy-serf")["upload"] is None

    connected.lose_responses = 0
    second = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert second.exit_code == 0
    upload = cast("dict[str, str]", cli.read_manifest("pervyy-serf")["upload"])
    assert upload["youtube_id"] == youtube_id
    assert connected.channels[CHANNEL].uploads == [youtube_id]
    assert _inserts(connected) == 1


def test_a_failure_after_the_upload_leaves_only_that_step_in_the_next_plan(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    cli.video_dir("pervyy-serf").joinpath("captions.ru.srt").write_text("1\n00:00:01,000 --> ...")
    manifest = cli.read_manifest("pervyy-serf")
    manifest["captions"] = [{"language": "ru", "file": "captions.ru.srt"}]
    cli.write_manifest("pervyy-serf", manifest)
    connected.refuse_captions["uploaded001"] = "invalidMetadata"

    first = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert first.exit_code == 1
    upload = cast("dict[str, str]", cli.read_manifest("pervyy-serf")["upload"])
    assert upload["youtube_id"] == "uploaded001"
    plan = _plan_data(cli)
    assert plan["uploads"] == []
    assert [
        (video["video_id"], change["field"], change["kind"])
        for video in plan["videos"]
        for change in cast("list[dict[str, str]]", video["changes"])
    ] == [("pervyy-serf", "captions", "pending")]

    del connected.refuse_captions["uploaded001"]
    second = cli("apply", save_plan(cli, tmp_path), "--media-root", str(media))

    assert second.exit_code == 0
    assert _inserts(connected) == 1
    assert [c.language for c in connected.captions.values()] == ["ru"]


def test_a_new_uploads_cover_and_captions_are_applied_after_the_upload(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    cover = media / "covers" / "one.jpg"
    cover.parent.mkdir(parents=True)
    cover.write_bytes(b"\xff\xd8\xff cover")
    cli.video_dir("pervyy-serf").joinpath("captions.ru.srt").write_text("1\n00:00:01,000 --> ...")
    manifest = cli.read_manifest("pervyy-serf")
    manifest["covers"] = [
        {"path": "covers/one.jpg", "sha256": hashlib.sha256(b"\xff\xd8\xff cover").hexdigest()}
    ]
    manifest["active_cover"] = 0
    manifest["captions"] = [{"language": "ru", "file": "captions.ru.srt"}]
    cli.write_manifest("pervyy-serf", manifest)

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 0
    [youtube_id] = connected.channels[CHANNEL].uploads
    assert connected.videos[youtube_id].thumbnail == b"\xff\xd8\xff cover"
    assert [c.youtube_id for c in connected.captions.values()] == [youtube_id]
    plan = _plan_data(cli)
    assert (plan["videos"], plan["uploads"]) == ([], [])


def test_a_new_upload_is_refused_when_the_manifest_changed_since_the_plan(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    saved = save_plan(cli, tmp_path)
    manifest = cli.read_manifest("pervyy-serf")
    manifest["titles"] = ["Другое название"]
    cli.write_manifest("pervyy-serf", manifest)

    result = cli("apply", saved, "--yes", "--media-root", str(media))

    assert result.exit_code == 1
    assert "make a new plan" in result.err
    assert connected.modifying_requests() == []


def test_rejected_and_failed_uploads_are_reported_by_the_plan(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    assert (
        cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media)).exit_code == 0
    )
    video = connected.videos["uploaded001"]
    video.status |= {"uploadStatus": "rejected", "rejectionReason": "duplicate"}

    result = cli("plan", "--json")

    plan = cast("dict[str, dict[str, list[dict[str, object]]]]", result.json())["plan"]
    assert plan["rejected"] == [
        {"video_id": "pervyy-serf", "youtube_id": "uploaded001", "problem": "rejected: duplicate"}
    ]
    assert plan["videos"] == []
    assert "pervyy-serf (uploaded001): YouTube rejected: duplicate" in cli("plan").out

    video.status |= {"uploadStatus": "failed", "failureReason": "codec"}
    del video.status["rejectionReason"]
    assert _plan_data(cli)["rejected"] == [
        {"video_id": "pervyy-serf", "youtube_id": "uploaded001", "problem": "failed: codec"}
    ]


def test_an_upload_briefly_refused_is_retried_after_waiting(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    connected.refuse_chunks = 2

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 0
    assert cli.waits == [1, 2]
    [youtube_id] = connected.channels[CHANNEL].uploads
    assert connected.videos[youtube_id].content == FILM


def test_an_upload_that_makes_no_progress_gives_up_after_waiting_longer_each_time(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    connected.refuse_chunks = 1000

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 1
    assert "apply again to resume" in result.err
    assert cli.waits == [1, 2, 4, 8, 16, 32, 64]
    assert cli.read_manifest("pervyy-serf")["upload"] is None


def test_an_upload_youtube_keeps_answering_without_progress_gives_up_like_one_refused(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    connected.stall_chunks = 1000

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 1
    assert "apply again to resume" in result.err
    assert cli.waits == [1, 2, 4, 8, 16, 32, 64]
    assert cli.read_manifest("pervyy-serf")["upload"] is None


def test_an_upload_that_outlasts_its_access_token_goes_on_with_a_fresh_one(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    connected.expire_tokens_at = ("PUT", f"{UPLOAD_API}/videos")
    image = b"\xff\xd8\xff cover"
    cover = media / "covers" / "one.jpg"
    cover.parent.mkdir(parents=True)
    cover.write_bytes(image)
    covers = [{"path": "covers/one.jpg", "sha256": hashlib.sha256(image).hexdigest()}]
    edit(cli, "pervyy-serf", covers=covers, active_cover=0)

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 0, result.err
    [youtube_id] = connected.channels[CHANNEL].uploads
    assert connected.videos[youtube_id].content == FILM
    assert connected.videos[youtube_id].thumbnail == image
    assert cli.waits == []


def test_an_upload_fails_without_the_drive_or_with_an_altered_file(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    saved = save_plan(cli, tmp_path)

    absent = cli("apply", saved, "--yes")
    (media / "finished" / "pervyy-serf.mp4").write_bytes(b"altered")
    altered = cli("apply", saved, "--yes", "--media-root", str(media))

    assert absent.exit_code == altered.exit_code == 1
    assert "the finished file cannot be uploaded: no media root is configured" in absent.err
    assert "finished file finished/pervyy-serf.mp4: checksum mismatch" in altered.err
    assert connected.modifying_requests() == []


def _cut_off(cli: Cli, youtube: FakeYouTube, tmp_path: Path) -> None:
    """Run an apply whose upload stops after 100 bytes while the network stays down."""
    youtube.drop_upload_after = 100
    youtube.lose_responses = 100
    media = tmp_path / "media"
    assert (
        cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media)).exit_code == 1
    )
    youtube.lose_responses = 0


def test_an_upload_starts_over_when_youtube_forgot_its_session(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    _cut_off(cli, connected, tmp_path)
    connected.upload_sessions.clear()

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 0
    assert _inserts(connected) == 2
    [youtube_id] = connected.channels[CHANNEL].uploads
    assert connected.videos[youtube_id].content == FILM


def test_an_upload_starts_over_when_the_finished_file_changed_since_it_was_cut_off(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    _cut_off(cli, connected, tmp_path)
    recut = FILM + b" recut"
    (media / "finished" / "pervyy-serf.mp4").write_bytes(recut)
    manifest = cli.read_manifest("pervyy-serf")
    manifest["finished_file"] = {
        "path": "finished/pervyy-serf.mp4",
        "sha256": hashlib.sha256(recut).hexdigest(),
    }
    cli.write_manifest("pervyy-serf", manifest)

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 0
    [youtube_id] = connected.channels[CHANNEL].uploads
    assert connected.videos[youtube_id].content == recut


def test_a_manifest_edit_made_while_an_upload_was_cut_off_is_applied_after_it_finishes(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    _cut_off(cli, connected, tmp_path)
    edit(cli, "pervyy-serf", titles=["Мой первый серф (новое)"])

    resumed = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert resumed.exit_code == 0
    [youtube_id] = connected.channels[CHANNEL].uploads
    assert connected.videos[youtube_id].snippet["title"] == "Мой первый серф"
    plan = _plan_data(cli)
    assert [
        (change["field"], change["kind"])
        for video in plan["videos"]
        for change in cast("list[dict[str, str]]", video["changes"])
    ] == [("title", "pending")]

    assert cli("apply", save_plan(cli, tmp_path), "--media-root", str(media)).exit_code == 0
    assert connected.videos[youtube_id].snippet["title"] == "Мой первый серф (новое)"


def test_an_upload_finished_from_a_file_recut_since_is_not_recorded_as_the_new_file(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    connected.lose_responses = 100
    assert (
        cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media)).exit_code == 1
    )
    connected.lose_responses = 0
    [youtube_id] = connected.channels[CHANNEL].uploads
    recut = FILM + b" recut"
    (media / "finished" / "pervyy-serf.mp4").write_bytes(recut)
    edit(
        cli,
        "pervyy-serf",
        finished_file={
            "path": "finished/pervyy-serf.mp4",
            "sha256": hashlib.sha256(recut).hexdigest(),
        },
    )

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 1
    assert (
        f"pervyy-serf: the earlier finished file was uploaded as {youtube_id} "
        "before the file changed" in result.err
    )
    assert cli.read_manifest("pervyy-serf")["upload"] is None
    assert connected.channels[CHANNEL].uploads == [youtube_id]
    assert _inserts(connected) == 1


def test_an_upload_youtube_will_not_start_fails_and_stays_planned(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    plan = save_plan(cli, tmp_path)
    # Enough to connect, not for videos.insert.
    connected.quota_remaining = 1

    result = cli("apply", plan, "--yes", "--media-root", str(media))

    assert result.exit_code == 1
    assert "failed pervyy-serf: YouTube answered 403 quotaExceeded" in result.err
    assert cli.read_manifest("pervyy-serf")["upload"] is None


def test_an_upload_youtube_refuses_for_good_is_not_retried(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    connected.refuse_chunks_for = "forbidden"

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 1
    assert "failed pervyy-serf: YouTube answered 403 forbidden" in result.err
    assert cli.waits == []
    assert cli.read_manifest("pervyy-serf")["upload"] is None


def test_a_new_video_without_audio_language_is_not_planned_for_upload_until_it_is_set(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    edit(cli, "pervyy-serf", default_audio_language=None)

    checked = cli("check")
    refused = cli("plan")

    assert checked.exit_code == refused.exit_code == 1
    assert (
        "pervyy-serf: default_audio_language: must be set for a video to upload or uploaded"
        in checked.out + checked.err
    )
    assert "fix what `youtube-manager check` reports first" in refused.err
    assert connected.modifying_requests() == []

    edit(cli, "pervyy-serf", default_audio_language="ru")
    assert [u["video_id"] for u in _plan_data(cli)["uploads"]] == ["pervyy-serf"]


def test_a_new_video_without_a_default_language_is_uploaded_without_one(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    edit(cli, "pervyy-serf", default_language=None)

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 0
    [insert] = [r for r in connected.requests if r.method == "POST" and "uploadType" in str(r.url)]
    snippet = json.loads(insert.content)["snippet"]
    assert "defaultLanguage" not in snippet
    assert snippet["defaultAudioLanguage"] == "ru"


def test_an_upload_session_file_that_is_not_apply_s_is_refused(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    media = tmp_path / "media"
    ready_to_upload(cli, media)
    (cli.video_dir("pervyy-serf") / "upload_session.json").write_text("{}", encoding="utf-8")

    result = cli("apply", save_plan(cli, tmp_path), "--yes", "--media-root", str(media))

    assert result.exit_code == 1
    assert (
        "failed pervyy-serf: pervyy-serf: upload_session.json is invalid; "
        "it is written by apply only" in result.err
    )
    assert connected.modifying_requests() == []
