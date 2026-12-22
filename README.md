# youtube-manager

Describes every video of a YouTube channel in a manifest kept in a private git repository, checks the manifests and keeps the channel in step with them. Terms follow `GLOSSARY.md`; decisions are in `docs/adr/`.

## Install

```sh
brew install bleschunov/tap/youtube-manager   # update: brew upgrade youtube-manager
youtube-manager --version
```

Homebrew always installs the tap's latest release. CI pins a version by installing the release's wheel:

```sh
uv tool install "youtube-manager @ https://github.com/bleschunov/youtube_manager/releases/download/v0.1.0/youtube_manager-0.1.0-py3-none-any.whl"
```

## Releasing

Set `version` in `pyproject.toml` (`uv version 0.2.0`), merge, then push the tag `v0.2.0`. `.github/workflows/release.yml` refuses a tag that differs from the version, runs `make check`, attaches the sdist, the wheel and the formula `youtube-manager.rb` to a GitHub release, pushes the formula to the tap and installs it on a clean macOS runner. `tools/formula.py` writes the formula: the release's sdist by checksum and every runtime dependency in `uv.lock` as a resource built from source (Homebrew installs with `--no-deps`), Linux-only ones under `on_linux`. The build backend is hatchling, which is pure Python, so Homebrew builds the release without compiling a backend; `pydantic-core` needs Rust at build time.

Once, by hand:

- [ ] Create a fine-grained token with contents read and write on `bleschunov/homebrew-tap` only, and save it as the `HOMEBREW_TAP_TOKEN` secret of this repository. Without it the release still works, the tap is not updated and the clean-install job is skipped: copy `youtube-manager.rb` from the release to `Formula/` in the tap.
- [ ] Choose a license; add it to `pyproject.toml` and the formula's template in `tools/formula.py` (`brew audit` asks for one).
- [ ] After the first release, check it on the Mac: `brew install bleschunov/tap/youtube-manager && brew test youtube-manager && brew audit --strict --online youtube-manager`.

## Usage

```sh
youtube-manager new Первый серф --title "Мой первый серф" --repo path/to/data
youtube-manager check --repo path/to/data --media-root /Volumes/drive --json
youtube-manager login --client-secrets client_secret.json --channel UC... --repo path/to/data
youtube-manager status --repo path/to/data
youtube-manager import --repo path/to/data          # propose video IDs in import/video-ids.json
youtube-manager import --write --repo path/to/data  # write manifests for the listed videos
youtube-manager import --match --media-root /Volumes/drive --repo path/to/data  # match files on the drive
youtube-manager import --fill --takeout ~/Takeout --metadata /Volumes/drive/finished --media-root /Volumes/drive --repo path/to/data
youtube-manager import --timelines old-plans --frame-rate 25 --repo path/to/data  # convert old edit plans
youtube-manager plan --repo path/to/data --out plan.json  # what would change; saved for apply
youtube-manager apply plan.json --video pervyy-serf --media-root /Volumes/drive --repo path/to/data  # carry it out
youtube-manager resolve pervyy-serf title --accept --repo path/to/data   # keep a Studio edit
youtube-manager resolve pervyy-serf --restore --repo path/to/data        # undo it via plan and apply
```

`login` opens the browser for Google consent (desktop OAuth client, loopback redirect with PKCE), refuses any channel but the configured one and keeps the refresh token in the system keyring (service `youtube-manager`, entry named by the channel ID). `--channel` records the channel in `channel.json` when none is configured yet. In CI, set `YOUTUBE_MANAGER_CLIENT_ID`, `YOUTUBE_MANAGER_CLIENT_SECRET` and `YOUTUBE_MANAGER_REFRESH_TOKEN` instead; they take precedence over the keyring. Secrets are never printed.

Every command takes `--repo` (default: the current folder) and `--json` (machine-readable output on stdout). Exit codes: 0 success, 1 problems found or request refused, 2 usage error.

