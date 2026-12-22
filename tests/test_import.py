import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli
    from fake_youtube import FakeYouTube

CHANNEL = "UCfakechannel0000000001"
ID_LIST = "import/video-ids.json"


def _read_list(repo: Path) -> list[dict[str, str | None]]:
    data = json.loads((repo / ID_LIST).read_text(encoding="utf-8"))
    videos: list[dict[str, str | None]] = data["videos"]
    return videos


def _write_list(repo: Path, videos: list[dict[str, str | None]]) -> None:
    (repo / ID_LIST).write_text(
        json.dumps({"format_version": 1, "videos": videos}, ensure_ascii=False), encoding="utf-8"
    )


def test_import_proposes_video_ids_as_one_list_and_writes_no_manifest(
    cli: Cli, connected: FakeYouTube, repo: Path
) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф", duration="PT12M3S")
    connected.add_video(CHANNEL, "aaaaaaaaaa2", title="Волна!", duration="PT45S")

    result = cli("import", "--json")

    assert result.exit_code == 0
    assert result.json() == {"ok": True, "proposed": 2, "list": ID_LIST}
    assert _read_list(repo) == [
        {"youtube_id": "aaaaaaaaaa2", "video_id": "volna", "kind": "short", "title": "Волна!"},
        {
            "youtube_id": "aaaaaaaaaa1",
            "video_id": "pervyy-serf",
            "kind": "long",
            "title": "Первый серф",
        },
    ]
    assert not (repo / "videos").exists()
    assert connected.modifying_requests() == []


def test_import_write_creates_a_manifest_and_last_applied_state_for_every_listed_video(
    cli: Cli, connected: FakeYouTube
) -> None:
    long = connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф", duration="PT12M3S")
    long.snippet |= {
        "description": "Едем на океан.",
        "tags": ["серф", "океан"],
        "categoryId": "17",
        "defaultLanguage": "ru",
        "defaultAudioLanguage": "ru",
    }
    short = connected.add_video(CHANNEL, "aaaaaaaaaa2", title="Волна!", duration="PT45S")
    short.status |= {"privacyStatus": "private", "publishAt": "2025-03-01T09:00:00Z"}
    cli("import")

    result = cli("import", "--write", "--json")

    assert result.exit_code == 0
    assert result.json() == {"ok": True, "imported": ["volna", "pervyy-serf"], "kept": []}
    manifest = cli.read_manifest("pervyy-serf")
    assert manifest == {
        "format_version": 1,
        "video_id": "pervyy-serf",
        "kind": "long",
        "old_name": None,
        "titles": ["Первый серф"],
        "active_title": 0,
        "covers": [],
        "active_cover": None,
        "test": False,
        "description_file": "description.md",
        "chapters": [],
        "tags": ["серф", "океан"],
        "origins": [],
        "assets": [],
        "timeline": None,
        "captions": [],
        "transcript_file": None,
        "access": "public",
        "release_at": None,
        "category_id": "17",
        "default_language": "ru",
        "default_audio_language": "ru",
        "license": "youtube",
        "embeddable": True,
        "made_for_kids": False,
        "upload": {"youtube_id": "aaaaaaaaaa1", "uploaded_on": "2024-01-01"},
        "previous_uploads": [],
    }
    description = cli.video_dir("pervyy-serf") / "description.md"
    assert description.read_text(encoding="utf-8") == "Едем на океан."
    scheduled = cli.read_manifest("volna")
    assert (scheduled["kind"], scheduled["access"], scheduled["release_at"]) == (
        "short",
        "public",
        "2025-03-01T09:00:00Z",
    )
    last_applied = json.loads(
        (cli.video_dir("volna") / "last_applied.json").read_text(encoding="utf-8")
    )
    assert last_applied == {
        "format_version": 1,
        "youtube_id": "aaaaaaaaaa2",
        "title": "Волна!",
        "description": "",
        "tags": [],
        "category_id": "22",
        "default_language": None,
        "default_audio_language": "ru",
        "access": "public",
        "release_at": "2025-03-01T09:00:00Z",
        "license": "youtube",
        "embeddable": True,
        "made_for_kids": False,
        "cover": None,
        "captions": {},
        "caption_ids": {},
    }
    assert cli("check").exit_code == 0
    assert connected.modifying_requests() == []


