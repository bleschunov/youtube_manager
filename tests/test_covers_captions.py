import hashlib
import json
from typing import TYPE_CHECKING, TypedDict, cast

from conftest import edit, import_channel, save_plan, upload
from fake_youtube import FakeCaption

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli
    from fake_youtube import FakeYouTube

COVER = b"\xff\xd8\xff cover one"


def _cover(media: Path, name: str, content: bytes) -> dict[str, str]:
    path = media / "covers" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return {"path": f"covers/{name}", "sha256": hashlib.sha256(content).hexdigest()}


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


def test_a_new_active_cover_is_uploaded_from_the_media_drive_and_then_the_plan_is_empty(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected)
    import_channel(cli)
    media = tmp_path / "media"
    edit(cli, "pervyy-serf", covers=[_cover(media, "one.jpg", COVER)], active_cover=0)
    assert _changes(cli) == [("pervyy-serf", "cover", "pending")]

    result = cli("apply", save_plan(cli, tmp_path), "--media-root", str(media), "--json")

    assert result.json() == {
        "ok": True,
        "applied": ["pervyy-serf"],
        "failed": [],
        "not_attempted": [],
        "needs_local": [],
    }
    assert video.thumbnail == COVER
    assert _changes(cli) == []


def test_without_the_drive_apply_skips_the_cover_for_a_local_run_and_applies_the_rest(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected)
    import_channel(cli)
    cover = _cover(tmp_path / "media", "one.jpg", COVER)
    edit(
        cli,
        "pervyy-serf",
        titles=["Мой первый серф"],
        covers=[cover],
        active_cover=0,
        captions=[_captions(cli, "ru", SRT)],
    )

    result = cli("apply", save_plan(cli, tmp_path), "--json")

    assert result.exit_code == 0
    assert result.json() == {
        "ok": True,
        "applied": ["pervyy-serf"],
        "failed": [],
        "not_attempted": [],
        "needs_local": ["pervyy-serf"],
    }
    assert video.snippet["title"] == "Мой первый серф"
    assert [c.language for c in connected.captions.values()] == ["ru"]
    assert video.thumbnail is None
    assert _changes(cli) == [("pervyy-serf", "cover", "pending")]
    text = cli("apply", save_plan(cli, tmp_path))
    assert "needs a local run pervyy-serf: cover (no media root is configured)" in text.out


def test_a_cover_that_differs_from_its_checksum_is_not_uploaded(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected)
    import_channel(cli)
    media = tmp_path / "media"
    edit(cli, "pervyy-serf", covers=[_cover(media, "one.jpg", COVER)], active_cover=0)
    (media / "covers" / "one.jpg").write_bytes(b"altered")

    result = cli("apply", save_plan(cli, tmp_path), "--media-root", str(media))

    assert result.exit_code == 1
    assert "failed pervyy-serf: cover covers/one.jpg: checksum mismatch" in result.err
    assert video.thumbnail is None
    assert _changes(cli) == [("pervyy-serf", "cover", "pending")]


def test_a_running_test_leaves_title_and_cover_alone(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected)
    import_channel(cli)
    media = tmp_path / "media"
    covers = [_cover(media, "one.jpg", COVER), _cover(media, "two.jpg", b"cover two")]
    edit(
        cli,
        "pervyy-serf",
        titles=["Первый серф", "Мой первый серф"],
        active_title=1,
        covers=covers,
        active_cover=0,
        test=True,
        tags=["серф"],
    )
    # YouTube shows one of the variants while the test runs.
    video.snippet["title"] = "Мой первый серф?"
    assert _changes(cli) == [("pervyy-serf", "tags", "pending")]

    assert cli("apply", save_plan(cli, tmp_path), "--media-root", str(media)).exit_code == 0

    assert (video.snippet["title"], video.snippet["tags"]) == ("Мой первый серф?", ["серф"])
    assert video.thumbnail is None
    sent = connected.modifying_requests()
    assert [(r.method, r.url.path) for r in sent] == [("PUT", "/youtube/v3/videos")]
    assert json.loads(sent[0].content)["snippet"]["title"] == "Мой первый серф?"
    edit(cli, "pervyy-serf", test=False)
    assert _changes(cli) == [
        ("pervyy-serf", "title", "conflict"),
        ("pervyy-serf", "cover", "pending"),
    ]


def test_removing_every_cover_plans_nothing_as_youtube_keeps_the_last_one(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected)
    import_channel(cli)
    media = tmp_path / "media"
    edit(cli, "pervyy-serf", covers=[_cover(media, "one.jpg", COVER)], active_cover=0)
    assert cli("apply", save_plan(cli, tmp_path), "--media-root", str(media)).exit_code == 0

    edit(cli, "pervyy-serf", covers=[], active_cover=None)

    assert _changes(cli) == []


SRT = "1\n00:00:00,000 --> 00:00:02,000\nПривет\n"


