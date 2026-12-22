import json
import unicodedata
from typing import TYPE_CHECKING
from urllib.parse import quote

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli


def _errors(cli: Cli) -> list[dict[str, str]]:
    result = cli("check", "--json")
    data = result.json()
    assert isinstance(data, dict)
    assert result.exit_code == (1 if data["errors"] else 0)
    errors: list[dict[str, str]] = data["errors"]  # type: ignore[assignment]
    return errors


def _new_video(cli: Cli, *words: str, **changes: object) -> str:
    result = cli("new", *words, "--json")
    data = result.json()
    assert isinstance(data, dict)
    video = str(data["video_id"])
    manifest = cli.read_manifest(video)
    manifest.update(changes)
    cli.write_manifest(video, manifest)
    return video


def _write_sources(cli: Cli, sources: object) -> None:
    (cli.repo / "sources.json").write_text(
        json.dumps({"format_version": 1, "sources": sources}, ensure_ascii=False),
        encoding="utf-8",
    )


def test_a_video_may_join_several_listed_sources(cli: Cli) -> None:
    _write_sources(
        cli,
        [
            {"id": "plyazh-utro", "path": "sources/plyazh-utro.mov"},
            {"id": "plyazh-vecher", "path": "sources/plyazh-vecher.mov"},
        ],
    )
    origins = [{"source": "plyazh-utro"}, {"source": "plyazh-vecher"}]
    _new_video(cli, "первый", "серф", origins=origins)

    assert _errors(cli) == []


def test_check_reports_an_origin_source_missing_from_the_sources_list(cli: Cli) -> None:
    _write_sources(cli, [{"id": "plyazh-utro", "path": "sources/plyazh-utro.mov"}])
    origins = [{"source": "plyazh-utro"}, {"source": "plyazh-noch"}]
    _new_video(cli, "первый", "серф", origins=origins)

    assert _errors(cli) == [
        {
            "video": "pervyy-serf",
            "field": "origins.1.source",
            "problem": "source 'plyazh-noch' is not in sources.json",
        }
    ]


def test_an_origin_source_needs_a_sources_list(cli: Cli) -> None:
    _new_video(cli, "первый", "серф", origins=[{"source": "plyazh-utro"}])

    assert _errors(cli) == [
        {
            "video": "pervyy-serf",
            "field": "origins.0.source",
            "problem": "source 'plyazh-utro' is not in sources.json",
        }
    ]


def test_an_uploaded_video_marked_as_having_no_timeline_passes_check(cli: Cli) -> None:
    upload = {"youtube_id": "aaaaaaaaaa1", "uploaded_on": "2020-01-01"}
    video = _new_video(
        cli, "старый", "серф", timeline=None, upload=upload, default_audio_language="ru"
    )
    (cli.video_dir(video) / "timeline.otio").unlink()

    assert _errors(cli) == []


def test_a_video_must_say_whether_it_has_a_timeline(cli: Cli) -> None:
    video = _new_video(cli, "старый", "серф")
    manifest = cli.read_manifest(video)
    del manifest["timeline"]
    cli.write_manifest(video, manifest)

    assert _errors(cli) == [{"video": "staryy-serf", "field": "timeline", "problem": "is required"}]


def test_check_reports_a_missing_timeline_file(cli: Cli) -> None:
    video = _new_video(cli, "первый", "серф")
    (cli.video_dir(video) / "timeline.otio").unlink()

    assert _errors(cli) == [
        {"video": "pervyy-serf", "field": "timeline", "problem": "file does not exist"}
    ]


def test_a_short_may_be_cut_from_another_video(cli: Cli) -> None:
    _new_video(cli, "первый", "серф")
    _new_video(cli, "шортс", "волна", origins=[{"video": "pervyy-serf"}])

    assert _errors(cli) == []


def test_check_reports_an_origin_video_that_does_not_exist(cli: Cli) -> None:
    _new_video(cli, "шортс", "волна", origins=[{"video": "pervyy-serf"}])

    assert _errors(cli) == [
        {
            "video": "shorts-volna",
            "field": "origins.0.video",
            "problem": "video 'pervyy-serf' does not exist",
        }
    ]


