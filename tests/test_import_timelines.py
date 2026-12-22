import json
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli


@pytest.fixture(autouse=True)
def _no_media_root_in_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YOUTUBE_MANAGER_MEDIA_ROOT", raising=False)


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
    result = cli("import", "--timelines", str(plans), "--frame-rate", "25", *extra, "--json")
    data = result.json()
    assert isinstance(data, dict)
    assert result.exit_code == 0, data
    return data


EDL = """\
TITLE: Первый серф
FCM: NON-DROP FRAME

001  AX       V     C        00:00:10:00 00:00:15:00 00:00:00:00 00:00:05:00
* FROM CLIP NAME: Пляж утро.mov
* SOURCE FILE: sources/Пляж утро.mov

002  AX       AA    C        00:00:00:00 00:00:05:00 00:00:00:00 00:00:05:00
* SOURCE FILE: music/волна.wav
"""


def test_an_edl_plan_becomes_a_timeline_that_passes_check(cli: Cli, plans: Path) -> None:
    video = _old_video(cli, "первый", "серф")
    _write_sources(cli, [{"id": "plyazh-utro", "path": "sources/Пляж утро.mov"}])
    (plans / f"{video}.edl").write_text(EDL, encoding="utf-8")

    data = _convert(cli, plans)

    assert data == {"ok": True, "converted": [video], "kept": [], "unreadable": []}
    manifest = cli.read_manifest(video)
    assert manifest["timeline"] == "timeline.otio"
    assert manifest["origins"] == [{"source": "plyazh-utro"}]
    assert manifest["assets"] == [{"path": "music/волна.wav"}]
    timeline = json.loads((cli.video_dir(video) / "timeline.otio").read_text(encoding="utf-8"))
    assert timeline["OTIO_SCHEMA"] == "Timeline.1"
    tracks = timeline["tracks"]["children"]
    assert [(t["name"], t["kind"]) for t in tracks] == [
        ("V1", "Video"),
        ("A1", "Audio"),
        ("A2", "Audio"),
    ]
    clip = tracks[0]["children"][0]
    assert clip["OTIO_SCHEMA"] == "Clip.2"
    assert clip["name"] == "Пляж утро.mov"
    assert clip["media_references"]["DEFAULT_MEDIA"]["target_url"] == "sources/Пляж утро.mov"
    assert clip["source_range"] == {
        "OTIO_SCHEMA": "TimeRange.1",
        "start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": 250.0, "rate": 25.0},
        "duration": {"OTIO_SCHEMA": "RationalTime.1", "value": 125.0, "rate": 25.0},
    }
    assert cli("check").exit_code == 0


def test_plans_that_cannot_be_read_are_reported_and_keep_no_timeline(cli: Cli, plans: Path) -> None:
    project = _old_video(cli, "проект")
    dissolve = _old_video(cli, "растворение")
    speed = _old_video(cli, "замедление")
    unnamed = _old_video(cli, "без", "имени")
    (plans / f"{project}.prproj").write_bytes(b"\x1f\x8b binary project")
    (plans / f"{dissolve}.edl").write_text(
        "001  AX  V  C        00:00:00:00 00:00:05:00 00:00:00:00 00:00:05:00\n"
        "* SOURCE FILE: sources/a.mov\n"
        "001  AX  V  D    025 00:00:05:00 00:00:07:00 00:00:05:00 00:00:07:00\n"
        "* SOURCE FILE: sources/b.mov\n",
        encoding="utf-8",
    )
    (plans / f"{speed}.edl").write_text(
        "001  AX  V  C        00:00:00:00 00:00:10:00 00:00:00:00 00:00:05:00\n"
        "* SOURCE FILE: sources/a.mov\n",
        encoding="utf-8",
    )
    (plans / f"{unnamed}.edl").write_text(
        "001  AX  V  C        00:00:00:00 00:00:05:00 00:00:00:00 00:00:05:00\n"
        "* FROM CLIP NAME: a.mov\n",
        encoding="utf-8",
    )
    (plans / "net-takogo.edl").write_text(EDL, encoding="utf-8")
    (plans / "._zamedlenie.edl").write_bytes(b"\x00\x05")
    latin1 = _old_video(cli, "кодировка")
    (plans / f"{latin1}.edl").write_bytes("* SOURCE FILE: café.mov".encode("latin-1"))

    data = _convert(cli, plans)

    assert data["converted"] == []
    assert data["unreadable"] == [
        {"plan": "bez-imeni.edl", "problem": "event 001 names no source file"},
        {
            "plan": "kodirovka.edl",
            "problem": "is not UTF-8 text: 'utf-8' codec can't decode byte 0xe9 in position 18: "
            "invalid continuation byte",
        },
        {"plan": "net-takogo.edl", "problem": "there is no video net-takogo"},
        {"plan": "proekt.prproj", "problem": "format '.prproj' cannot be read"},
        {
            "plan": "rastvorenie.edl",
            "problem": "event 001 has transition 'D'; only cuts can be read",
        },
        {"plan": "zamedlenie.edl", "problem": "event 001 changes speed, which cannot be read"},
    ]
    for video in (project, dissolve, speed, unnamed):
        assert cli.read_manifest(video)["timeline"] is None
        assert not (cli.video_dir(video) / "timeline.otio").exists()
    assert cli("check").exit_code == 0


