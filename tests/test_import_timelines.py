import json
from typing import TYPE_CHECKING
from urllib.parse import quote

import pytest

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli


@pytest.fixture
def plans(tmp_path: Path) -> Path:
    path = tmp_path / "plans"
    path.mkdir()
    return path


def _old_video(cli: Cli, *words: str) -> str:
    """A video made before manifests: marked as having no timeline, as import writes it."""
    data = cli("new", *words, "--json").json()
    assert isinstance(data, dict)
    video = str(data["video_id"])
    manifest = cli.read_manifest(video)
    manifest["timeline"] = None
    manifest["default_audio_language"] = "ru"
    manifest["upload"] = {"youtube_id": f"{video:x<11.11}", "uploaded_on": "2020-01-01"}
    cli.write_manifest(video, manifest)
    (cli.video_dir(video) / "timeline.otio").unlink()
    return video


def _write_sources(cli: Cli, sources: list[dict[str, str]]) -> None:
    (cli.repo / "sources.json").write_text(
        json.dumps({"format_version": 1, "sources": sources}, ensure_ascii=False),
        encoding="utf-8",
    )


def _convert(cli: Cli, plans: Path, *extra: str) -> dict[str, object]:
    result = cli("import", "--timelines", str(plans), *extra, "--json")
    data = result.json()
    assert isinstance(data, dict)
    assert result.exit_code == 0, data
    return data


def _time(value: float, rate: float = 25.0) -> dict[str, object]:
    return {"OTIO_SCHEMA": "RationalTime.1", "value": value, "rate": rate}


def _range(start: float, duration: float, rate: float = 25.0) -> dict[str, object]:
    return {
        "OTIO_SCHEMA": "TimeRange.1",
        "start_time": _time(start, rate),
        "duration": _time(duration, rate),
    }


def _file(target_url: str) -> dict[str, object]:
    return {
        "OTIO_SCHEMA": "ExternalReference.1",
        "metadata": {},
        "name": "",
        "available_range": None,
        "target_url": target_url,
    }


def _clip(name: str, reference: dict[str, object]) -> dict[str, object]:
    return {
        "OTIO_SCHEMA": "Clip.2",
        "metadata": {},
        "name": name,
        "source_range": _range(0, 125),
        "effects": [],
        "markers": [],
        "enabled": True,
        "media_references": {"DEFAULT_MEDIA": reference},
        "active_media_reference_key": "DEFAULT_MEDIA",
    }


def _track(kind: str, *children: dict[str, object]) -> dict[str, object]:
    return {
        "OTIO_SCHEMA": "Track.1",
        "metadata": {},
        "name": kind[0] + "1",
        "source_range": None,
        "effects": [],
        "markers": [],
        "enabled": True,
        "kind": kind,
        "children": list(children),
    }


def _timeline(*tracks: dict[str, object], schema: str = "Timeline.1") -> dict[str, object]:
    return {
        "OTIO_SCHEMA": schema,
        "metadata": {},
        "name": "Первый серф",
        "global_start_time": _time(90000, 25),
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "metadata": {},
            "name": "tracks",
            "source_range": None,
            "effects": [],
            "markers": [],
            "enabled": True,
            "children": list(tracks),
        },
    }


def _write_plan(plans: Path, name: str, document: object) -> None:
    (plans / name).write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")


def _stored_timeline(cli: Cli, video: str) -> dict[str, object]:
    stored: dict[str, object] = json.loads(
        (cli.video_dir(video) / "timeline.otio").read_text(encoding="utf-8")
    )
    return stored