def _captions(cli: Cli, language: str, text: str) -> dict[str, str]:
    name = f"captions.{language}.srt"
    (cli.video_dir("pervyy-serf") / name).write_text(text, encoding="utf-8")
    return {"language": language, "file": name}


def test_captions_are_inserted_then_updated_in_place_and_removed(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected)
    import_channel(cli)
    edit(cli, "pervyy-serf", captions=[_captions(cli, "ru", SRT)])
    assert _changes(cli) == [("pervyy-serf", "captions", "pending")]

    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0

    [track] = connected.captions.values()
    assert (track.youtube_id, track.language, track.content) == ("aaaaaaaaaa1", "ru", SRT.encode())
    assert _changes(cli) == []

    _captions(cli, "ru", SRT.replace("Привет", "Здравствуй"))
    edit(cli, "pervyy-serf", captions=[_captions(cli, "en", SRT.replace("Привет", "Hello"))])
    edit(
        cli,
        "pervyy-serf",
        captions=[
            {"language": "ru", "file": "captions.ru.srt"},
            {"language": "en", "file": "captions.en.srt"},
        ],
    )
    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0

    assert {c.language: c.content.decode() for c in connected.captions.values()} == {
        "ru": SRT.replace("Привет", "Здравствуй"),
        "en": SRT.replace("Привет", "Hello"),
    }
    assert connected.captions[track.caption_id].language == "ru"
    assert _changes(cli) == []

    edit(cli, "pervyy-serf", captions=[{"language": "en", "file": "captions.en.srt"}])
    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0

    assert [c.language for c in connected.captions.values()] == ["en"]
    assert _changes(cli) == []


def test_a_failed_captions_step_stays_in_the_next_plan(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected)
    import_channel(cli)
    edit(cli, "pervyy-serf", tags=["серф"], captions=[_captions(cli, "ru", SRT)])
    connected.refuse_captions["aaaaaaaaaa1"] = "invalidMetadata"

    result = cli("apply", save_plan(cli, tmp_path))

    assert result.exit_code == 1
    assert "failed pervyy-serf: YouTube answered 400 invalidMetadata" in result.err
    assert connected.captions == {}
    assert _changes(cli) == [("pervyy-serf", "captions", "pending")]
    del connected.refuse_captions["aaaaaaaaaa1"]
    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0
    assert _changes(cli) == []


def test_covers_and_captions_filled_by_import_count_as_applied(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected)
    import_channel(cli)
    media = tmp_path / "media"
    receipt = media / "finished" / "receipt.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text(
        '{"youtube_id": "aaaaaaaaaa1", "cover": "c.jpg", "captions": "c.srt"}', encoding="utf-8"
    )
    (media / "finished" / "c.jpg").write_bytes(COVER)
    (media / "finished" / "c.srt").write_text(SRT, encoding="utf-8")
    fill = ("import", "--fill", "--metadata", str(media / "finished"), "--media-root", str(media))
    assert cli(*fill).exit_code == 0

    assert _changes(cli) == []
    assert connected.modifying_requests() == []


def test_cover_and_captions_never_drift_so_resolve_refuses_them(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected)
    import_channel(cli)
    media = tmp_path / "media"
    cover = _cover(media, "one.jpg", COVER)
    edit(cli, "pervyy-serf", covers=[cover], captions=[_captions(cli, "ru", SRT)], active_cover=0)
    assert cli("apply", save_plan(cli, tmp_path), "--media-root", str(media)).exit_code == 0
    video.snippet["title"] = "Правка в Studio"
    video.thumbnail = b"set in Studio"
    connected.captions.clear()

    for name in ("cover", "captions"):
        result = cli("resolve", "pervyy-serf", name, "--accept")

        assert result.exit_code == 1
        assert result.err == f"error: pervyy-serf has no drift in: {name}\n"
    assert cli.read_manifest("pervyy-serf")["covers"] == [cover]
    assert _changes(cli) == [("pervyy-serf", "title", "drift")]