def test_import_write_follows_the_edited_list(cli: Cli, connected: FakeYouTube, repo: Path) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф", duration="PT2M")
    connected.add_video(CHANNEL, "aaaaaaaaaa2", title="Трейлер канала")
    cli("import")
    first, second = _read_list(repo)
    _write_list(
        repo,
        [first | {"video_id": None}, second | {"video_id": "serf-na-bali", "kind": "long"}],
    )

    result = cli("import", "--write", "--json")

    assert result.json() == {"ok": True, "imported": ["serf-na-bali"], "kept": []}
    assert cli.read_manifest("serf-na-bali")["kind"] == "long"
    assert not cli.video_dir("trayler-kanala").exists()


def test_rerunning_import_keeps_the_edited_list_and_proposes_new_uploads(
    cli: Cli, connected: FakeYouTube, repo: Path
) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    cli("import")
    (entry,) = _read_list(repo)
    _write_list(repo, [entry | {"video_id": "serf-na-bali"}])
    connected.add_video(CHANNEL, "aaaaaaaaaa2", title="Первый серф")

    result = cli("import", "--json")

    assert result.json() == {"ok": True, "proposed": 2, "list": ID_LIST}
    assert [(e["youtube_id"], e["video_id"]) for e in _read_list(repo)] == [
        ("aaaaaaaaaa2", "pervyy-serf"),
        ("aaaaaaaaaa1", "serf-na-bali"),
    ]


def test_import_proposes_unique_video_ids(cli: Cli, connected: FakeYouTube, repo: Path) -> None:
    cli("new", "волна")
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Волна")
    connected.add_video(CHANNEL, "aaaaaaaaaa2", title="Первый серф")
    connected.add_video(CHANNEL, "aaaaaaaaaa3", title="Первый серф")

    cli("import")

    assert [(e["youtube_id"], e["video_id"]) for e in _read_list(repo)] == [
        ("aaaaaaaaaa3", "pervyy-serf-2"),
        ("aaaaaaaaaa2", "pervyy-serf"),
        ("aaaaaaaaaa1", "volna-2"),
    ]


def test_rerunning_an_interrupted_import_finishes_it_and_keeps_earlier_corrections(
    cli: Cli, connected: FakeYouTube
) -> None:
    for n in range(51):
        connected.add_video(CHANNEL, f"aaaaaaaaa{n:02d}", title=f"Видео {n}")
    cli("import")
    # Enough quota to check the channel and fetch one batch of 50 videos, not the second.
    connected.quota_remaining = 2

    interrupted = cli("import", "--write")

    assert interrupted.exit_code == 1
    assert "quotaExceeded" in interrupted.err
    corrected = cli.read_manifest("video-50")
    corrected["old_name"] = "Серф, день первый"
    cli.write_manifest("video-50", corrected)
    connected.quota_remaining = None

    result = cli("import", "--write", "--json")

    data = result.json()
    assert isinstance(data, dict)
    assert data["imported"] == ["video-0"]
    assert len(data["kept"]) == 50  # type: ignore[arg-type]
    assert cli.read_manifest("video-50")["old_name"] == "Серф, день первый"
    assert connected.modifying_requests() == []


def test_import_write_refuses_a_list_with_bad_video_ids_and_writes_nothing(
    cli: Cli, connected: FakeYouTube, repo: Path
) -> None:
    cli("new", "волна")
    for n in range(4):
        connected.add_video(CHANNEL, f"aaaaaaaaaa{n}", title=f"Видео {n}")
    cli("import")
    entries = _read_list(repo)
    ids = ["serf", "serf", "Серф на Бали", "volna"]
    _write_list(repo, [e | {"video_id": i} for e, i in zip(entries, ids, strict=True)])

    result = cli("import", "--write", "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "errors": [
            {"video": ID_LIST, "field": "videos.1.video_id", "problem": "serf is listed twice"},
            {
                "video": ID_LIST,
                "field": "videos.2.video_id",
                "problem": "must be lowercase Latin words joined by hyphens",
            },
            {
                "video": ID_LIST,
                "field": "videos.3.video_id",
                "problem": "volna already exists for another video",
            },
        ],
    }
    assert sorted(path.name for path in (repo / "videos").iterdir()) == ["volna"]


def test_import_write_before_a_proposal_says_to_propose_first(
    cli: Cli, connected: FakeYouTube
) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")

    result = cli("import", "--write")

    assert result.exit_code == 1
    assert result.err == (
        f"error: there is no {ID_LIST} yet; run `youtube-manager import` to propose one\n"
    )