def test_an_otio_plan_becomes_the_timeline_and_passes_check(cli: Cli, plans: Path) -> None:
    video = _old_video(cli, "первый", "серф")
    _write_sources(cli, [{"id": "plyazh-utro", "path": "sources/Пляж утро.mov"}])
    plan = _timeline(
        _track("Video", _clip("Пляж утро", _file("sources/Пляж утро.mov"))),
        _track("Audio", _clip("волна", _file("music/волна.wav"))),
    )
    _write_plan(plans, f"{video}.otio", plan)

    data = _convert(cli, plans)

    assert data == {"ok": True, "converted": [video], "kept": [], "unreadable": []}
    manifest = cli.read_manifest(video)
    assert manifest["timeline"] == "timeline.otio"
    assert manifest["origins"] == [{"source": "plyazh-utro"}]
    assert manifest["assets"] == [{"path": "music/волна.wav"}]
    assert _stored_timeline(cli, video) == plan
    assert cli("check").exit_code == 0


@pytest.mark.parametrize(
    ("document", "problem"),
    [
        ("{", "is not valid JSON"),
        ("[]", "is not an OpenTimelineIO timeline"),
        (
            json.dumps({"OTIO_SCHEMA": "SerializableCollection.1", "children": []}),
            "is not an OpenTimelineIO timeline: its schema is 'SerializableCollection.1'",
        ),
        (
            json.dumps({"OTIO_SCHEMA": "Timeline.1", "name": "x", "tracks": None}),
            "has no tracks stack",
        ),
        (
            json.dumps(_timeline(_track("Video", {"OTIO_SCHEMA": "Clip.2", "name": "c"}))),
            "clip 'c' has no media reference 'DEFAULT_MEDIA'",
        ),
    ],
)
def test_a_plan_that_is_not_an_otio_timeline_is_unreadable(
    cli: Cli, plans: Path, document: str, problem: str
) -> None:
    video = _old_video(cli, "серф")
    (plans / f"{video}.otio").write_text(document, encoding="utf-8")

    data = _convert(cli, plans)

    assert data["converted"] == []
    unreadable = data["unreadable"]
    assert isinstance(unreadable, list)
    assert [entry["plan"] for entry in unreadable] == ["serf.otio"]
    assert unreadable[0]["problem"].startswith(problem)
    assert cli.read_manifest(video)["timeline"] is None
    assert not (cli.video_dir(video) / "timeline.otio").exists()


def test_everything_else_an_otio_timeline_may_hold_is_kept(cli: Cli, plans: Path) -> None:
    video = _old_video(cli, "серф")
    marker = {
        "OTIO_SCHEMA": "Marker.2",
        "name": "волна",
        "marked_range": _range(10, 0),
        "color": "RED",
        "comment": "",
    }
    effect = {"OTIO_SCHEMA": "LinearTimeWarp.1", "effect_name": "", "time_scalar": 2.0}
    slowed = _clip("медленно", _file("b.mov"))
    slowed["effects"] = [effect]
    slowed["markers"] = [marker]
    legacy: dict[str, object] = {
        "OTIO_SCHEMA": "Clip.1",
        "name": "старый",
        "media_reference": _file("c.mov"),
    }
    bars = _clip("bars", {"OTIO_SCHEMA": "GeneratorReference.1", "generator_kind": "SMPTEBars"})
    nested: dict[str, object] = {
        "OTIO_SCHEMA": "Stack.1",
        "name": "вложенный",
        "children": [_track("Video", _clip("глубоко", _file("d.mov")))],
    }
    plan = _timeline(
        _track(
            "Video",
            _clip("a", _file("a.mov")),
            {"OTIO_SCHEMA": "Transition.1", "transition_type": "SMPTE_Dissolve"},
            slowed,
            {"OTIO_SCHEMA": "Gap.1", "name": "", "source_range": _range(0, 25)},
            legacy,
            bars,
            nested,
            {"OTIO_SCHEMA": "Track.2", "kind": "Video", "children": []},
        ),
        schema="Timeline.2",
    )
    _write_plan(plans, f"{video}.otio", plan)

    data = _convert(cli, plans)

    assert data["converted"] == [video]
    assert _stored_timeline(cli, video) == plan
    assert cli.read_manifest(video)["assets"] == [
        {"path": "a.mov"},
        {"path": "b.mov"},
        {"path": "c.mov"},
        {"path": "d.mov"},
    ]
    assert cli("check").exit_code == 0


