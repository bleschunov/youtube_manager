# One JSON manifest per video, in git

Each video gets a folder with its manifest and text files (description, captions, transcript, timeline), and all sources are listed in one shared file. Videos refer to one or more sources or other videos, because the real relationships are many-to-many: some videos join several recordings, some Shorts are cut from a finished video.

The folder name is the permanent video ID: a short Latin transliteration of what the video is about (`pervyy-serf`). Titles change, YouTube IDs do not exist before the upload and change after a re-upload, and Cyrillic file names can be encoded in two ways that macOS, Linux and git may treat as different files.

## Considered Options

- **One manifest per source, clips nested inside**: breaks as soon as a video has two sources or is cut from another video.
- **One manifest for the channel**: several agents work on different videos at once and would keep colliding in it.
- **SQLite**: no readable diffs or review. It may be used later as an index rebuilt from the manifests.
- **One MKV container with attachments**: a single huge file that syncs badly and is a single point of failure.