`import` only reads from YouTube (playlistItems and videos.list, about one quota unit per 50 videos). Without `--write` it lists every upload, newest first, as `{youtube_id, video_id, kind, title}` in `import/video-ids.json`: the video ID transliterated from the title (suffixed `-2`, `-3` when taken; the older upload gets the plain one) and `short` for uploads up to three minutes. Edit the IDs and kinds there; set `video_id` to null to leave an upload out; the title is only for reading. Rerunning keeps every entry already in the list and adds new uploads. `--write` refuses a list with bad, duplicate or taken IDs, then writes each listed video not imported yet, in batches of 50 so an interrupted run keeps its work; videos imported earlier are kept as they are. Imported videos have `timeline: null`, no covers and no captions yet; their last applied state records none either.

`import --match` does not contact YouTube; it needs the media root (`--media-root` or `$YOUTUBE_MANAGER_MEDIA_ROOT`) and refuses when the drive is absent. It matches video files under `finished/` on the drive to videos without a `finished_file`. A file is a confident match when its name holds the upload's YouTube ID (as in `Title [aaaaaaaaaa1].mp4`) or gives the same transliterated words as the active title, and no other file fits that video; confident matches fill in `finished_file` with path and checksum. Every other file that fits videos (several candidates, several files for one video, or a name with more or fewer words than a title) is doubtful and goes into `import/file-matches.json` as `{path, candidates, decision}`. Set `decision` to a video ID to match, or to `false` for no video, and rerun: decided entries are applied and kept as they are; undecided ones are worked out again. Recordings under `sources/` (video and audio files) that `sources.json` does not list yet are added to it, with IDs transliterated from their path below `sources/` (suffixed `-2`, `-3` when taken). Hidden files, such as macOS `._` companions, are ignored. Every run ends with the missing-pairs report, under `missing` in JSON: `videos_without_file`, `files_without_video` (video files under `finished/` that no manifest records, doubtful ones included), `sources_without_video` (sources no video names as an origin) and `videos_without_source` (videos that lead back to no source, directly or through the videos they were made from), each as `{count, items}`, items sorted.

`plan` only reads from YouTube (videos.list, one unit per 50 uploads) and refuses while `check` finds errors. For every field of every uploaded video it compares intent, last applied and observed state: the manifest differing is `pending` (`old` on YouTube, `new` in the manifest), YouTube differing is `drift` (`old` last applied, `new` on YouTube), both differing in different ways is a `conflict` (`old` last applied, `new` the manifest's, `observed` YouTube's), never applied. Without a last applied state every difference is a conflict. A change that makes a video public or moves its release date has `attention: true` and is marked `!` in the text. A scheduled video that went public at its release date is not drift, though YouTube stops reporting the date. YouTube reports neither the cover nor the captions (reading tracks back costs too much quota), so `cover` (the active cover's checksum) and `captions` (each language's file checksum) are compared with the last applied state only: a change is pending, never drift; a video without covers plans no cover change, as YouTube cannot take a cover away. While `test` is set, title and cover are neither planned nor reported, so a running Test & Compare is never stopped; once it is cleared they are compared again. Uploads YouTube no longer has are listed under `missing`; videos without an upload are left out. `--out` saves the plan (`format_version`, `channel_id`, `videos`, `missing`) as printed under `plan` by `--json`; each planned video keeps its `basis`, the intent, last applied and observed state it was made from, so apply can refuse a plan when the manifest or YouTube changed since.