def test_absolute_references_under_the_media_root_become_media_paths(cli: Cli, plans: Path) -> None:
    video = _old_video(cli, "серф")
    _write_sources(cli, [{"id": "plyazh", "path": "sources/пляж утро.mov"}])
    url = "file:///Volumes/drive/sources/%D0%BF%D0%BB%D1%8F%D0%B6%20%D1%83%D1%82%D1%80%D0%BE.mov"
    plan = _timeline(
        _track(
            "Video",
            _clip("пляж", _file(url)),
            _clip("волна", _file("/Volumes/drive/music/волна.wav")),
            _clip("ветер", _file("music/%D0%B2%D0%B5%D1%82%D0%B5%D1%80.wav")),
        )
    )
    _write_plan(plans, f"{video}.otio", plan)

    data = _convert(cli, plans, "--media-root", "/Volumes/drive")

    assert data["converted"] == [video]
    manifest = cli.read_manifest(video)
    assert manifest["origins"] == [{"source": "plyazh"}]
    assert manifest["assets"] == [{"path": "music/волна.wav"}, {"path": "music/ветер.wav"}]
    track = _stored_timeline(cli, video)["tracks"]["children"][0]  # type: ignore[index]
    urls = [c["media_references"]["DEFAULT_MEDIA"]["target_url"] for c in track["children"]]
    assert urls == [
        "sources/пляж утро.mov",
        "music/волна.wav",
        "music/%D0%B2%D0%B5%D1%82%D0%B5%D1%80.wav",
    ]
    assert cli("check").exit_code == 0


@pytest.mark.parametrize(
    ("reference", "media_root", "problem"),
    [
        (
            _file("/Volumes/other/a.mov"),
            "/Volumes/drive",
            (
                "clip 'c' uses '/Volumes/other/a.mov', which is outside the media root "
                "/Volumes/drive; move the files under it, point the plan at them and rerun"
            ),
        ),
        (
            _file("file:///Volumes/drive/a.mov"),
            None,
            (
                "clip 'c' uses 'file:///Volumes/drive/a.mov', an absolute path; "
                "give the media root it is under"
            ),
        ),
        (
            _file("https://example.com/a.mov"),
            "/Volumes/drive",
            "clip 'c' uses 'https://example.com/a.mov', which is not a file",
        ),
        (
            {"OTIO_SCHEMA": "MissingReference.1", "name": "a.mov"},
            "/Volumes/drive",
            "clip 'c' has a missing media reference",
        ),
        (
            {"OTIO_SCHEMA": "ImageSequenceReference.1", "target_url_base": "kadry/"},
            "/Volumes/drive",
            "clip 'c' uses an image sequence, which cannot be listed as one file",
        ),
        (
            {"OTIO_SCHEMA": "StreamReference.1"},
            "/Volumes/drive",
            "clip 'c' has an unknown media reference 'StreamReference.1'",
        ),
        (
            {"OTIO_SCHEMA": "ExternalReference.1", "target_url": ""},
            "/Volumes/drive",
            "clip 'c' has no target_url",
        ),
    ],
)
def test_a_reference_that_names_no_file_under_the_root_is_unreadable(
    cli: Cli, plans: Path, reference: dict[str, object], media_root: str | None, problem: str
) -> None:
    video = _old_video(cli, "серф")
    plan = _timeline(_track("Video", _clip("ok", _file("a.mov")), _clip("c", reference)))
    _write_plan(plans, f"{video}.otio", plan)

    root = () if media_root is None else ("--media-root", media_root)
    data = _convert(cli, plans, *root)

    assert data["unreadable"] == [{"plan": "serf.otio", "problem": problem}]
    assert cli.read_manifest(video)["timeline"] is None
    assert cli.read_manifest(video)["assets"] == []
    assert not (cli.video_dir(video) / "timeline.otio").exists()


def _drive_url(path: str) -> str:
    return "file:///Volumes/DRIVE/" + quote(path)


