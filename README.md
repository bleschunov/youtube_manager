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
videos/<video-id>/manifest.json
videos/<video-id>/description.md   # may hold {{chapters}}, replaced by the chapter list
videos/<video-id>/<captions and transcript files named in the manifest>
```

Manifest fields (every field is required, unknown fields are errors):

- `kind`: `long` or `short`. `titles` and `covers` are variants: up to 3 on a long video, 1 on a Short. `active_title` / `active_cover` index the active variant (`active_cover` is null without covers). A cover is `{path, sha256}`, path relative to the media root. `test`: a Test & Compare run is in progress (long video, 2+ variants).
- `chapters`: `[{start: "MM:SS" or "H:MM:SS", title}]`, at least 3, first at 00:00, each at least 10 s apart.
- `captions`: `[{language, file}]`, one track per language; `transcript_file` is never sent to YouTube.
- `access`: `private`, `unlisted` or `public`; `release_at` (ISO time with zone) is when a `public` video goes out.
- `category_id`, `default_language`, `default_audio_language`, `license` (`youtube`/`creativeCommon`), `embeddable`, `made_for_kids`, `old_name`.
- `upload`: `{youtube_id, uploaded_on}` or null; `previous_uploads`: the same plus `reason`.

YouTube limits checked: title 100 characters, description 5000 characters after chapters are rendered, tags 500 characters counting commas and quotes around tags with spaces; no `<` or `>` in any of them.

## Code layout

- `cli.py`: thin commands; add one by appending a `Command` to `COMMANDS`.
- `store.py`: the manifest store; all writes go through `write_atomically`.
- `manifest.py`: the schema (pydantic, unknown fields forbidden) and its format version.
- `check.py`: validation across files; add a rule to `RULES`, each returns `Problem(video, field, problem)`.
- `description.py`: renders chapters into the description, as YouTube will receive it.
- `transliteration.py`: the fixed table that makes video IDs.

Tests run commands through the `cli` fixture in `tests/conftest.py` against a temporary data repository.
