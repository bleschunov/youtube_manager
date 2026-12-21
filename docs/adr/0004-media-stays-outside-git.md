# Media stays outside git, so CI applies only text

Sources, finished videos, covers and rendered audio live on an external drive; manifests refer to them by path and checksum. Small text originals, such as a music script or a MIDI file, stay in git.

CI cannot see the drive, so it applies text changes and reports what is out of step, while uploads and cover changes are applied locally. Covers would be small enough for git, but were deliberately kept with the rest of the media. An object storage reachable from CI may lift this limit later.