def _real_shape(*music: str) -> dict[str, object]:
    """Shaped like the channel's real plans: 30 fps, file:// URLs, generators, markers, gaps."""
    marker = {"OTIO_SCHEMA": "Marker.2", "name": "", "marked_range": _range(30, 0, 30.0)}
    clips: list[dict[str, object]] = []
    for index in range(3):
        clip = _clip(f"кадр {index}", _file(_drive_url(f"photos_and_videos/пляж {index}.mov")))
        clip["source_range"] = _range(0, 90, 30.0)
        clip["markers"] = [marker]
        clips += [clip, {"OTIO_SCHEMA": "Gap.1", "source_range": _range(0, 30, 30.0)}]
    title = _clip("титр", {"OTIO_SCHEMA": "GeneratorReference.1", "generator_kind": "Solid"})
    audio = [_clip("музыка", _file(url)) for url in music]
    return _timeline(*[_track("Video", *clips, title)] * 6, _track("Audio", *audio))


def test_a_plan_with_a_file_outside_the_root_is_converted_once_it_points_under_it(
    cli: Cli, plans: Path
) -> None:
    video = _old_video(cli, "серф")
    outside = "file:///Users/someone/code/music/%D0%B2%D0%BE%D0%BB%D0%BD%D0%B0.wav"
    elsewhere = "file:///Users/someone/Desktop/ветер.wav"
    _write_plan(plans, f"{video}.otio", _real_shape(outside, elsewhere))

    first = _convert(cli, plans, "--media-root", "/Volumes/DRIVE")
    _write_plan(plans, f"{video}.otio", _real_shape(_drive_url("music/волна.wav")))
    second = _convert(cli, plans, "--media-root", "/Volumes/DRIVE")

    assert first["unreadable"] == [
        {
            "plan": "serf.otio",
            "problem": "clip 'музыка' uses '/Users/someone/code/music/волна.wav', which is "
            "outside the media root /Volumes/DRIVE; clip 'музыка' uses "
            "'/Users/someone/Desktop/ветер.wav', which is outside the media root "
            "/Volumes/DRIVE; move the files under it, point the plan at them and rerun",
        }
    ]
    assert second["converted"] == [video]
    assert cli.read_manifest(video)["assets"] == [
        {"path": "photos_and_videos/пляж 0.mov"},
        {"path": "photos_and_videos/пляж 1.mov"},
        {"path": "photos_and_videos/пляж 2.mov"},
        {"path": "music/волна.wav"},
    ]
    assert cli("check").exit_code == 0


def test_a_reference_to_an_origin_videos_finished_file_makes_it_an_origin(
    cli: Cli, plans: Path
) -> None:
    long = _old_video(cli, "первый", "серф")
    manifest = cli.read_manifest(long)
    manifest["finished_file"] = {"path": "finished/Первый серф.mp4", "sha256": "0" * 64}
    cli.write_manifest(long, manifest)
    short = _old_video(cli, "шортс")
    url = "file:///Volumes/drive/finished/" + quote("Первый серф.mp4")
    _write_plan(plans, f"{short}.otio", _timeline(_track("Video", _clip("серф", _file(url)))))

    data = _convert(cli, plans, "--media-root", "/Volumes/drive")

    assert data["converted"] == [short]
    assert cli.read_manifest(short)["origins"] == [{"video": long}]
    assert cli.read_manifest(short)["assets"] == []
    assert cli("check").exit_code == 0