`apply PLAN` carries out the pending changes of a plan saved by `plan --out`; drift and conflicts are never applied, and nothing can delete a video. It refuses a plan made for another channel, connects only to the configured channel, then gathers the states again and refuses the whole plan if any planned video's `basis` differs (make a new plan). `--video ID` (repeatable) limits it to chosen videos. Each video with pending changes costs one videos.list of its status (1 unit) and one videos.update (50 units) sending the complete snippet (category included) and status built from YouTube's current values with the pending fields replaced; unmanaged status properties (`publicStatsViewable`, `containsSyntheticMedia`) are sent back as read, because an omitted property is reset. A public video whose `release_at` is still ahead is sent as private with `publishAt`; one already past is published at once. A video without `default_audio_language` is not updated, because YouTube sets `en-US` when an update leaves it out. A pending cover is uploaded with thumbnails.set (50 units) from the media drive (`--media-root` or `$YOUTUBE_MANAGER_MEDIA_ROOT`), only when its checksum matches; covers are applied locally only. Pending captions cost a captions.list (50 units), then per changed language a captions.update of YouTube's standard track (450) or a captions.insert (400), and a captions.delete (50) for a language the manifest no longer lists; automatic and forced tracks are left alone. A video's steps run in order (metadata, cover, captions) and stop at the first failure; after each successful step its `last_applied.json` takes the applied values (drift stays drift), so a failed step stays in the next plan and the next plan after success is empty. One failed video does not stop the others; a spent quota (`quotaExceeded`) stops apply and the rest are listed as `not_attempted`. Output: `{ok, applied, failed: [{video_id, error}], not_attempted}`; exit code 1 if anything failed or was not attempted.