@pytest.mark.parametrize(
    ("plan", "problem"),
    [
        ("", "holds no events"),
        ("FCM: DROP FRAME\n", "line 1 cannot be read: 'FCM: DROP FRAME'"),
        ("M2   AX       050.0                00:00:00:00\n", "line 1 cannot be read"),
        (
            "001  AX  V  C  00:00:00:00 00:00:05:00 00:00:00:00 00:00:05:30\n",
            "event 001 has frame 30, too many for 25 frames a second",
        ),
        (
            "001  AX  V3D  C  00:00:00:00 00:00:05:00 00:00:00:00 00:00:05:00\n",
            "event 001 has channels 'V3D', which cannot be read",
        ),
        (
            (
                "001  AX  V  C  00:00:00:00 00:00:05:00 00:00:00:00 00:00:05:00\n"
                "* SOURCE FILE: a.mov\n"
                "002  AX  V  C  00:00:00:00 00:00:05:00 00:00:04:00 00:00:09:00\n"
                "* SOURCE FILE: b.mov\n"
            ),
            "event 002 overlaps the event before it on track V1",
        ),
        (
            (
                "001  AX  V  C  00:00:00:00 00:00:05:00 00:00:00:00 00:00:05:00\n"
                "* SOURCE FILE: /Volumes/drive/a.mov\n"
            ),
            "uses '/Volumes/drive/a.mov', an absolute path; give the media root it is under",
        ),
    ],
)
def test_an_edl_holding_what_cannot_be_read_is_not_guessed(
    cli: Cli, plans: Path, plan: str, problem: str
) -> None:
    video = _old_video(cli, "серф")
    (plans / f"{video}.EDL").write_text(plan, encoding="utf-8")

    data = _convert(cli, plans)

    assert data["converted"] == []
    unreadable = data["unreadable"]
    assert isinstance(unreadable, list)
    assert [entry["plan"] for entry in unreadable] == ["serf.EDL"]
    assert unreadable[0]["problem"].startswith(problem)


def test_absolute_paths_under_the_media_root_become_media_paths(cli: Cli, plans: Path) -> None:
    video = _old_video(cli, "серф")
    (plans / f"{video}.edl").write_text(
        "001  AX  V  C  00:00:00:00 00:00:05:00 00:00:00:00 00:00:05:00\n"
        "* SOURCE FILE: file:///Volumes/drive/sources/%D0%BF%D0%BB%D1%8F%D0%B6.mov\n"
        "002  AX  V  C  00:00:00:00 00:00:05:00 00:00:05:00 00:00:10:00\n"
        "* SOURCE FILE: /Volumes/other/b.mov\n",
        encoding="utf-8",
    )

    outside = _convert(cli, plans, "--media-root", "/Volumes/drive")
    (plans / f"{video}.edl").write_text(
        "001  AX  V  C  00:00:00:00 00:00:05:00 00:00:00:00 00:00:05:00\n"
        "* SOURCE FILE: file:///Volumes/drive/sources/%D0%BF%D0%BB%D1%8F%D0%B6.mov\n",
        encoding="utf-8",
    )
    inside = _convert(cli, plans, "--media-root", "/Volumes/drive")

    assert outside["unreadable"] == [
        {
            "plan": "serf.edl",
            "problem": "uses '/Volumes/other/b.mov', which is outside the media root "
            "/Volumes/drive",
        }
    ]
    assert inside["converted"] == [video]
    assert cli.read_manifest(video)["assets"] == [{"path": "sources/пляж.mov"}]


