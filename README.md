# youtube-manager

Describes every video of a YouTube channel in a manifest kept in a private git repository, checks the manifests and keeps the channel in step with them. Terms follow `GLOSSARY.md`; decisions are in `docs/adr/`.

## Usage

```sh
youtube-manager new Первый серф --title "Мой первый серф" --repo path/to/data
youtube-manager check --repo path/to/data --media-root /Volumes/drive --json
```

Every command takes `--repo` (default: the current folder) and `--json` (machine-readable output on stdout). Exit codes: 0 success, 1 problems found or request refused, 2 usage error.

Media (finished files, covers, rendered audio) stays outside git (ADR 0004). Manifests refer to it by a path relative to the media root plus a SHA-256 checksum. `check` takes the root from `--media-root` or `$YOUTUBE_MANAGER_MEDIA_ROOT`; when neither is set or the folder is not there, media checks are listed under `skipped` instead of failing, so an absent drive is never reported as missing files.

## Data repository layout

```
sources.json                      # format_version, sources: [{id, path}], the shared sources list
videos/<video-id>/manifest.json   # format_version, video_id, title, description_file, tags,
                                  # origins: [{source} | {video}], assets: [{path}], timeline,
                                  # finished_file: {path, sha256} (optional)
videos/<video-id>/description.md
videos/<video-id>/timeline.otio   # OpenTimelineIO JSON; "timeline": null marks a video without one
```

Source and asset paths are media paths. `check` fails when a timeline clip uses a file that is neither an origin source's path nor an asset's path (compared after URL-decoding and Unicode NFC).

## Code layout

- `cli.py`: thin commands; add one by appending a `Command` to `COMMANDS`.
- `store.py`: the manifest store; all writes go through `write_atomically`.
- `manifest.py`: the schema (pydantic, unknown fields forbidden) and its format version.
- `check.py`: validation across files; returns a `Report` of `errors` and `skipped`, each a `Problem(video, field, problem)`.
- `media.py`: the media store. Code asks the `MediaStore` interface (`unavailable()`, `verify(MediaFile)`); `open_media_store` returns the local folder store or one for an unconfigured root. Another storage goes behind the same interface.
- `sources.py`: the shared sources list; its problems use `sources.json` as the video.
- `timeline.py`: reads the `.otio` JSON directly (opentimelineio has no Python 3.14 wheels).
- `transliteration.py`: the fixed table that makes video IDs.

Tests run commands through the `cli` fixture in `tests/conftest.py` against a temporary data repository.