`resolve VIDEO_ID [FIELD ...] --accept|--restore` settles drift and conflicts (all of the video's when no field is named) and only reads from YouTube (videos.list). `--accept` writes YouTube's value into the manifest and `last_applied.json`, so the field is in step: the title replaces the active title variant; a description is written into the description file, where the first run of `start title` lines YouTube would show as chapters (at least three, the first at 0:00, each at least 10 s) becomes `{{chapters}}` and the manifest's `chapters`, and a description without one is kept as it is with no chapters. `--restore` records YouTube's value as last applied and leaves the manifest alone, which makes the field a pending change: `plan` and `apply` then send the manifest's value like any other. Cover and captions never drift (YouTube reports neither), so they are always refused. It refuses fields without drift, videos without an upload or last applied state, and uploads YouTube no longer has, and changes nothing then. Output: `{ok, video_id, accepted, restored}`.

`import --timelines FOLDER` does not contact YouTube; it converts old edit plans into timelines (ADR 0005). Each plan in the folder is named by the video ID of the video it made (`pervyy-serf.edl`); hidden files are ignored. `--frame-rate` (required) is the frames a second of the plans' timecodes. Only CMX 3600 edit decision lists (`.edl`) can be read so far, and only what needs no guessing: cuts, black (reel `BL`) and pauses, on channels `V`, `A`, `A2`… `AA`, `B` and combinations such as `A2/V`, each clip naming its file in a `* SOURCE FILE:` comment. Dissolves and wipes, speed changes, drop-frame timecode, overlapping events and any other line make the plan unreadable. File paths are kept as media paths when relative; absolute ones (`file://` URLs too) must lie under `--media-root` (or `$YOUTUBE_MANAGER_MEDIA_ROOT`; the drive need not be connected) and are made relative to it. A converted plan becomes `timeline.otio`, the manifest's `timeline` names it, and every file it uses is listed: as an origin when `sources.json` lists the path, else as an asset, so the result passes `check`. Every plan that is not converted (unknown format, unreadable content, no such video) is listed under `unreadable` with the reason, and its video keeps `timeline: null`. Videos that already have a timeline are kept as they are, so rerunning is safe. Add a format by adding a converter to `edit_plans.CONVERTERS`.

`import --fill` does not contact YouTube and never changes the files it reads. It fills, in imported videos (those with an upload), what the API does not give, from an extracted Takeout folder (`--takeout`) and from folders of old metadata files (`--metadata`, repeatable). Old metadata files are `*.json` holding an object or a list of objects; a record belongs to the upload whose YouTube ID appears in one of its top-level text values (`youtube_id`, a watch URL, ...). From a record it fills `old_name` (`old_name` or `name`), captions (`captions` or `subtitles`: a path, `{language: path}` or `[{language, file}]`; language `ru` when not given), `transcript` and `cover` (or `thumbnail`), paths relative to the record's file. Captions and transcript are copied into the video's folder as `captions.<language>.<ext>` and `transcript.<ext>`; a cover is recorded only when it lies under the media root, with its checksum. Filled covers and captions are recorded in `last_applied.json` as already applied, so the plan after import stays empty. A field is filled only while the manifest leaves it empty, so reruns keep corrections. Takeout is the extracted archive (`--takeout` names the `Takeout` folder; the parts of a split export extract into the same one). Only its `YouTube and YouTube Music/video metadata/*.csv` tables are read (`videos.csv`, `video texts.csv`, `video recordings.csv`); the CSVs in `channels/`, `comments/`, `playlists/` and `subscriptions/` are ignored. Tables are read by column names, as their headers are not settled yet: a table with a known video ID column (see `filling.TAKEOUT_COLUMNS`) gives title, description, tags and, if a column has one, a thumbnail URL; a table without one is listed under `unread` with its columns, so the headers can be added. Takeout holds no captions and no covers of uploaded videos (its JPEGs belong to video ideas), so these always stay in the missing list. Its `videos/` folder holds the uploaded media named by title, not YouTube ID: characters file names cannot hold become `_`, and repeated titles get a counter, `X.mp4`, `X(1).mp4`. A video without a finished file is matched to the files named after any of its titles or YouTube's (compared in Unicode NFC). When exactly one file fits it, fits no other video and lies under the media root, it is recorded as `finished_file` with its checksum; otherwise the fitting files are listed in the missing entry's `takeout_files`, to be copied to the drive and matched with `import --match` instead of downloaded again. Title, description and tags from older files never replace the API's values (as recorded in `last_applied.json`); differences are reported as `disagreements` (`{video_id, field, kept, other, source}`). Files or records that cannot be used are reported under `unread`. What is still missing (`cover`, `captions`, `finished_file`) is listed per video in `import/missing.json` as `{video_id, youtube_id, missing, thumbnail_url, takeout_files}`, with the Takeout thumbnail URL when known, for fetching through the browser.

Media (finished files, covers, rendered audio) stays outside git (ADR 0004). Manifests refer to it by a path relative to the media root plus a SHA-256 checksum. `check` takes the root from `--media-root` or `$YOUTUBE_MANAGER_MEDIA_ROOT`; when neither is set or the folder is not there, media checks are listed under `skipped` instead of failing, so an absent drive is never reported as missing files.

## Data repository layout

```
channel.json                       # format_version, channel_id: the only channel the tool works with
import/video-ids.json              # format_version, videos: the video IDs import proposes
import/file-matches.json           # format_version, files: doubtful finished files and decisions
import/missing.json                # format_version, videos: what each video still lacks, rewritten by import --fill
sources.json                       # format_version, sources: [{id, path}], the shared sources list
videos/<video-id>/manifest.json
videos/<video-id>/description.md   # may hold {{chapters}}, replaced by the chapter list
videos/<video-id>/<captions and transcript files named in the manifest>
videos/<video-id>/timeline.otio    # OpenTimelineIO JSON; "timeline": null marks a video without one
videos/<video-id>/last_applied.json  # written by import and apply, never by hand
```

`last_applied.json` is the last applied state (spec "Three-way comparison"): `format_version`, `youtube_id` and the managed fields in the manifest's terms (`title`, `description` as YouTube holds it with chapters rendered, `tags`, `category_id`, `default_language`, `default_audio_language`, `access`, `release_at`, `license`, `embeddable`, `made_for_kids`, `cover`: the active cover's checksum or null, `captions`: `{language: checksum of the file}`). A private video scheduled to go out is `access: public` with `release_at`, as in the manifest. Intent and last applied state use this shape (`managed.ManagedFields`); observed state lacks `cover` and `captions` (`managed.ObservableFields`), which YouTube does not report and plan takes to be as last applied.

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
- `media.py`: the media store. Code asks the `MediaStore` interface (`unavailable()`, `verify(MediaFile)`, `read(path)`); `open_media_store` returns the local folder store or one for an unconfigured root. Another storage goes behind the same interface.
- `description.py`: renders chapters into the description, as YouTube will receive it.
- `sources.py`: the shared sources list; its problems use `sources.json` as the video.
- `timeline.py`: reads and builds the `.otio` JSON directly (opentimelineio has no Python 3.14 wheels).
- `transliteration.py`: the fixed table that makes video IDs.
- `importer.py`: import: `propose` writes the video ID list, `write` creates manifests and last applied state from it.
- `edit_plans.py`: import's conversion of old edit plans into timelines; converters by file suffix in `CONVERTERS`. `edl.py` reads CMX 3600 edit decision lists.
- `matching.py`: import's matching of finished files on the drive to videos, the doubtful-match list and new sources. It reads the drive only through `MediaStore` (`files(folder)`, `checksum(path)`).
- `filling.py`: import's filling from Takeout and old metadata files, the disagreements with the API and the missing list. It finds media files only through `MediaStore.media_path(file)`.
- `gaps.py`: the missing-pairs report between videos, finished files and sources; read-only.
- `managed.py`: `ManagedFields`, the shape of intent and last applied state, and `ObservableFields`, the part YouTube reports; `intent` works it out from a manifest; `UNOBSERVABLE` names the rest.
- `last_applied.py`: the last applied state of each video (`write`, `read`).
- `planner.py`: the planner, a pure function from `VideoState`s (intent, last applied, observed) to a `Plan`; no I/O. `describe` renders a plan for people.
- `applier.py`: apply: `load` reads a saved plan, `apply` refuses it when stale and updates each video with pending changes, recording last applied state.
- `resolver.py`: resolve drift: accept writes YouTube's value into the manifest and last applied state, restore only into the last applied state so plan and apply send the manifest's value. `description.unrender` turns a description back into its text and chapters.
- `states.py`: `gather` reads the `VideoState` of every uploaded video from the repository and YouTube, for plan and apply.
- `youtube.py`: the YouTube adapter, the only code that talks to YouTube; get a session through `connect`, which verifies the channel first. `upload_ids()` pages through the uploads playlist; `videos(ids)` returns `ObservedVideo`s (fields, duration, upload date) in batches of 50; `update(id, fields, now)` sends the complete snippet and status; `set_thumbnail` uploads a cover; `caption_tracks`, `insert_captions`, `update_captions` and `delete_captions` manage captions tracks (multipart uploads to the upload endpoint). `YouTubeError.reason` carries YouTube's reason, such as `quotaExceeded`.
- `oauth.py`, `credentials.py`, `channel_config.py`: login, the keyring or CI credentials, and the configured channel.
- `tools/formula.py`: not part of the package; writes the Homebrew formula for a release from its sdist and `uv.lock`.