def test_import_write_reports_a_malformed_list(
    cli: Cli, connected: FakeYouTube, repo: Path
) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    cli("import")
    (entry,) = _read_list(repo)
    _write_list(repo, [entry | {"kind": "medium"}])

    result = cli("import", "--write", "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "errors": [
            {
                "video": ID_LIST,
                "field": "videos.0.kind",
                "problem": "input should be 'long' or 'short'",
            }
        ],
    }


def test_import_keeps_chapters_as_a_list_and_the_plan_stays_empty(
    cli: Cli, connected: FakeYouTube
) -> None:
    video = connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф")
    video.snippet["description"] = "Едем на океан.\n0:00 Пляж\n0:30 Волна\n1:10 Закат\nПока!"
    assert cli("import").exit_code == 0
    assert cli("import", "--write").exit_code == 0

    manifest = cli.read_manifest("pervyy-serf")
    text = (cli.video_dir("pervyy-serf") / "description.md").read_text(encoding="utf-8")
    plan = cli("plan", "--json").json()

    assert manifest["chapters"] == [
        {"start": "0:00", "title": "Пляж"},
        {"start": "0:30", "title": "Волна"},
        {"start": "1:10", "title": "Закат"},
    ]
    assert text == "Едем на океан.\n{{chapters}}\nПока!"
    assert isinstance(plan, dict)
    assert plan["summary"] == {"pending": 0, "drift": 0, "conflict": 0}


def test_import_proposes_an_id_for_a_title_with_letters_it_cannot_spell(
    cli: Cli, connected: FakeYouTube, repo: Path
) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Серф в 東京")

    result = cli("import")

    assert result.exit_code == 0
    assert [entry["video_id"] for entry in _read_list(repo)] == ["serf-v"]


def test_import_write_refuses_a_value_a_manifest_cannot_hold(
    cli: Cli, connected: FakeYouTube, repo: Path
) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф").snippet["defaultLanguage"] = (
        "Russian"
    )
    assert cli("import").exit_code == 0

    result = cli("import", "--write", "--json")

    assert result.exit_code == 1
    data = result.json()
    assert isinstance(data, dict)
    assert str(data["error"]).startswith(
        "YouTube holds values a manifest cannot: pervyy-serf: default_language:"
    )
    assert not (repo / "videos").exists()


def test_import_lists_an_upload_youtube_repeats_across_pages_once(
    cli: Cli, connected: FakeYouTube, repo: Path
) -> None:
    connected.add_video(CHANNEL, "bbbbbbbbb01", title="Ролик один")
    connected.add_video(CHANNEL, "bbbbbbbbb02", title="Ролик два")
    connected.add_video(CHANNEL, "bbbbbbbbb03", title="Первый серф")
    connected.add_video(CHANNEL, "bbbbbbbbb04", title="Первый серф")
    for n in range(5, 53):
        connected.add_video(CHANNEL, f"bbbbbbbbb{n:02}", title=f"Ролик {n}")
    # The last three uploads of the first page, the two named alike among them, come again.
    connected.repeat_across_pages = 3

    result = cli("import", "--json")

    assert result.json() == {"ok": True, "proposed": 52, "list": ID_LIST}
    videos = _read_list(repo)
    assert len({entry["youtube_id"] for entry in videos}) == 52
    assert [(e["youtube_id"], e["video_id"]) for e in videos[-4:]] == [
        ("bbbbbbbbb04", "pervyy-serf-2"),
        ("bbbbbbbbb03", "pervyy-serf"),
        ("bbbbbbbbb02", "rolik-dva"),
        ("bbbbbbbbb01", "rolik-odin"),
    ]


def test_import_leaves_hashtags_out_of_proposed_ids(
    cli: Cli, connected: FakeYouTube, repo: Path
) -> None:
    connected.add_video(CHANNEL, "cccccccccc1", title="Первый серф #серф #океан")
    connected.add_video(CHANNEL, "cccccccccc2", title="#волна #shorts")

    cli("import")

    assert [(e["youtube_id"], e["video_id"]) for e in _read_list(repo)] == [
        ("cccccccccc2", "volna-shorts"),
        ("cccccccccc1", "pervyy-serf"),
    ]
