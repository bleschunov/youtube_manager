import json
from typing import TYPE_CHECKING, TypedDict, cast

import pytest
from fake_youtube import CLIENT_ID, CLIENT_SECRET

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli, Result
    from fake_youtube import FakeVideo, FakeYouTube

CHANNEL = "UCfakechannel0000000001"


@pytest.fixture
def connected(youtube: FakeYouTube, repo: Path, monkeypatch: pytest.MonkeyPatch) -> FakeYouTube:
    youtube.add_channel(CHANNEL, "Серф")
    (repo / "channel.json").write_text(
        json.dumps({"format_version": 1, "channel_id": CHANNEL}), encoding="utf-8"
    )
    monkeypatch.setenv("YOUTUBE_MANAGER_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("YOUTUBE_MANAGER_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("YOUTUBE_MANAGER_REFRESH_TOKEN", youtube.grant_refresh_token(CHANNEL))
    return youtube


def _import(cli: Cli) -> None:
    assert cli("import").exit_code == 0
    assert cli("import", "--write").exit_code == 0


def test_plan_right_after_import_is_empty_and_modifies_nothing(
    cli: Cli, connected: FakeYouTube
) -> None:
    video = connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    video.snippet |= {"description": "Едем на океан.", "tags": ["серф"]}
    scheduled = connected.add_video(CHANNEL, "aaaaaaaaaa2", title="Волна!", duration="PT45S")
    scheduled.status |= {"privacyStatus": "private", "publishAt": "2099-03-01T09:00:00Z"}
    _import(cli)
    assert cli("new", "Ещё", "не", "загружено").exit_code == 0  # new uploads are a later ticket

    result = cli("plan", "--json")

    assert result.exit_code == 0
    assert result.json() == {
        "ok": True,
        "summary": {"pending": 0, "drift": 0, "conflict": 0},
        "plan": {"format_version": 1, "channel_id": CHANNEL, "videos": [], "missing": []},
    }
    assert cli("plan").out.strip() == "no changes: YouTube matches the manifests"
    assert connected.modifying_requests() == []


class _Plan(TypedDict):
    videos: list[dict[str, list[dict[str, object]]]]
    missing: list[dict[str, str]]


class _Output(TypedDict):
    summary: dict[str, int]
    plan: _Plan


def _data(result: Result) -> _Output:
    return cast("_Output", result.json())


def _changes(result: Result) -> list[dict[str, object]]:
    return [change for video in _data(result)["plan"]["videos"] for change in video["changes"]]


def test_a_manifest_edit_is_a_pending_change_from_youtubes_value_to_the_manifests(
    cli: Cli, connected: FakeYouTube
) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    _import(cli)
    manifest = cli.read_manifest("pervyy-serf")
    manifest["titles"] = ["Мой первый серф"]
    manifest["tags"] = ["серф"]
    cli.write_manifest("pervyy-serf", manifest)

    result = cli("plan", "--json")

    assert result.exit_code == 0
    assert _changes(result) == [
        {
            "field": "title",
            "kind": "pending",
            "old": "Первый серф",
            "new": "Мой первый серф",
            "observed": None,
            "attention": False,
        },
        {
            "field": "tags",
            "kind": "pending",
            "old": [],
            "new": ["серф"],
            "observed": None,
            "attention": False,
        },
    ]
    assert _data(result)["summary"] == {"pending": 2, "drift": 0, "conflict": 0}
    assert cli("plan").out.splitlines() == [
        "pervyy-serf (aaaaaaaaaa1)",
        '  pending   title: "Первый серф" -> "Мой первый серф"',
        '  pending   tags: [] -> ["серф"]',
        "pending 2, drift 0, conflict 0",
    ]
    assert connected.modifying_requests() == []


def test_studio_edits_are_drift_and_edits_on_both_sides_are_conflicts(
    cli: Cli, connected: FakeYouTube
) -> None:
    video = connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    video.snippet |= {"description": "Едем на океан."}
    _import(cli)
    video.snippet |= {
        "title": "Серф в Португалии",
        "description": "Едем на океан!",
        "tags": ["серф"],
    }
    manifest = cli.read_manifest("pervyy-serf")
    manifest["tags"] = ["серф"]
    cli.write_manifest("pervyy-serf", manifest)
    (cli.video_dir("pervyy-serf") / "description.md").write_text("Едем на океан?", encoding="utf-8")

    result = cli("plan", "--json")

    assert result.exit_code == 0
    assert _changes(result) == [
        {
            "field": "title",
            "kind": "drift",
            "old": "Первый серф",
            "new": "Серф в Португалии",
            "observed": None,
            "attention": False,
        },
        {
            "field": "description",
            "kind": "conflict",
            "old": "Едем на океан.",
            "new": "Едем на океан?",
            "observed": "Едем на океан!",
            "attention": False,
        },
    ]
    assert cli("plan").out.splitlines() == [
        "pervyy-serf (aaaaaaaaaa1)",
        '  drift     title: "Первый серф" -> "Серф в Португалии"',
        (
            '  conflict  description: last applied "Едем на океан.", manifest "Едем на океан?", '
            'YouTube "Едем на океан!"'
        ),
        "pending 0, drift 1, conflict 1",
    ]


def test_going_public_and_a_moved_release_date_stand_out(cli: Cli, connected: FakeYouTube) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф").status |= {
        "privacyStatus": "private"
    }
    connected.add_video(CHANNEL, "aaaaaaaaaa2", title="Волна!").status |= {
        "privacyStatus": "private",
        "publishAt": "2099-03-01T09:00:00Z",
    }
    _import(cli)
    first = cli.read_manifest("pervyy-serf")
    first["access"] = "public"
    cli.write_manifest("pervyy-serf", first)
    second = cli.read_manifest("volna")
    second["release_at"] = "2099-02-01T09:00:00Z"
    cli.write_manifest("volna", second)

    result = cli("plan", "--json")

    assert [(change["field"], change["attention"]) for change in _changes(result)] == [
        ("access", True),
        ("release_at", True),
    ]
    assert cli("plan").out.splitlines() == [
        "pervyy-serf (aaaaaaaaaa1)",
        '! pending   access: "private" -> "public"  (goes public)',
        "volna (aaaaaaaaaa2)",
        (
            '! pending   release_at: "2099-03-01T09:00:00Z" -> "2099-02-01T09:00:00Z"'
            "  (release date moves)"
        ),
        "pending 2, drift 0, conflict 0",
    ]


