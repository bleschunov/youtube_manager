import json
from typing import TYPE_CHECKING, TypedDict, cast

from conftest import CHANNEL, edit, import_channel, save_plan, upload
from fake_youtube import API

if TYPE_CHECKING:
    from pathlib import Path

    import pytest
    from conftest import Cli
    from fake_youtube import FakeYouTube

THREE = [("aaaaaaaaaa1", "Один"), ("aaaaaaaaaa2", "Два"), ("aaaaaaaaaa3", "Три")]


def _empty_plan(cli: Cli) -> bool:
    plan = cli("plan", "--json").json()
    assert isinstance(plan, dict)
    return plan["summary"] == {"pending": 0, "drift": 0, "conflict": 0}


class _Failure(TypedDict):
    video_id: str
    error: str


class _Applied(TypedDict):
    applied: list[str]
    failed: list[_Failure]
    not_attempted: list[str]


class _Change(TypedDict):
    field: str
    kind: str


class _Video(TypedDict):
    video_id: str
    changes: list[_Change]


def _changes(cli: Cli) -> list[tuple[str, str, str]]:
    """Return the next plan's changes as (video, field, kind)."""
    data = cast("dict[str, dict[str, list[_Video]]]", cli("plan", "--json").json())
    return [
        (video["video_id"], change["field"], change["kind"])
        for video in data["plan"]["videos"]
        for change in video["changes"]
    ]


def test_after_apply_the_next_plan_is_empty(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    video.snippet |= {"description": "Едем на океан.", "tags": ["серф"]}
    video.snippet |= {"defaultLanguage": "ru", "defaultAudioLanguage": "ru"}
    import_channel(cli)
    edit(cli, "pervyy-serf", titles=["Мой первый серф"], tags=["серф", "океан"])
    plan = save_plan(cli, tmp_path)

    result = cli("apply", plan, "--json")

    assert result.exit_code == 0
    assert result.json() == {
        "ok": True,
        "applied": ["pervyy-serf"],
        "failed": [],
        "not_attempted": [],
        "needs_local": [],
    }
    assert video.snippet["title"] == "Мой первый серф"
    assert video.snippet["tags"] == ["серф", "океан"]
    assert video.snippet["description"] == "Едем на океан."
    assert video.snippet["categoryId"] == "22"
    last = json.loads((cli.video_dir("pervyy-serf") / "last_applied.json").read_text("utf-8"))
    assert last["title"] == "Мой первый серф"
    assert _empty_plan(cli)


def test_a_video_without_audio_language_is_reported_before_a_plan_as_youtube_would_set_english(
    cli: Cli, connected: FakeYouTube
) -> None:
    video = connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    del video.snippet["defaultAudioLanguage"]
    import_channel(cli)

    check = cli("check", "--json").json()
    plan = cli("plan", "--json")

    assert check == {
        "ok": False,
        "errors": [
            {
                "video": "pervyy-serf",
                "field": "default_audio_language",
                "problem": (
                    "must be set for a video to upload or uploaded; YouTube sets en-US when an "
                    "update leaves it out"
                ),
            }
        ],
        "skipped": [],
    }
    assert plan.exit_code == 1
    assert connected.modifying_requests() == []


def test_an_update_after_the_access_token_expired_is_sent_with_a_fresh_one(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected)
    import_channel(cli)
    edit(cli, "pervyy-serf", titles=["Мой первый серф"])
    connected.expire_tokens_at = ("PUT", f"{API}/videos")

    result = cli("apply", save_plan(cli, tmp_path))

    assert result.exit_code == 0, result.err
    assert connected.videos["aaaaaaaaaa1"].snippet["title"] == "Мой первый серф"
    assert _empty_plan(cli)


def test_apply_refuses_a_plan_when_the_manifest_changed_since(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected, "aaaaaaaaaa1", "Первый серф")
    import_channel(cli)
    edit(cli, "pervyy-serf", titles=["Мой первый серф"])
    plan = save_plan(cli, tmp_path)
    edit(cli, "pervyy-serf", titles=["Мой второй серф"])

    result = cli("apply", plan, "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "error": (
            "the manifest or YouTube changed since the plan was made (pervyy-serf); make a new plan"
        ),
    }
    assert connected.modifying_requests() == []


