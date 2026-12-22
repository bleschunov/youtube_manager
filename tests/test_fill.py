import json
import unicodedata
from typing import TYPE_CHECKING

from conftest import CHANNEL, import_channel

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli
    from fake_youtube import FakeYouTube

LACKING = "import/lacking.json"


def _imported(cli: Cli, connected: FakeYouTube, *videos: tuple[str, str]) -> None:
    for youtube_id, title in videos:
        connected.add_video(CHANNEL, youtube_id, title=title)
    import_channel(cli)


def _fill(cli: Cli, *args: str) -> dict[str, object]:
    result = cli("import", "--fill", *args, "--json")
    data = result.json()
    assert isinstance(data, dict)
    assert result.exit_code == 0, data
    return data


def test_fill_lists_what_is_missing_for_every_imported_video(
    cli: Cli, connected: FakeYouTube, repo: Path
) -> None:
    _imported(cli, connected, ("aaaaaaaaaa1", "Первый серф"), ("aaaaaaaaaa2", "Волна"))
    # A video not on YouTube yet has nothing to fetch, and a broken manifest is left to check.
    assert cli("new", "Ещё", "не", "загружено").exit_code == 0
    (repo / "videos" / "slomano").mkdir()
    (repo / "videos" / "slomano" / "manifest.json").write_text("{", encoding="utf-8")

    data = _fill(cli)

    missing = [
        {
            "video_id": "pervyy-serf",
            "youtube_id": "aaaaaaaaaa1",
            "lacks": ["cover", "captions", "finished_file"],
            "thumbnail_url": None,
            "takeout_files": [],
        },
        {
            "video_id": "volna",
            "youtube_id": "aaaaaaaaaa2",
            "lacks": ["cover", "captions", "finished_file"],
            "thumbnail_url": None,
            "takeout_files": [],
        },
    ]
    assert data == {
        "ok": True,
        "filled": [],
        "disagreements": [],
        "unread": [],
        "lacking": missing,
    }
    listed = json.loads((repo / LACKING).read_text(encoding="utf-8"))
    assert listed == {"format_version": 1, "videos": missing}
    assert connected.modifying_requests() == []