Tests run commands through the `cli` fixture in `tests/conftest.py` against a temporary data repository. YouTube and Google OAuth are replaced at the HTTP boundary by the stateful `FakeYouTube` in `tests/fake_youtube.py` (the `youtube` fixture), handed to `main` as `Services(transport, open_browser)`; the keyring is replaced by an in-memory backend for every test. Grow the fake by adding state and a route in `FakeYouTube._routes`. `add_video` uploads a public, processed video kept as API-shaped `snippet`, `status` and `contentDetails` dicts; edit them to play Studio. videos.list returns only the requested parts, playlistItems pages by `maxResults`/`pageToken`, and `quota_remaining` spends units per call (`QUOTA_COST`) until YouTube's 403 `quotaExceeded`. `modifying_requests()` lists anything but reads and token calls. videos.update (50 units) replaces each sent part whole as YouTube does: `title` and `categoryId` required, omitted `description`/`tags` cleared, `defaultAudioLanguage` reset to `en-US`, `embeddable`/`publicStatsViewable` reset to false and `license` to `youtube`; `publishAt` is taken only for a private video sent as private, and a past one publishes at once. `refuse_update[youtube_id] = reason` makes one video's update fail with a 400, `refuse_captions` the same for its captions. A video's `thumbnail` holds the last cover set; `captions` holds every track by ID (`FakeCaption`). `QUOTA_COST` is keyed by method and the path after `youtube/v3/`, such as `thumbnails/set`.