def test_a_cover_youtube_refuses_fails_and_stays_pending(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    video = upload(connected)
    import_channel(cli)
    media = tmp_path / "media"
    edit(cli, "pervyy-serf", covers=[_cover(media, "empty.jpg", b"")], active_cover=0)

    result = cli("apply", save_plan(cli, tmp_path), "--media-root", str(media))

    assert result.exit_code == 1
    assert "failed pervyy-serf: YouTube answered 400 mediaBodyRequired" in result.err
    assert video.thumbnail is None
    assert _changes(cli) == [("pervyy-serf", "cover", "pending")]


def test_a_captions_track_youtube_refuses_to_delete_stays_pending(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected)
    import_channel(cli)
    edit(cli, "pervyy-serf", captions=[_captions(cli, "ru", SRT)])
    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0
    edit(cli, "pervyy-serf", captions=[])
    connected.refuse_captions["aaaaaaaaaa1"] = "forbidden"

    result = cli("apply", save_plan(cli, tmp_path))

    assert result.exit_code == 1
    assert "failed pervyy-serf: YouTube answered 400 forbidden" in result.err
    assert len(connected.captions) == 1
    assert _changes(cli) == [("pervyy-serf", "captions", "pending")]


def test_fill_records_only_what_it_filled_so_hand_added_captions_and_covers_stay_pending(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected)
    import_channel(cli)
    media = tmp_path / "media"
    cover = _cover(media, "one.jpg", COVER)
    edit(cli, "pervyy-serf", covers=[cover], captions=[_captions(cli, "ru", SRT)], active_cover=0)
    old = tmp_path / "old"
    old.mkdir()
    (old / "receipt.json").write_text(
        '{"youtube_id": "aaaaaaaaaa1", "old_name": "серф 2019"}', encoding="utf-8"
    )

    assert cli("import", "--fill", "--metadata", str(old)).exit_code == 0

    assert cli.read_manifest("pervyy-serf")["old_name"] == "серф 2019"
    assert _changes(cli) == [
        ("pervyy-serf", "cover", "pending"),
        ("pervyy-serf", "captions", "pending"),
    ]


def test_captions_steps_touch_only_the_tracks_the_tool_made(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected)
    import_channel(cli)
    studio = FakeCaption("studio-1", "aaaaaaaaaa1", "ru", b"made in Studio", name="Студия")
    connected.captions[studio.caption_id] = studio
    edit(cli, "pervyy-serf", captions=[_captions(cli, "ru", SRT)])

    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0
    [own] = [c for c in connected.captions.values() if c.caption_id != "studio-1"]
    assert (own.language, own.content) == ("ru", SRT.encode())

    _captions(cli, "ru", SRT.replace("Привет", "Здравствуй"))
    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0
    assert own.content == SRT.replace("Привет", "Здравствуй").encode()

    edit(cli, "pervyy-serf", captions=[])
    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0
    assert list(connected.captions.values()) == [studio]
    assert studio.content == b"made in Studio"
    assert _changes(cli) == []


def _filled_captions(cli: Cli, tmp_path: Path) -> None:
    """Import pervyy-serf and record its ru captions as filled from an old receipt."""
    old = tmp_path / "old"
    old.mkdir()
    (old / "receipt.json").write_text(
        '{"youtube_id": "aaaaaaaaaa1", "captions": "c.srt"}', encoding="utf-8"
    )
    (old / "c.srt").write_text(SRT, encoding="utf-8")
    assert cli("import", "--fill", "--metadata", str(old)).exit_code == 0


def test_captions_filled_by_import_update_the_one_track_the_upload_went_out_with(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected)
    import_channel(cli)
    uploaded = FakeCaption("old-1", "aaaaaaaaaa1", "ru", SRT.encode())
    connected.captions[uploaded.caption_id] = uploaded
    _filled_captions(cli, tmp_path)
    _captions(cli, "ru", SRT.replace("Привет", "Здравствуй"))

    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0

    assert list(connected.captions.values()) == [uploaded]
    assert uploaded.content == SRT.replace("Привет", "Здравствуй").encode()
    assert _changes(cli) == []


def test_captions_filled_by_import_are_not_changed_when_the_track_is_ambiguous(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected)
    import_channel(cli)
    for caption_id, name in (("old-1", ""), ("old-2", "Студия")):
        track = FakeCaption(caption_id, "aaaaaaaaaa1", "ru", SRT.encode(), name=name)
        connected.captions[caption_id] = track
    _filled_captions(cli, tmp_path)
    _captions(cli, "ru", SRT.replace("Привет", "Здравствуй"))

    result = cli("apply", save_plan(cli, tmp_path))

    assert result.exit_code == 1
    assert (
        "failed pervyy-serf: pervyy-serf: YouTube has 2 standard ru captions tracks and none is "
        "known to be the tool's; delete the extra ones in Studio"
    ) in result.err
    assert {c.content for c in connected.captions.values()} == {SRT.encode()}
    assert _changes(cli) == [("pervyy-serf", "captions", "pending")]


def test_a_tool_track_deleted_in_studio_is_inserted_again_or_left_gone(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    upload(connected)
    import_channel(cli)
    edit(cli, "pervyy-serf", captions=[_captions(cli, "ru", SRT)])
    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0
    connected.captions.clear()

    _captions(cli, "ru", SRT.replace("Привет", "Здравствуй"))
    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0
    [again] = connected.captions.values()
    assert again.content == SRT.replace("Привет", "Здравствуй").encode()

    connected.captions.clear()
    edit(cli, "pervyy-serf", captions=[])
    assert cli("apply", save_plan(cli, tmp_path)).exit_code == 0
    assert connected.captions == {}
    assert _changes(cli) == []
