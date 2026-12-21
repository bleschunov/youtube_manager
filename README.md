# youtube-manager

Describes every video of a YouTube channel in a manifest kept in a private git repository, checks the manifests and keeps the channel in step with them. Terms follow `GLOSSARY.md`; decisions are in `docs/adr/`.

## Usage

```sh
youtube-manager new Первый серф --title "Мой первый серф" --repo path/to/data
youtube-manager check --repo path/to/data --media-root /Volumes/drive --json
youtube-manager login --client-secrets client_secret.json --channel UC... --repo path/to/data
youtube-manager status --repo path/to/data
```

`login` opens the browser for Google consent (desktop OAuth client, loopback redirect with PKCE), refuses any channel but the configured one and keeps the refresh token in the system keyring (service `youtube-manager`, entry named by the channel ID). `--channel` records the channel in `channel.json` when none is configured yet. In CI, set `YOUTUBE_MANAGER_CLIENT_ID`, `YOUTUBE_MANAGER_CLIENT_SECRET` and `YOUTUBE_MANAGER_REFRESH_TOKEN` instead; they take precedence over the keyring. Secrets are never printed.

Every command takes `--repo` (default: the current folder) and `--json` (machine-readable output on stdout). Exit codes: 0 success, 1 problems found or request refused, 2 usage error.

Media (finished files, covers, rendered audio) stays outside git (ADR 0004). Manifests refer to it by a path relative to the media root plus a SHA-256 checksum. `check` takes the root from `--media-root` or `$YOUTUBE_MANAGER_MEDIA_ROOT`; when neither is set or the folder is not there, media checks are listed under `skipped` instead of failing, so an absent drive is never reported as missing files.

## Data repository layout

```
channel.json                       # format_version, channel_id: the only channel the tool works with
sources.json                       # format_version, sources: [{id, path}], the shared sources list
videos/<video-id>/manifest.json
videos/<video-id>/description.md   # may hold {{chapters}}, replaced by the chapter list
videos/<video-id>/<captions and transcript files named in the manifest>
videos/<video-id>/timeline.otio    # OpenTimelineIO JSON; "timeline": null marks a video without one
```

Manifest fields (all required except `finished_file`; unknown fields are errors):

- `kind`: `long` or `short`. `titles` and `covers` are variants: up to 3 on a long video, 1 on a Short. `active_title` / `active_cover` index the active variant (`active_cover` is null without covers). A cover is `{path, sha256}`, path relative to the media root. `test`: a Test & Compare run is in progress (long video, 2+ variants).
- `chapters`: `[{start: "MM:SS" or "H:MM:SS", title}]`, at least 3, first at 00:00, each at least 10 s apart.
- `captions`: `[{language, file}]`, one track per language; `transcript_file` is never sent to YouTube.
- `access`: `private`, `unlisted` or `public`; `release_at` (ISO time with zone) is when a `public` video goes out.
- `category_id`, `default_language`, `default_audio_language`, `license` (`youtube`/`creativeCommon`), `embeddable`, `made_for_kids`, `old_name`.
- `finished_file`: `{path, sha256}` on the media drive, optional.
- `upload`: `{youtube_id, uploaded_on}` or null; `previous_uploads`: the same plus `reason`.
- `origins`: `[{source} | {video}]`, a source id from `sources.json` or another video; `assets`: `[{path}]`; `timeline`: the `.otio` file name or null.

Source and asset paths are media paths. `check` fails when a timeline clip uses a file that is neither an origin source's path nor an asset's path (compared after URL-decoding and Unicode NFC).

YouTube limits checked: title 100 characters, description 5000 characters after chapters are rendered, tags 500 characters counting commas and quotes around tags with spaces; no `<` or `>` in any of them.

## Code layout

- `cli.py`: thin commands; add one by appending a `Command` to `COMMANDS`.
- `store.py`: the manifest store; all writes go through `write_atomically`.
- `manifest.py`: the schema (pydantic, unknown fields forbidden) and its format version.
- `check.py`: validation across files; returns a `Report` of `errors` and `skipped`, each a `Problem(video, field, problem)`; add a manifest rule to `RULES`.
- `media.py`: the media store. Code asks the `MediaStore` interface (`unavailable()`, `verify(MediaFile)`); `open_media_store` returns the local folder store or one for an unconfigured root. Another storage goes behind the same interface.
- `description.py`: renders chapters into the description, as YouTube will receive it.
- `sources.py`: the shared sources list; its problems use `sources.json` as the video.
- `timeline.py`: reads the `.otio` JSON directly (opentimelineio has no Python 3.14 wheels).
- `transliteration.py`: the fixed table that makes video IDs.
- `youtube.py`: the YouTube adapter, the only code that talks to YouTube; get a session through `connect`, which verifies the channel first.
- `oauth.py`, `credentials.py`, `channel_config.py`: login, the keyring or CI credentials, and the configured channel.

Tests run commands through the `cli` fixture in `tests/conftest.py` against a temporary data repository. YouTube and Google OAuth are replaced at the HTTP boundary by the stateful `FakeYouTube` in `tests/fake_youtube.py` (the `youtube` fixture), handed to `main` as `Services(transport, open_browser)`; the keyring is replaced by an in-memory backend for every test. Grow the fake by adding state and a route in `FakeYouTube._routes`.