def _tree(folder: Path) -> dict[str, tuple[bytes, int]]:
    return {
        path.relative_to(folder).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _write(folder: Path, name: str, content: str | dict[str, object] | list[object]) -> None:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    path.write_text(text, encoding="utf-8")


def test_old_metadata_fills_old_name_captions_and_transcript_without_being_changed(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _imported(cli, connected, ("aaaaaaaaaa1", "Первый серф"))
    old = tmp_path / "old"
    _write(
        old,
        "серф/receipt.json",
        {
            "youtube_id": "aaaaaaaaaa1",
            "old_name": "серф 2019",
            "captions": {"ru": "серф.ru.srt"},
            "transcript": "серф.txt",
            "uploaded_by": "old uploader",
        },
    )
    _write(old, "серф/серф.ru.srt", "1\n00:00:00,000 --> 00:00:02,000\nПривет\n")
    _write(old, "серф/серф.txt", "Привет, океан.")
    before = _tree(old)

    data = _fill(cli, "--metadata", str(old))

    assert data["filled"] == [
        {"video_id": "pervyy-serf", "field": "old_name", "source": "серф/receipt.json"},
        {"video_id": "pervyy-serf", "field": "captions", "source": "серф/receipt.json"},
        {"video_id": "pervyy-serf", "field": "transcript_file", "source": "серф/receipt.json"},
    ]
    manifest = cli.read_manifest("pervyy-serf")
    assert manifest["old_name"] == "серф 2019"
    assert manifest["captions"] == [{"language": "ru", "file": "captions.ru.srt"}]
    assert manifest["transcript_file"] == "transcript.txt"
    folder = cli.video_dir("pervyy-serf")
    assert (folder / "captions.ru.srt").read_text(encoding="utf-8").endswith("Привет\n")
    assert (folder / "transcript.txt").read_text(encoding="utf-8") == "Привет, океан."
    assert data["lacking"] == [
        {
            "video_id": "pervyy-serf",
            "youtube_id": "aaaaaaaaaa1",
            "lacks": ["cover", "finished_file"],
            "thumbnail_url": None,
            "takeout_files": [],
        }
    ]
    assert _tree(old) == before
    assert cli("check").exit_code == 0


def test_api_values_win_over_old_metadata_and_disagreements_are_reported(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф").snippet |= {
        "description": "Едем на океан.",
        "tags": ["серф", "океан"],
    }
    cli("import")
    cli("import", "--write")
    old = tmp_path / "old"
    _write(
        old,
        "receipts.json",
        [
            {
                "url": "https://youtu.be/aaaaaaaaaa1",
                "title": "Первый серфинг",
                "description": "Едем на океан.\n",
                "tags": "океан, серф",
            },
            {"url": "https://youtu.be/aaaaaaaaaa1", "tags": ["серф", "ветер"]},
            {"url": "https://youtu.be/zzzzzzzzzz9", "title": "Чужое видео"},
        ],
    )

    data = _fill(cli, "--metadata", str(old))

    assert data["disagreements"] == [
        {
            "video_id": "pervyy-serf",
            "field": "title",
            "kept": "Первый серф",
            "other": "Первый серфинг",
            "source": "receipts.json",
        },
        {
            "video_id": "pervyy-serf",
            "field": "tags",
            "kept": ["серф", "океан"],
            "other": ["серф", "ветер"],
            "source": "receipts.json",
        },
    ]
    assert data["unread"] == [{"source": "receipts.json", "problem": "names no imported upload"}]
    assert cli.read_manifest("pervyy-serf")["titles"] == ["Первый серф"]


YOUTUBE = "YouTube and YouTube Music"
PLAYLIST_CSV = "Video ID,Playlist Video Creation Timestamp,Video Title\naaaaaaaaaa1,2020,Другое\n"
COMMENTS_CSV = "Comment ID,Channel ID,Video ID,Comment Text\nc1,UC1,aaaaaaaaaa1,Класс\n"
VIDEOS_HEAD = (
    "Video ID,Approx Duration (ms),Video Audio Language,Video Category,"
    "Video Description (Original),Video Description (Original) Language,Channel ID,"
    "Tag 1,Tag 2,Tag 3,Video Title (Original),Video Title (Original) Language,Privacy,"
    "Video State,Video Create Timestamp"
)
TAKEOUT_CSV = (
    f"{VIDEOS_HEAD}\n"
    "aaaaaaaaaa1,600000,ru,Travel,,,UC1,,,,Первый серф,ru,Public,Processed,"
    "2020-01-01T10:00:00+00:00\n"
)


def test_takeout_videos_tables_are_compared_with_the_api_and_the_rest_left_alone(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    connected.add_video(CHANNEL, "aaaaaaaaaa1", title="Первый серф").snippet |= {
        "description": "Едем на океан.\nВолны.",
        "tags": ["серф", "океан"],
    }
    _imported(cli, connected, ("aaaaaaaaaa2", "Волна"), ("aaaaaaaaaa3", "Ветер"))
    takeout = tmp_path / "Takeout"
    metadata = f"{YOUTUBE}/video metadata"
    # CSV line ends, a BOM and another tag order are no disagreement.
    _write(
        takeout,
        f"{metadata}/videos.csv",
        f"\ufeff{VIDEOS_HEAD}\r\n"
        'aaaaaaaaaa1,600000,ru,Travel,"Едем на океан.\r\nВолны.",ru,UC1,океан,серф,,'
        "Первый серф,ru,Public,Processed,2020-01-01T10:00:00+00:00\r\n",
    )
    # A split table's parts hold other columns.
    _write(
        takeout,
        f"{metadata}/videos(1).csv",
        "Video ID,Video Category,Video Description (Original),Channel ID,Tag 1,"
        "Video Title (Original),Privacy,Video State,Video Create Timestamp,"
        "Video Publish Timestamp\n"
        "aaaaaaaaaa2,People,Старое описание,UC1,волна,Волна старая,Private,Uploaded,"
        "2020-01-02T10:00:00+00:00,2020-01-03T10:00:00+00:00\n",
    )
    # Video texts come second: they never override the videos tables.
    _write(
        takeout,
        f"{metadata}/video texts.csv",
        "Video ID,Video Text Create Timestamp,Video Description Text Segments 1,"
        "Video Title Text Segments 1,Video Title Text Segments 2,Video Text Update Timestamp\n"
        "aaaaaaaaaa1,2020,Другое,Другой ,заголовок,2020\n"
        "aaaaaaaaaa3,2020,Другое,Ветер ,утром,2020\n",
    )
    # Recordings hold location data: known, and never read.
    _write(
        takeout,
        f"{metadata}/video recordings.csv",
        "Video ID,Video Recording Date,Video Recording Altitude,Latitude,Longitude\n"
        "aaaaaaaaaa1,2020-01-01,10,1.5,2.5\n",
    )
    _write(
        takeout,
        f"{metadata}/video recordings(1).csv",
        "Video ID,Video Recording Altitude,Latitude,Longitude\naaaaaaaaaa2,10,1.5,2.5\n",
    )
    # Other folders hold CSVs with video IDs too; they are not video metadata.
    _write(takeout, f"{YOUTUBE}/playlists/Серфинг-videos.csv", PLAYLIST_CSV)
    _write(takeout, f"{YOUTUBE}/comments/comments.csv", COMMENTS_CSV)
    _write(takeout, f"{YOUTUBE}/channels/channel.csv", "Channel ID,Channel Title\nUC1,Серф\n")
    before = _tree(takeout)

    data = _fill(cli, "--takeout", str(takeout))

    later = f"{metadata}/videos(1).csv"
    assert data["disagreements"] == [
        {
            "video_id": "volna",
            "field": "title",
            "kept": "Волна",
            "other": "Волна старая",
            "source": later,
        },
        {
            "video_id": "volna",
            "field": "description",
            "kept": "",
            "other": "Старое описание",
            "source": later,
        },
        {"video_id": "volna", "field": "tags", "kept": [], "other": ["волна"], "source": later},
        {
            "video_id": "veter",
            "field": "title",
            "kept": "Ветер",
            "other": "Ветер утром",
            "source": f"{metadata}/video texts.csv",
        },
    ]
    assert data["unread"] == []
    assert data["filled"] == []
    assert _tree(takeout) == before


def test_takeout_audio_language_fills_an_empty_one_and_reports_another(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    for youtube_id, title in (("aaaaaaaaaa1", "Первый серф"), ("aaaaaaaaaa3", "Ветер")):
        del connected.add_video(CHANNEL, youtube_id, title=title).snippet["defaultAudioLanguage"]
    _imported(cli, connected, ("aaaaaaaaaa2", "Волна"))
    takeout = tmp_path / "Takeout"
    rows = [
        ("aaaaaaaaaa1", "ru", "Первый серф"),
        ("aaaaaaaaaa2", "en", "Волна"),
        ("aaaaaaaaaa3", "Russian", "Ветер"),
    ]
    _write(
        takeout,
        f"{YOUTUBE}/video metadata/videos.csv",
        "Video ID,Video Audio Language,Video Title (Original)\n"
        + "".join(f"{youtube_id},{language},{title}\n" for youtube_id, language, title in rows),
    )

    data = _fill(cli, "--takeout", str(takeout))

    source = f"{YOUTUBE}/video metadata/videos.csv"
    assert data["filled"] == [
        {"video_id": "pervyy-serf", "field": "default_audio_language", "source": source}
    ]
    assert cli.read_manifest("pervyy-serf")["default_audio_language"] == "ru"
    assert data["disagreements"] == [
        {
            "video_id": "volna",
            "field": "default_audio_language",
            "kept": "ru",
            "other": "en",
            "source": source,
        }
    ]
    assert cli.read_manifest("volna")["default_audio_language"] == "ru"
    assert data["unread"] == [
        {"source": source, "problem": "Video Audio Language Russian is not a language code"}
    ]
    assert cli.read_manifest("veter")["default_audio_language"] is None


def test_a_takeout_without_video_metadata_is_reported_not_guessed(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _imported(cli, connected, ("aaaaaaaaaa1", "Первый серф"))
    takeout = tmp_path / "Takeout"
    _write(takeout, f"{YOUTUBE}/channels/channel.csv", "Channel ID,Channel Title\nUC1,Серф\n")
    _write(takeout, f"{YOUTUBE}/playlists/Серфинг-videos.csv", PLAYLIST_CSV)

    data = _fill(cli, "--takeout", str(takeout))

    assert data["unread"] == [
        {
            "source": str(takeout),
            "problem": f"holds no {YOUTUBE}/video metadata/videos*.csv with a Video ID column",
        }
    ]


def test_video_metadata_tables_without_a_video_id_column_or_unknown_are_reported(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _imported(cli, connected, ("aaaaaaaaaa1", "Первый серф"), ("aaaaaaaaaa2", "Волна"))
    takeout = tmp_path / "Takeout"
    metadata = f"{YOUTUBE}/video metadata"
    _write(takeout, f"{metadata}/videos.csv", TAKEOUT_CSV)
    _write(takeout, f"{metadata}/videos(1).csv", "Clip,Place\nx,Бали\n")
    _write(takeout, f"{metadata}/video texts.csv", "")
    _write(takeout, f"{metadata}/video ideas.csv", "Video ID\naaaaaaaaaa1\n")

    data = _fill(cli, "--takeout", str(takeout))

    assert data["unread"] == [
        {"source": f"{metadata}/video ideas.csv", "problem": "is not a known video metadata table"},
        {
            "source": f"{metadata}/videos(1).csv",
            "problem": "has no Video ID column; its columns: Clip, Place",
        },
        {
            "source": f"{metadata}/video texts.csv",
            "problem": "has no Video ID column; its columns: none",
        },
    ]


def test_a_cover_named_in_old_metadata_on_the_media_drive_fills_in_the_covers(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _imported(cli, connected, ("aaaaaaaaaa1", "Первый серф"), ("aaaaaaaaaa2", "Волна"))
    media = tmp_path / "media"
    _write(media, "finished/серф/receipt.json", {"youtube_id": "aaaaaaaaaa1", "cover": "c.jpg"})
    (media / "finished/серф/c.jpg").write_bytes(b"cover")
    elsewhere = tmp_path / "old"
    _write(elsewhere, "volna.json", {"youtube_id": "aaaaaaaaaa2", "thumbnail": "v.jpg"})
    (elsewhere / "v.jpg").write_bytes(b"cover")

    data = _fill(
        cli,
        "--metadata",
        str(media / "finished"),
        "--metadata",
        str(elsewhere),
        "--media-root",
        str(media),
    )

    manifest = cli.read_manifest("pervyy-serf")
    assert manifest["covers"] == [
        {
            "path": "finished/серф/c.jpg",
            "sha256": "3fa405a8301ace34d11cf44a816080b8f0e49a48fbd048b8aef1543a8c58bdb6",
        }
    ]
    assert manifest["active_cover"] == 0
    assert data["unread"] == [
        {"source": "volna.json", "problem": "cover v.jpg is not on the media drive"}
    ]
    missing = data["lacking"]
    assert isinstance(missing, list)
    assert [item["lacks"] for item in missing] == [
        ["captions", "finished_file"],
        ["cover", "captions", "finished_file"],
    ]
    assert cli("check", "--media-root", str(media)).exit_code == 0


def test_old_metadata_in_odd_shapes_is_used_where_it_can_be_and_reported_where_not(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _imported(cli, connected, ("aaaaaaaaaa1", "Первый серф"), ("aaaaaaaaaa2", "Волна"))
    old = tmp_path / "old"
    _write(old, "a.json", {"youtube_id": "aaaaaaaaaa1", "subtitles": "a.srt", "transcript": "x"})
    _write(old, "a.srt", "титры")
    _write(old, "b.json", {"id": "aaaaaaaaaa2", "captions": [{"lang": "en", "path": "b.vtt"}]})
    _write(old, "b.vtt", "WEBVTT")
    _write(old, "both.json", {"a": "aaaaaaaaaa1", "b": "aaaaaaaaaa2"})
    _write(old, "broken.json", "{")
    _write(old, "numbers.json", "[1]")
    _write(old, "._numbers.json", "\x00 a macOS companion")

    data = _fill(cli, "--metadata", str(old), "--metadata", str(tmp_path / "absent"))

    assert cli.read_manifest("pervyy-serf")["captions"] == [
        {"language": "ru", "file": "captions.ru.srt"}
    ]
    assert cli.read_manifest("volna")["captions"] == [{"language": "en", "file": "captions.en.vtt"}]
    unread = data["unread"]
    assert isinstance(unread, list)
    assert [(item["source"], item["problem"].split(":")[0]) for item in unread] == [
        ("a.json", "cannot read x"),
        ("both.json", "names several uploads"),
        ("broken.json", "is not JSON"),
        ("numbers.json", "holds something other than an object"),
        (str(tmp_path / "absent"), "is not a folder"),
    ]
    assert cli("check").exit_code == 0


def test_rerunning_fill_keeps_what_the_manifest_already_holds(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _imported(cli, connected, ("aaaaaaaaaa1", "Первый серф"))
    old = tmp_path / "old"
    _write(old, "a.json", {"youtube_id": "aaaaaaaaaa1", "old_name": "серф 2019"})
    _fill(cli, "--metadata", str(old))
    manifest = cli.read_manifest("pervyy-serf")
    manifest["old_name"] = "исправлено"
    cli.write_manifest("pervyy-serf", manifest)

    data = _fill(cli, "--metadata", str(old))

    assert data["filled"] == []
    assert cli.read_manifest("pervyy-serf")["old_name"] == "исправлено"


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _media(folder: Path, name: str) -> None:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video " + name.encode())


def test_takeout_videos_named_by_title_are_listed_so_they_are_not_downloaded_again(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _imported(
        cli,
        connected,
        ("aaaaaaaaaa1", "Первый серф"),
        ("aaaaaaaaaa2", 'Серф: день "1"?'),
        ("aaaaaaaaaa3", "Волна"),
        ("aaaaaaaaaa4", "Волна"),
        ("aaaaaaaaaa5", "Без файла"),
    )
    takeout = tmp_path / "Takeout"
    _write(takeout, f"{YOUTUBE}/video metadata/videos.csv", TAKEOUT_CSV)
    videos = takeout / YOUTUBE / "videos"
    # macOS may hand back decomposed names; they still name the same title.
    _media(videos, unicodedata.normalize("NFD", "Первый серф.mp4"))
    _media(videos, "Серф_ день _1__.mp4")
    _media(videos, "Волна.mp4")
    _media(videos, "Волна(1).mp4")
    _media(videos, "5 сентября 2025 г..mp4")
    _media(videos, "._Волна.mp4")
    _media(videos, "Волна.txt")
    _media(takeout / YOUTUBE / "video ideas", "idea.jpg")
    before = _tree(takeout)

    data = _fill(cli, "--takeout", str(takeout))

    missing = data["lacking"]
    assert isinstance(missing, list)
    found = [
        (item["video_id"], item["lacks"], [_nfc(path) for path in item["takeout_files"]])
        for item in missing
    ]
    assert found == [
        ("bez-fayla", ["cover", "captions", "finished_file"], []),
        (
            "pervyy-serf",
            ["cover", "captions", "finished_file"],
            [f"{YOUTUBE}/videos/Первый серф.mp4"],
        ),
        (
            "serf-den-1",
            ["cover", "captions", "finished_file"],
            [f"{YOUTUBE}/videos/Серф_ день _1__.mp4"],
        ),
        (
            "volna",
            ["cover", "captions", "finished_file"],
            [f"{YOUTUBE}/videos/Волна(1).mp4", f"{YOUTUBE}/videos/Волна.mp4"],
        ),
        (
            "volna-2",
            ["cover", "captions", "finished_file"],
            [f"{YOUTUBE}/videos/Волна(1).mp4", f"{YOUTUBE}/videos/Волна.mp4"],
        ),
    ]
    listed = json.loads((cli.repo / LACKING).read_text(encoding="utf-8"))
    assert listed["videos"] == missing
    assert data["filled"] == []
    assert _tree(takeout) == before


def test_takeout_videos_on_the_media_drive_fill_in_the_finished_file_when_unambiguous(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _imported(
        cli,
        connected,
        ("aaaaaaaaaa1", "Первый серф"),
        ("aaaaaaaaaa3", "Волна"),
        ("aaaaaaaaaa4", "Волна"),
    )
    media = tmp_path / "media"
    takeout = media / "Takeout"
    _write(takeout, f"{YOUTUBE}/video metadata/videos.csv", TAKEOUT_CSV)
    videos = takeout / YOUTUBE / "videos"
    videos.mkdir(parents=True)
    (videos / "Первый серф.mp4").write_bytes(b"video")
    _media(videos, "Волна.mp4")
    _media(videos, "Волна(1).mp4")

    data = _fill(cli, "--takeout", str(takeout), "--media-root", str(media))

    source = f"{YOUTUBE}/videos/Первый серф.mp4"
    fill = {"video_id": "pervyy-serf", "field": "finished_file", "source": source}
    assert data["filled"] == [fill]
    assert cli.read_manifest("pervyy-serf")["finished_file"] == {
        "path": f"Takeout/{source}",
        "sha256": "0cab1c9617404faf2b24e221e189ca5945813e14d3f766345b09ca13bbe28ffc",
    }
    missing = data["lacking"]
    assert isinstance(missing, list)
    assert [(item["video_id"], item["lacks"]) for item in missing] == [
        ("pervyy-serf", ["cover", "captions"]),
        ("volna", ["cover", "captions", "finished_file"]),
        ("volna-2", ["cover", "captions", "finished_file"]),
    ]
    assert cli("check", "--media-root", str(media)).exit_code == 0


def test_rerunning_fill_leaves_filled_fields_and_lists_nothing_for_a_complete_video(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _imported(cli, connected, ("aaaaaaaaaa1", "Первый серф"))
    media = tmp_path / "media"
    receipt = {"youtube_id": "aaaaaaaaaa1", "captions": "a.srt", "transcript": "a.txt"}
    _write(media, "old/a.json", receipt | {"cover": "c.jpg"})
    _write(media, "old/a.srt", "титры")
    _write(media, "old/a.txt", "текст")
    (media / "old" / "c.jpg").write_bytes(b"cover")
    options = ("--metadata", str(media / "old"), "--media-root", str(media))
    _fill(cli, *options)
    manifest = cli.read_manifest("pervyy-serf")
    manifest["finished_file"] = manifest["covers"][0]  # type: ignore[index]
    cli.write_manifest("pervyy-serf", manifest)

    data = _fill(cli, *options)

    assert (data["filled"], data["lacking"]) == ([], [])
    assert cli.read_manifest("pervyy-serf") == manifest


def test_fill_without_last_applied_state_fills_and_reports_no_disagreement(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _imported(cli, connected, ("aaaaaaaaaa1", "Первый серф"))
    (cli.video_dir("pervyy-serf") / "last_applied.json").unlink()
    old = tmp_path / "old"
    _write(old, "a.json", {"youtube_id": "aaaaaaaaaa1", "title": "Другое", "captions": "a.srt"})
    _write(old, "a.srt", "титры")

    data = _fill(cli, "--metadata", str(old))

    filled = data["filled"]
    assert isinstance(filled, list)
    assert [item["field"] for item in filled] == ["captions"]
    assert data["disagreements"] == []
    assert not (cli.video_dir("pervyy-serf") / "last_applied.json").exists()


def test_unreadable_captions_and_tables_are_reported(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    _imported(cli, connected, ("aaaaaaaaaa1", "Первый серф"))
    old = tmp_path / "old"
    _write(old, "a.json", {"youtube_id": "aaaaaaaaaa1", "captions": "absent.srt"})
    takeout = tmp_path / "Takeout"
    _write(takeout, f"{YOUTUBE}/video metadata/videos.csv", "Video ID\naaaaaaaaaa1\n")
    table = takeout / YOUTUBE / "video metadata" / "videos(1).csv"
    table.write_bytes(b"Video ID\n\xff\xfe\n")

    data = _fill(cli, "--metadata", str(old), "--takeout", str(takeout))

    unread = data["unread"]
    assert isinstance(unread, list)
    assert [(item["source"], item["problem"].split(":")[0]) for item in unread] == [
        (f"{YOUTUBE}/video metadata/videos(1).csv", "is not CSV"),
        ("a.json", "cannot read absent.srt"),
    ]
    filled = data["filled"]
    assert isinstance(filled, list)
    assert "captions" not in [item["field"] for item in filled]
