# youtube-manager

Describes every video of a YouTube channel in a manifest kept in a private git repository, checks the manifests and keeps the channel in step with them. Terms follow `GLOSSARY.md`; decisions are in `docs/adr/`.

## Usage

```sh
youtube-manager new Первый серф --title "Мой первый серф" --repo path/to/data
youtube-manager check --repo path/to/data --json
youtube-manager login --client-secrets client_secret.json --channel UC... --repo path/to/data
youtube-manager status --repo path/to/data
```

`login` opens the browser for Google consent (desktop OAuth client, loopback redirect with PKCE), refuses any channel but the configured one and keeps the refresh token in the system keyring (service `youtube-manager`, entry named by the channel ID). `--channel` records the channel in `channel.json` when none is configured yet. In CI, set `YOUTUBE_MANAGER_CLIENT_ID`, `YOUTUBE_MANAGER_CLIENT_SECRET` and `YOUTUBE_MANAGER_REFRESH_TOKEN` instead; they take precedence over the keyring. Secrets are never printed.

Every command takes `--repo` (default: the current folder) and `--json` (machine-readable output on stdout). Exit codes: 0 success, 1 problems found or request refused, 2 usage error.

## Data repository layout

```
channel.json                      # format_version, channel_id: the only channel the tool works with
videos/<video-id>/manifest.json   # format_version, video_id, title, description_file, tags
videos/<video-id>/description.md
```

## Code layout

- `cli.py`: thin commands; add one by appending a `Command` to `COMMANDS`.
- `store.py`: the manifest store; all writes go through `write_atomically`.
- `manifest.py`: the schema (pydantic, unknown fields forbidden) and its format version.
- `check.py`: validation across files; returns `Problem(video, field, problem)`.
- `transliteration.py`: the fixed table that makes video IDs.
- `youtube.py`: the YouTube adapter, the only code that talks to YouTube; get a session through `connect`, which verifies the channel first.
- `oauth.py`, `credentials.py`, `channel_config.py`: login, the keyring or CI credentials, and the configured channel.

Tests run commands through the `cli` fixture in `tests/conftest.py` against a temporary data repository. YouTube and Google OAuth are replaced at the HTTP boundary by the stateful `FakeYouTube` in `tests/fake_youtube.py` (the `youtube` fixture), handed to `main` as `Services(transport, open_browser)`; the keyring is replaced by an in-memory backend for every test. Grow the fake by adding state and a route in `FakeYouTube._routes`.