def _go_public(video: FakeVideo) -> None:
    """Play YouTube releasing a scheduled video: it turns public and stops reporting publishAt."""
    del video.status["publishAt"]
    video.status["privacyStatus"] = "public"


def test_a_scheduled_video_that_went_public_on_time_is_not_drift(
    cli: Cli, connected: FakeYouTube
) -> None:
    video = connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    video.status |= {"privacyStatus": "private", "publishAt": "2025-03-01T09:00:00Z"}
    _import(cli)
    _go_public(video)

    result = cli("plan", "--json")

    assert _changes(result) == []


def test_a_scheduled_video_published_before_its_release_date_is_drift(
    cli: Cli, connected: FakeYouTube
) -> None:
    video = connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    video.status |= {"privacyStatus": "private", "publishAt": "2099-03-01T09:00:00Z"}
    _import(cli)
    _go_public(video)

    result = cli("plan", "--json")

    assert [(c["field"], c["kind"], c["old"], c["new"]) for c in _changes(result)] == [
        ("release_at", "drift", "2099-03-01T09:00:00Z", None)
    ]


def test_a_plan_is_saved_for_apply_with_the_states_it_was_made_from(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    _import(cli)
    manifest = cli.read_manifest("pervyy-serf")
    manifest["titles"] = ["Мой первый серф"]
    cli.write_manifest("pervyy-serf", manifest)
    saved = tmp_path / "plan.json"

    result = cli("plan", "--out", str(saved), "--json")

    plan = json.loads(saved.read_text(encoding="utf-8"))
    assert plan == _data(result)["plan"]
    (video,) = plan["videos"]
    assert (video["video_id"], video["youtube_id"]) == ("pervyy-serf", "aaaaaaaaaa1")
    basis = video["basis"]
    assert basis["intent"]["title"] == "Мой первый серф"
    assert basis["last_applied"]["title"] == "Первый серф"
    assert basis["observed"]["title"] == "Первый серф"
    assert basis["observed"]["access"] == "public"
    assert f"saved the plan to {saved}" in cli("plan", "--out", str(saved)).out


def test_an_upload_youtube_no_longer_has_is_reported_as_missing(
    cli: Cli, connected: FakeYouTube
) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    _import(cli)
    del connected.videos["aaaaaaaaaa1"]

    result = cli("plan", "--json")

    assert result.exit_code == 0
    assert _data(result)["plan"]["missing"] == [
        {"video_id": "pervyy-serf", "youtube_id": "aaaaaaaaaa1"}
    ]
    assert "pervyy-serf (aaaaaaaaaa1): YouTube no longer has this upload" in cli("plan").out


def test_without_last_applied_state_a_difference_is_a_conflict_never_a_pending_change(
    cli: Cli, connected: FakeYouTube
) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    _import(cli)
    (cli.video_dir("pervyy-serf") / "last_applied.json").unlink()
    manifest = cli.read_manifest("pervyy-serf")
    manifest["titles"] = ["Мой первый серф"]
    cli.write_manifest("pervyy-serf", manifest)

    result = cli("plan", "--json")

    (change,) = _changes(result)
    assert (change["kind"], change["old"], change["new"], change["observed"]) == (
        "conflict",
        None,
        "Мой первый серф",
        "Первый серф",
    )


def test_plan_refuses_while_check_finds_problems(cli: Cli, connected: FakeYouTube) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    _import(cli)
    (cli.video_dir("pervyy-serf") / "description.md").unlink()

    result = cli("plan", "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "error": "the manifests have problems; fix what `youtube-manager check` reports first",
    }


def test_plan_refuses_a_broken_last_applied_state(cli: Cli, connected: FakeYouTube) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    _import(cli)
    (cli.video_dir("pervyy-serf") / "last_applied.json").write_text("{}", encoding="utf-8")

    result = cli("plan")

    assert result.exit_code == 1
    assert "pervyy-serf: last_applied.json is invalid" in result.err
