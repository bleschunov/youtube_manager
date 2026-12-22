# YouTube Manager

Describes everything a YouTube channel is made of (footage, finished videos, texts, covers) in manifests, and keeps the channel in step with them.

## Language

### Content

**Source**:
A raw recording that finished videos are made from.
_Avoid_: Original, raw, footage

**Video**:
A finished piece made for the channel, whether a long video or a Short. It stays the same video when it is re-edited or uploaded again.
_Avoid_: Clip, derivative, ролик

**Video ID**:
The permanent name of a video: a few transliterated words about its content. It does not change when the title, the file or the upload changes.
_Avoid_: Slug, number, YouTube ID (that belongs to an upload)

**Origin**:
A source or another video that a video was made from. A video can have several.
_Avoid_: Parent

**Asset**:
Anything other than origins that went into a video, such as music or graphics. Every asset a video uses is listed.
_Avoid_: Attachment, extra

**Timeline**:
The edit of a video: which stretches of which origins and assets it is assembled from, and in what order.
_Avoid_: Project, edit plan (that is the older export a timeline is made from)

**Edit plan**:
An edit of a video made before timelines, exported by a video editor as an OpenTimelineIO file. Import checks it and takes it in as the video's timeline; the exported file is never kept as the edit itself.
_Avoid_: Timeline, project

**Transcript**:
The full text of what is said in a video, kept for future edits and never sent to YouTube.
_Avoid_: Captions, subtitles

**Captions**:
The timed text track shown to viewers on YouTube.
_Avoid_: Subtitles, transcript

### Publishing

**Manifest**:
The description of one video: its origins, assets, texts, covers and uploads.
_Avoid_: Metadata file, config

**Upload**:
One appearance of a video on YouTube, with its own YouTube ID. A video has at most one current upload; the ones it replaced remain as history.
_Avoid_: Publication, post

**Variant**:
One of up to three titles or covers prepared for a long video. A Short has one of each.
_Avoid_: Option, version

**Active variant**:
The variant meant to be on YouTube now.
_Avoid_: Winner, current

**Test**:
A YouTube Test & Compare run between variants. While it runs, the video's title and cover are left alone.
_Avoid_: Experiment

### Keeping in step

**Intent**:
What the manifest says a video should look like on YouTube: texts, cover, access, release date.
_Avoid_: Desired state, config

**Observed state**:
What YouTube reports about an upload. For its ID, processing status and release it is the only authority.
_Avoid_: Actual state, remote

**Last applied state**:
What the tool last knew YouTube to hold for a video, recorded by import and apply. Comparing intent and observed state with it tells a pending change from drift.
_Avoid_: Snapshot, cache, lock file

**Drift**:
A difference between intent and observed state caused by a change made on YouTube rather than in the manifest.
_Avoid_: Desync

**Conflict**:
A field changed both in the manifest and on YouTube since the last applied state, to different values. It is reported alongside drift and never applied automatically; the channel manager settles it.
_Avoid_: Drift (that is a change on YouTube alone), clash

**Plan**:
The list of changes that would bring YouTube in line with intent, shown before anything is changed.
_Avoid_: Diff, preview

**Apply**:
Carrying out an approved plan on YouTube.
_Avoid_: Deploy, push, sync

**Import**:
The one-time creation of manifests from what is already on YouTube and on disk.
_Avoid_: Sync, backfill
