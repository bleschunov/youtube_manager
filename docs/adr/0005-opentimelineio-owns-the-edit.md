# OpenTimelineIO owns the edit

The exact edit of a video (which stretches of which files, in what order) is stored only as an OpenTimelineIO file next to its manifest, instead of in/out fields of our own: real edits have dozens of cuts from many files. The manifest keeps a short list of origins and assets, and a check fails if the timeline uses anything the list lacks.

New videos must have a timeline. Videos made before this system get one only where their old edit plan is machine-readable; the rest are explicitly marked as having none.