def test_black_and_pauses_become_gaps_and_each_file_is_listed_once(cli: Cli, plans: Path) -> None:
    video = _old_video(cli, "серф")
    (plans / f"{video}.edl").write_text(
        "TITLE: серф\n"
        "* a comment before any event\n"
        "001  BL  V  C  00:00:00:00 00:00:01:00 00:00:00:00 00:00:01:00\n"
        "002  AX  B  C  00:00:02:00 00:00:03:00 00:00:01:00 00:00:02:00\n"
        "* SOURCE FILE: a.mov\n"
        "* EFFECT NAME: none\n"
        "003  AX  A2/V  C  00:00:00:00 00:00:01:00 00:00:04:00 00:00:05:00\n"
        "* SOURCE FILE: a.mov\n"
        "004  AX  A  C  00:00:00:00 00:00:01:00 00:00:05:00 00:00:06:00\n"
        "* SOURCE FILE: a.mov\n",
        encoding="utf-8",
    )

    _convert(cli, plans)

    timeline = json.loads((cli.video_dir(video) / "timeline.otio").read_text(encoding="utf-8"))
    tracks = {t["name"]: t["children"] for t in timeline["tracks"]["children"]}
    assert list(tracks) == ["V1", "A1", "A2"]
    shapes = {
        name: [(c["OTIO_SCHEMA"], c["source_range"]["duration"]["value"]) for c in children]
        for name, children in tracks.items()
    }
    assert shapes == {
        "V1": [("Gap.1", 25.0), ("Clip.2", 25.0), ("Gap.1", 50.0), ("Clip.2", 25.0)],
        "A1": [("Gap.1", 25.0), ("Clip.2", 25.0), ("Gap.1", 75.0), ("Clip.2", 25.0)],
        "A2": [("Gap.1", 100.0), ("Clip.2", 25.0)],
    }
    assert tracks["V1"][1]["name"] == "a.mov"
    assert cli.read_manifest(video)["assets"] == [{"path": "a.mov"}]
    assert cli("check").exit_code == 0


def test_rerunning_keeps_timelines_made_earlier(cli: Cli, plans: Path) -> None:
    video = _old_video(cli, "первый", "серф")
    (plans / f"{video}.edl").write_text(EDL, encoding="utf-8")
    _convert(cli, plans)
    first = (cli.video_dir(video) / "timeline.otio").read_text(encoding="utf-8")
    (plans / f"{video}.edl").write_text("garbage", encoding="utf-8")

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
    (plans / f"{video}.edl").write_text(EDL, encoding="utf-8")

    _convert(cli, plans)

    manifest = cli.read_manifest(video)
    assert manifest["origins"] == [{"source": "plyazh-utro"}]
    assert manifest["assets"] == [{"path": "music/волна.wav"}]


def test_converting_needs_the_frame_rate_and_an_existing_folder(
    cli: Cli, plans: Path, tmp_path: Path
) -> None:
    no_rate = cli("import", "--timelines", str(plans), "--json")
    no_folder = cli(
        "import", "--timelines", str(tmp_path / "nowhere"), "--frame-rate", "25", "--json"
    )

    assert no_rate.exit_code == 1
    assert "--frame-rate" in str(no_rate.json())
    assert no_folder.exit_code == 1
    assert "does not exist" in str(no_folder.json())


def test_an_invalid_manifest_or_sources_list_stops_nothing_silently(cli: Cli, plans: Path) -> None:
    video = _old_video(cli, "серф")
    (cli.video_dir(video) / "manifest.json").write_text("{", encoding="utf-8")
    (plans / f"{video}.edl").write_text(EDL, encoding="utf-8")

    broken_manifest = _convert(cli, plans)
    (cli.repo / "sources.json").write_text("{}", encoding="utf-8")
    broken_sources = cli("import", "--timelines", str(plans), "--frame-rate", "25", "--json")

    assert broken_manifest["unreadable"] == [
        {
            "plan": "serf.edl",
            "problem": "the manifest of serf is invalid; run `youtube-manager check`",
        }
    ]
    assert broken_sources.exit_code == 1
