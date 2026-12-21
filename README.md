# youtube-manager

Describes every video of a YouTube channel in a manifest kept in a private git repository, checks the manifests and keeps the channel in step with them. Terms follow `GLOSSARY.md`; decisions are in `docs/adr/`.

## Usage

```sh
youtube-manager new Первый серф --title "Мой первый серф" --repo path/to/data
youtube-manager check --repo path/to/data --json
```

Every command takes `--repo` (default: the current folder) and `--json` (machine-readable output on stdout). Exit codes: 0 success, 1 problems found or request refused, 2 usage error.

## Data repository layout

```
sources.json                      # format_version, sources: [{id, path}], the shared sources list
videos/<video-id>/manifest.json   # format_version, video_id, title, description_file, tags,
                                  # origins: [{source} | {video}], assets: [{path}], timeline
videos/<video-id>/description.md
videos/<video-id>/timeline.otio   # OpenTimelineIO JSON; "timeline": null marks a video without one
```

Source and asset paths are media paths. `check` fails when a timeline clip uses a file that is neither an origin source's path nor an asset's path (compared after URL-decoding and Unicode NFC).

## Code layout

- `cli.py`: thin commands; add one by appending a `Command` to `COMMANDS`.
- `store.py`: the manifest store; all writes go through `write_atomically`.
- `manifest.py`: the schema (pydantic, unknown fields forbidden) and its format version.
- `check.py`: validation across files; returns `Problem(video, field, problem)`.
- `sources.py`: the shared sources list; its problems use `sources.json` as the video.
- `timeline.py`: reads the `.otio` JSON directly (opentimelineio has no Python 3.14 wheels).
- `transliteration.py`: the fixed table that makes video IDs.

Tests run commands through the `cli` fixture in `tests/conftest.py` against a temporary data repository.