def test_check_reports_a_video_that_is_its_own_origin(cli: Cli) -> None:
    _new_video(cli, "первый", "серф", origins=[{"video": "pervyy-serf"}])

    assert _errors(cli) == [
        {
            "video": "pervyy-serf",
            "field": "origins.0.video",
            "problem": "a video cannot be its own origin",
        }
    ]


def test_check_reports_an_origin_that_names_both_a_source_and_a_video(cli: Cli) -> None:
    _new_video(cli, "первый", "серф")
    _new_video(cli, "шортс", "волна", origins=[{"video": "pervyy-serf", "source": "plyazh"}, {}])

    assert _errors(cli) == [
        {
            "video": "shorts-volna",
            "field": "origins.0",
            "problem": "must name exactly one of source or video",
        },
        {
            "video": "shorts-volna",
            "field": "origins.1",
            "problem": "must name exactly one of source or video",
        },
    ]


def test_check_reports_a_source_listed_twice(cli: Cli) -> None:
    _write_sources(
        cli,
        [
            {"id": "plyazh-utro", "path": "sources/a.mov"},
            {"id": "plyazh-utro", "path": "sources/b.mov"},
        ],
    )

    assert _errors(cli) == [
        {
            "video": "sources.json",
            "field": "sources.1.id",
            "problem": "source 'plyazh-utro' is already listed",
        }
    ]


def test_check_reports_bad_entries_of_the_sources_list(cli: Cli) -> None:
    _write_sources(cli, [{"id": "plyazh-utro"}])

    assert _errors(cli) == [
        {"video": "sources.json", "field": "sources.0.path", "problem": "is required"}
    ]


def test_check_reports_a_sources_list_that_is_not_json(cli: Cli) -> None:
    (cli.repo / "sources.json").write_text("[", encoding="utf-8")

    [error] = _errors(cli)
    assert (error["video"], error["field"]) == ("sources.json", "sources.json")
    assert error["problem"].startswith("is not valid JSON")


def _clip(reference: dict[str, object]) -> dict[str, object]:
    return {
        "OTIO_SCHEMA": "Clip.2",
        "name": "clip",
        "source_range": None,
        "media_references": {"DEFAULT_MEDIA": reference},
        "active_media_reference_key": "DEFAULT_MEDIA",
    }


def _file(target_url: str) -> dict[str, object]:
    return {"OTIO_SCHEMA": "ExternalReference.1", "target_url": target_url}


def _write_timeline(cli: Cli, video: str, *tracks: list[dict[str, object]]) -> None:
    timeline = {
        "OTIO_SCHEMA": "Timeline.1",
        "name": video,
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "children": [
                {"OTIO_SCHEMA": "Track.1", "kind": "Video", "children": children}
                for children in tracks
            ],
        },
    }
    (cli.video_dir(video) / "timeline.otio").write_text(
        json.dumps(timeline, ensure_ascii=False), encoding="utf-8"
    )


def test_check_reports_a_file_the_timeline_uses_but_the_manifest_does_not_list(cli: Cli) -> None:
    _write_sources(cli, [{"id": "plyazh-utro", "path": "sources/plyazh-utro.mov"}])
    video = _new_video(
        cli,
        "первый",
        "серф",
        origins=[{"source": "plyazh-utro"}],
        assets=[{"path": "music/volna.wav"}],
    )
    _write_timeline(
        cli,
        video,
        [_clip(_file("sources/plyazh-utro.mov")), _clip(_file("sources/plyazh-noch.mov"))],
        [_clip(_file("music/volna.wav")), _clip(_file("music/veter.wav"))],
    )

    assert _errors(cli) == [
        {
            "video": "pervyy-serf",
            "field": "timeline",
            "problem": "uses 'music/veter.wav', which the manifest does not list",
        },
        {
            "video": "pervyy-serf",
            "field": "timeline",
            "problem": "uses 'sources/plyazh-noch.mov', which the manifest does not list",
        },
    ]


def test_check_reports_a_timeline_that_is_not_json(cli: Cli) -> None:
    video = _new_video(cli, "первый", "серф")
    (cli.video_dir(video) / "timeline.otio").write_text("{", encoding="utf-8")

    [error] = _errors(cli)
    assert (error["video"], error["field"]) == ("pervyy-serf", "timeline")
    assert error["problem"].startswith("is not valid JSON")