def test_apply_refuses_a_plan_when_youtube_changed_since(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected, "aaaaaaaaaa1", "Первый серф")
    import_channel(cli)
    edit(cli, "pervyy-serf", titles=["Мой первый серф"])
    plan = save_plan(cli, tmp_path)
    video.snippet["tags"] = ["серф"]

    result = cli("apply", plan)

    assert result.exit_code == 1
    assert "changed since the plan was made (pervyy-serf)" in result.err
    assert connected.modifying_requests() == []


def test_apply_can_be_limited_to_chosen_videos(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    first = upload(connected, "aaaaaaaaaa1", "Первый серф")
    second = upload(connected, "aaaaaaaaaa2", "Волна")
    import_channel(cli)
    edit(cli, "pervyy-serf", titles=["Мой первый серф"])
    edit(cli, "volna", titles=["Большая волна"])
    plan = save_plan(cli, tmp_path)

    result = cli("apply", plan, "--video", "volna", "--json")

    assert result.exit_code == 0
    assert result.json() == {
        "ok": True,
        "applied": ["volna"],
        "failed": [],
        "not_attempted": [],
        "needs_local": [],
    }
    assert (first.snippet["title"], second.snippet["title"]) == ("Первый серф", "Большая волна")
    assert cli("apply", plan, "--video", "nesuschestvuet").err == (
        "error: not in the plan: nesuschestvuet\n"
    )


def test_one_failed_video_does_not_hide_the_others(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    for youtube_id, title in THREE:
        upload(connected, youtube_id, title)
    import_channel(cli)
    for video_id in ("odin", "dva", "tri"):
        edit(cli, video_id, tags=["серф"])
    plan = save_plan(cli, tmp_path)
    connected.refuse_update["aaaaaaaaaa2"] = "invalidVideoMetadata"

    result = cli("apply", plan, "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "applied": ["odin", "tri"],
        "failed": [
            {
                "video_id": "dva",
                "error": (
                    "YouTube answered 400 invalidVideoMetadata: The request metadata is invalid."
                ),
            }
        ],
        "not_attempted": [],
        "needs_local": [],
    }
    assert cli("plan").out.splitlines()[0] == "dva (aaaaaaaaaa2)"


def test_a_dropped_connection_fails_one_video_and_the_others_are_applied(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    for youtube_id, title in THREE:
        upload(connected, youtube_id, title)
    import_channel(cli)
    for video_id in ("odin", "dva", "tri"):
        edit(cli, video_id, tags=["серф"])
    plan = save_plan(cli, tmp_path)
    connected.drop_update.add("aaaaaaaaaa2")

    result = cli("apply", plan, "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "applied": ["odin", "tri"],
        "failed": [{"video_id": "dva", "error": "connection reset by peer"}],
        "not_attempted": [],
        "needs_local": [],
    }


def test_a_spent_quota_stops_apply_and_names_the_videos_not_attempted(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    for youtube_id, title in THREE:
        upload(connected, youtube_id, title)
    import_channel(cli)
    for video_id in ("odin", "dva", "tri"):
        edit(cli, video_id, tags=["серф"])
    plan = save_plan(cli, tmp_path)
    # Enough for the channel check, one videos.list and one read and update per video.
    connected.quota_remaining = 2 + 51 + 50

    result = cli("apply", plan, "--json")

    assert result.exit_code == 1
    data = cast("_Applied", result.json())
    assert data["applied"] == ["dva"]
    assert [failure["video_id"] for failure in data["failed"]] == ["odin"]
    assert "quotaExceeded" in data["failed"][0]["error"]
    assert data["not_attempted"] == ["tri"]


def test_the_wrong_channel_stops_apply(
    cli: Cli, connected: FakeYouTube, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload(connected, "aaaaaaaaaa1", "Первый серф")
    import_channel(cli)
    edit(cli, "pervyy-serf", titles=["Мой первый серф"])
    plan = save_plan(cli, tmp_path)
    connected.add_channel("UCotherchannel000000001", "Чужой")
    other_token = connected.grant_refresh_token("UCotherchannel000000001")
    monkeypatch.setenv("YOUTUBE_MANAGER_REFRESH_TOKEN", other_token)

    result = cli("apply", plan)

    assert result.exit_code == 1
    assert "but the repository is for channel UCfakechannel0000000001" in result.err
    assert connected.modifying_requests() == []


def test_apply_refuses_a_plan_made_for_another_channel(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected, "aaaaaaaaaa1", "Первый серф")
    import_channel(cli)
    edit(cli, "pervyy-serf", titles=["Мой первый серф"])
    plan = save_plan(cli, tmp_path)
    saved = json.loads((tmp_path / "plan.json").read_text("utf-8"))
    (tmp_path / "plan.json").write_text(
        json.dumps(saved | {"channel_id": "UCotherchannel000000001"}), encoding="utf-8"
    )

    result = cli("apply", plan)

    assert result.exit_code == 1
    assert result.err == (
        "error: the plan is for channel UCotherchannel000000001, "
        "not the configured UCfakechannel0000000001\n"
    )
    assert connected.modifying_requests() == []
    (tmp_path / "plan.json").write_text("{}", encoding="utf-8")
    assert "not a plan saved by" in cli("apply", plan).err


def test_drift_is_neither_reverted_nor_accepted_and_no_video_is_deleted(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected, "aaaaaaaaaa1", "Первый серф")
    drifted = upload(connected, "aaaaaaaaaa2", "Волна")
    upload(connected, "aaaaaaaaaa3", "Пропала")
    import_channel(cli)
    video.snippet["description"] = "Правка в Studio"
    drifted.snippet["title"] = "Волна в Studio"
    del connected.videos["aaaaaaaaaa3"]
    edit(cli, "pervyy-serf", titles=["Мой первый серф"])
    plan = save_plan(cli, tmp_path)

    result = cli("apply", plan, "--json")

    assert result.exit_code == 0
    assert video.snippet["title"] == "Мой первый серф"
    assert video.snippet["description"] == "Правка в Studio"
    assert [request.method for request in connected.modifying_requests()] == ["PUT"]
    assert _changes(cli) == [("pervyy-serf", "description", "drift"), ("volna", "title", "drift")]


def test_unmanaged_status_properties_survive_the_whole_status_being_replaced(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected, "aaaaaaaaaa1", "Первый серф")
    video.status["containsSyntheticMedia"] = True
    import_channel(cli)
    edit(cli, "pervyy-serf", embeddable=False)
    plan = save_plan(cli, tmp_path)

    assert cli("apply", plan).exit_code == 0

    assert video.status["embeddable"] is False
    assert video.status["publicStatsViewable"] is True
    assert video.status["containsSyntheticMedia"] is True


def test_a_release_date_schedules_a_private_video_and_can_be_moved(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected, "aaaaaaaaaa1", "Первый серф")
    video.status["privacyStatus"] = "private"
    import_channel(cli)
    edit(cli, "pervyy-serf", access="public", release_at="2099-03-01T09:00:00Z")

    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0

    assert video.status["privacyStatus"] == "private"
    assert video.status["publishAt"] == "2099-03-01T09:00:00+00:00"
    assert _empty_plan(cli)
    edit(cli, "pervyy-serf", release_at="2099-04-01T09:00:00Z")
    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0
    assert video.status.get("publishAt") == "2099-04-01T09:00:00+00:00"
    assert _empty_plan(cli)


def test_a_release_date_in_the_past_publishes_at_once(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected, "aaaaaaaaaa1", "Первый серф")
    video.status["privacyStatus"] = "private"
    import_channel(cli)
    edit(cli, "pervyy-serf", access="public", release_at="2025-03-01T09:00:00Z")

    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0

    assert video.status["privacyStatus"] == "public"
    assert "publishAt" not in video.status
    assert _empty_plan(cli)


def test_youtube_refuses_to_schedule_a_video_that_is_already_public(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected, "aaaaaaaaaa1", "Первый серф")
    import_channel(cli)
    edit(cli, "pervyy-serf", release_at="2099-03-01T09:00:00Z")

    result = cli("apply", save_plan(cli, tmp_path))

    assert result.exit_code == 1
    assert "failed pervyy-serf: YouTube answered 400 invalidPublishAt" in result.err
    assert video.status["privacyStatus"] == "public"


def test_clearing_the_default_language_plans_nothing_as_youtube_keeps_the_old_one(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected)
    import_channel(cli)
    edit(cli, "pervyy-serf", default_language=None)
    assert _changes(cli) == []

    edit(cli, "pervyy-serf", tags=["серф"])
    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0

    assert video.snippet["defaultLanguage"] == "ru"
    last = json.loads((cli.video_dir("pervyy-serf") / "last_applied.json").read_text("utf-8"))
    assert last["default_language"] == "ru"
    assert _changes(cli) == []

    # A change made on YouTube is still reported.
    video.snippet["defaultLanguage"] = "en"
    assert _changes(cli) == [("pervyy-serf", "default_language", "conflict")]
