---
name: youtube-manager
description: Runs the youtube-manager CLI over a channel's data repository of video manifests: check, import, plan, apply, uploads and drift. Use when the user wants to change a video's title, description, cover, captions or release on YouTube, upload or re-upload a video, import a channel into manifests, or settle edits made in YouTube Studio.
---

# youtube-manager

Every video of the channel is described by a manifest in a private git repository (the data repository): `videos/<video-id>/manifest.json` plus its description and captions files. The manifest is the source of truth; YouTube is brought in step with it, much like Terraform: `check` validates, `plan` shows what would change, `apply` carries out a saved plan. Media (finished files, covers) lives on a drive outside git, named by `--media-root` or `$YOUTUBE_MANAGER_MEDIA_ROOT`.

Run every command from the data repository or pass `--repo PATH`. Look up flags with `youtube-manager <command> --help`; the tool's README has the full behaviour.

## Reading results

Pass `--json` to every command and read the JSON on stdout; the text output is for people. Every result has `ok`. Exit codes: 0 success, 1 problems found or request refused (the JSON's `error` or `errors` says why), 2 usage error.

## Approval

These rules decide when the channel changes. Follow them on every run.

- **`plan` changes nothing.** Run `plan`, `check` and `status` whenever useful.
- **Existing uploads are approved by merging the pull request.** Change manifests on a branch and open a PR; CI posts the plan on it and applies after merge. Run `apply` locally for existing uploads (covers need the media drive) only with a plan made from the merged main branch.
- **New uploads and re-uploads need an explicit "yes" from the channel manager in chat, to this plan.** Show the plan's `uploads` (video, finished file, title, access, release date, and `replaces` for a re-upload), ask, and wait. Only after a clear yes run `apply PLAN --yes`. A yes covers the plan it was given for: any new plan is asked about again. Without a yes, `apply` refuses the uploads; `--video ID` applies other videos alone.
- **Videos are kept forever.** The tool has no way to delete a video, and a re-upload keeps the old upload on YouTube as history. Leave deletion of videos to the channel manager in Studio, whatever the request. Captions are different: a captions track removed from the manifest is removed from YouTube by the next apply, so point such a change out in the plan.
- **Secrets stay hidden.** `login` opens the browser for the channel manager; tokens live in the keyring or CI secrets. Ask for no token and print none.
- **One channel.** `channel.json` names the only channel the tool works with, and commands refuse any other. On a channel refusal, stop and tell the channel manager.

## Changing an existing video

1. Edit the manifest (`titles`/`active_title`, `covers`/`active_cover`, `access`, `release_at`, …) or its description and captions files.
2. `youtube-manager check --json` until `ok` is true; `plan` refuses while check finds errors.
3. `youtube-manager plan --json` and show the changes. A change marked `attention: true` makes a video public or moves its release date: point it out.
4. Open the PR. The merge is the approval.

## Uploading

A video without an upload but with a `finished_file` (path and checksum on the drive) is a new upload. Create one with `youtube-manager new Первый серф --title "Мой первый серф" --json`, then fill in its manifest and `finished_file`.

```sh
youtube-manager check --media-root /Volumes/drive --json
youtube-manager plan --out plan.json --json
# show plan.uploads, ask the channel manager, wait for "yes"
youtube-manager apply plan.json --yes --media-root /Volumes/drive --json
```

A video that already has an upload is uploaded again only on purpose: `youtube-manager plan --reupload VIDEO_ID --reason "recut the start" --out plan.json --json`, then the same yes and `apply --yes`. An interrupted upload resumes on the next `apply` of a fresh plan; nothing is uploaded twice.

## Drift

`plan` compares three states per field: the manifest, YouTube, and the last applied state. Each change in `plan.videos[].changes` has a `kind`:

- `pending`: the manifest changed; `apply` sends it.
- `drift`: someone changed YouTube (usually in Studio); `apply` leaves it alone.
- `conflict`: both changed differently; `apply` leaves it alone.

Drift and conflicts are settled by the channel manager. Show `old`, `new` (and `observed` for a conflict), ask which value to keep, then:

- keep YouTube's: `youtube-manager resolve VIDEO_ID title --accept --json` writes it into the manifest;
- keep the manifest's: `youtube-manager resolve VIDEO_ID title --restore --json` makes it pending, sent by the next plan and apply under the usual approval.

Leave out the field names to resolve all of a video's drift. Covers and captions never drift: YouTube reports neither.

## Importing a channel

Import runs once, to create manifests from what is already on YouTube and on the drive. Each step is safe to rerun and keeps earlier decisions.

1. `youtube-manager login --client-secrets client_secret.json --channel UC... --json` (the channel manager completes consent in the browser), then `youtube-manager status --json`.
2. `youtube-manager import --json` proposes video IDs in `import/video-ids.json`; the channel manager reviews them.
3. `youtube-manager import --write --json` writes the manifests.
4. `youtube-manager import --match --media-root /Volumes/drive --json` matches finished files; doubtful ones wait for a `decision` in `import/file-matches.json`.
5. `youtube-manager import --fill --takeout ~/Takeout --metadata FOLDER --media-root /Volumes/drive --json` fills what the API lacks and lists the rest in `import/lacking.json`.
6. `youtube-manager import --timelines FOLDER --media-root /Volumes/drive --json` takes in old OpenTimelineIO edit plans (`<video-id>.otio`) as timelines; plans it lists under `unreadable` keep `timeline: null`.

After import, `plan` should be empty; anything it lists is worth showing the channel manager.

## When apply refuses

`apply` refuses a plan when the manifest or YouTube changed since it was made: make a new plan (and ask again for any uploads). Its result is `{ok, applied, failed, not_attempted}`; a spent quota stops it and leaves the rest in `not_attempted` for another day.