def test_bundles_other_formats_and_strays_are_reported(cli: Cli, plans: Path) -> None:
    zipped = _old_video(cli, "архив")
    folder = _old_video(cli, "папка")
    project = _old_video(cli, "проект")
    latin1 = _old_video(cli, "кодировка")
    (plans / f"{zipped}.otioz").write_bytes(b"PK\x03\x04")
    (plans / f"{folder}.otiod").mkdir()
    (plans / f"{project}.edl").write_text("TITLE: x\n", encoding="utf-8")
    (plans / f"{latin1}.otio").write_bytes('{"name": "café"}'.encode("latin-1"))
    _write_plan(plans, "net-takogo.otio", _timeline())
    (plans / "._arkhiv.otio").write_bytes(b"\x00\x05")
    (plans / "notes").mkdir()

    data = _convert(cli, plans)

    assert data["converted"] == []
    assert data["unreadable"] == [
        {
            "plan": "arkhiv.otioz",
            "problem": "is an OpenTimelineIO bundle, which cannot be read; "
            "export a plain .otio with the media on the drive",
        },
        {
            "plan": "kodirovka.otio",
            "problem": "is not UTF-8 text: 'utf-8' codec can't decode byte 0xe9 in position 13: "
            "invalid continuation byte",
        },
        {"plan": "net-takogo.otio", "problem": "there is no video net-takogo"},
        {
            "plan": "papka.otiod",
            "problem": "is an OpenTimelineIO bundle, which cannot be read; "
            "export a plain .otio with the media on the drive",
        },
        {"plan": "proekt.edl", "problem": "format '.edl' cannot be read; only .otio can"},
    ]
    for video in (zipped, folder, project, latin1):
        assert cli.read_manifest(video)["timeline"] is None
    assert cli("check").exit_code == 0


def test_rerunning_keeps_timelines_made_earlier(cli: Cli, plans: Path) -> None:
    video = _old_video(cli, "первый", "серф")
    _write_plan(plans, f"{video}.otio", _timeline(_track("Video", _clip("a", _file("a.mov")))))
    _convert(cli, plans)
    first = (cli.video_dir(video) / "timeline.otio").read_text(encoding="utf-8")
    (plans / f"{video}.otio").write_text("garbage", encoding="utf-8")

    data = _convert(cli, plans)

    assert data == {"ok": True, "converted": [], "kept": [video], "unreadable": []}
    assert (cli.video_dir(video) / "timeline.otio").read_text(encoding="utf-8") == first


def test_files_already_listed_are_not_listed_again(cli: Cli, plans: Path) -> None:
    video = _old_video(cli, "первый", "серф")
    _write_sources(cli, [{"id": "plyazh-utro", "path": "sources/Пляж утро.mov"}])
    manifest = cli.read_manifest(video)
    manifest["origins"] = [{"source": "plyazh-utro"}]
    manifest["assets"] = [{"path": "music/волна.wav"}]
    cli.write_manifest(video, manifest)
    plan = _timeline(
        _track("Video", _clip("a", _file("sources/Пляж утро.mov"))),
        _track("Audio", _clip("b", _file("music/волна.wav")), _clip("c", _file("music/волна.wav"))),
    )
    _write_plan(plans, f"{video}.otio", plan)

    _convert(cli, plans)

    manifest = cli.read_manifest(video)
    assert manifest["origins"] == [{"source": "plyazh-utro"}]
    assert manifest["assets"] == [{"path": "music/волна.wav"}]


def test_importing_timelines_needs_an_existing_folder(cli: Cli, tmp_path: Path) -> None:
    result = cli("import", "--timelines", str(tmp_path / "nowhere"), "--json")

    assert result.exit_code == 1
    assert "does not exist" in str(result.json())


def test_an_invalid_manifest_or_sources_list_stops_nothing_silently(cli: Cli, plans: Path) -> None:
    video = _old_video(cli, "серф")
    (cli.video_dir(video) / "manifest.json").write_text("{", encoding="utf-8")
    _write_plan(plans, f"{video}.otio", _timeline())

    broken_manifest = _convert(cli, plans)
    (cli.repo / "sources.json").write_text("{}", encoding="utf-8")
    broken_sources = cli("import", "--timelines", str(plans), "--json")

    assert broken_manifest["unreadable"] == [
        {
            "plan": "serf.otio",
            "problem": "the manifest of serf is invalid; run `youtube-manager check`",
        }
    ]
    assert broken_sources.exit_code == 1