def test_check_reports_a_clip_without_its_active_media_reference(cli: Cli) -> None:
    video = _new_video(cli, "первый", "серф")
    clip = _clip(_file("sources/plyazh-utro.mov"))
    clip["active_media_reference_key"] = "HIGH_RES"
    _write_timeline(cli, video, [clip])

    assert _errors(cli) == [
        {
            "video": "pervyy-serf",
            "field": "timeline",
            "problem": "clip 'clip' has no media reference 'HIGH_RES'",
        }
    ]


def test_check_reads_every_kind_of_media_reference(cli: Cli) -> None:
    video = _new_video(cli, "первый", "серф", assets=[{"path": "music/volna.wav"}])
    legacy_clip: dict[str, object] = {
        "OTIO_SCHEMA": "Clip.1",
        "name": "old",
        "media_reference": _file("titry.mov"),
    }
    frames: dict[str, object] = {
        "OTIO_SCHEMA": "ImageSequenceReference.1",
        "target_url_base": "kadry/",
    }
    _write_timeline(
        cli,
        video,
        [
            legacy_clip,
            _clip(frames),
            _clip({"OTIO_SCHEMA": "MissingReference.1"}),
            _clip({"OTIO_SCHEMA": "GeneratorReference.1", "generator_kind": "SMPTEBars"}),
            {"OTIO_SCHEMA": "Gap.1", "name": "pause"},
            _clip(_file("music/volna.wav")),
        ],
    )

    assert [error["problem"] for error in _errors(cli)] == [
        "uses 'kadry/', which the manifest does not list",
        "uses 'titry.mov', which the manifest does not list",
    ]


def test_check_reports_a_media_reference_it_does_not_know(cli: Cli) -> None:
    video = _new_video(cli, "первый", "серф")
    _write_timeline(cli, video, [_clip({"OTIO_SCHEMA": "StreamReference.1"})])

    assert _errors(cli) == [
        {
            "video": "pervyy-serf",
            "field": "timeline",
            "problem": "clip 'clip' has an unknown media reference 'StreamReference.1'",
        }
    ]


def test_timeline_paths_match_listed_paths_however_they_are_encoded(cli: Cli) -> None:
    _write_sources(cli, [{"id": "plyazh", "path": "sources/пляж.mov"}])
    video = _new_video(
        cli, "первый", "серф", origins=[{"source": "plyazh"}], assets=[{"path": "music/йод.wav"}]
    )
    nfd = unicodedata.normalize("NFD", "music/йод.wav")
    _write_timeline(cli, video, [_clip(_file(quote("sources/пляж.mov"))), _clip(_file(nfd))])

    assert _errors(cli) == []


def test_a_timeline_may_use_the_finished_file_of_an_origin_video(cli: Cli) -> None:
    finished = {"path": "finished/pervyy-serf.mp4", "sha256": "0" * 64}
    _new_video(cli, "первый", "серф", finished_file=finished, default_audio_language="ru")
    short = _new_video(cli, "шортс", "волна", origins=[{"video": "pervyy-serf"}])
    _write_timeline(cli, short, [_clip(_file("finished/pervyy-serf.mp4"))])

    assert _errors(cli) == []


def test_absolute_timeline_references_resolve_against_the_media_root(
    cli: Cli, tmp_path: Path
) -> None:
    drive = tmp_path / "drive"
    drive.mkdir()
    _write_sources(cli, [{"id": "plyazh", "path": "sources/пляж утро.mov"}])
    video = _new_video(cli, "первый", "серф", origins=[{"source": "plyazh"}])
    _write_timeline(
        cli,
        video,
        [
            _clip(_file("file://" + quote(f"{drive.as_posix()}/sources/пляж утро.mov"))),
            _clip(_file("/elsewhere/ветер.wav")),
        ],
    )

    result = cli("check", "--media-root", str(drive), "--json")
    without_root = cli("check", "--json").json()

    assert result.json()["errors"] == [  # type: ignore[call-overload,index]
        {
            "video": "pervyy-serf",
            "field": "timeline",
            "problem": f"clip 'clip' uses '/elsewhere/ветер.wav', which is outside the media "
            f"root {drive}",
        }
    ]
    assert without_root == {
        "ok": True,
        "errors": [],
        "skipped": [
            {
                "video": "pervyy-serf",
                "field": "timeline",
                "problem": "uses absolute paths; give the media root to check them",
            }
        ],
    }
