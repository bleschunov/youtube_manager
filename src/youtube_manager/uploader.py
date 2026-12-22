"""Upload a new video from its finished file, without ever uploading it twice.

The session URI of a resumable upload is kept in the video's folder before any byte is sent,
so an interrupted upload resumes where it stopped, even in a later apply. Once YouTube returns
the YouTube ID it is written into the manifest at once, before anything else can fail; if
that answer was lost, asking the saved session for its progress returns it again.
"""

import mimetypes
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from youtube_manager import last_applied, managed, manifest as manifest_schema
from youtube_manager.errors import UserError
from youtube_manager.managed import ObservableFields
from youtube_manager.media import MediaFile, Verdict
from youtube_manager.store import write_json
from youtube_manager.youtube import UploadSessionExpiredError

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from youtube_manager.media import MediaStore
    from youtube_manager.planner import NewUpload
    from youtube_manager.store import Repository
    from youtube_manager.youtube import YouTube

SESSION_FILE = "upload_session.json"


class _Session(BaseModel):
    """A resumable upload under way: where its bytes go and what they make.

    `fields` are what the video was started with; it gets them whatever the manifest says now.
    """

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    format_version: Literal[1] = 1
    session_uri: str
    sha256: str
    size: int
    fields: ObservableFields


def upload(
    repo: Repository, youtube: YouTube, media: MediaStore, new: NewUpload, now: datetime
) -> last_applied.LastApplied:
    """Upload a video and record the upload; return the last applied state it leaves.

    Cover and captions are not part of the upload: the state records none of them.
    """
    resumed = _resume(repo, youtube, media, new)
    if resumed is not None:
        youtube_id, fields = resumed
    else:
        file = new.finished_file
        _verify(media, file.path, file.sha256)
        size = media.size(file.path)
        fields = managed.observable(new.intent)
        session_uri = youtube.start_upload(fields, size, _media_type(file.path), now)
        session = _Session(session_uri=session_uri, sha256=file.sha256, size=size, fields=fields)
        write_json(repo.text_file(new.video_id, SESSION_FILE), session.model_dump(mode="json"))
        youtube_id = youtube.send_upload(session_uri, size, _reader(media, file.path), 0)
    return _record(repo, new, youtube_id, fields, now)


def _resume(
    repo: Repository, youtube: YouTube, media: MediaStore, new: NewUpload
) -> tuple[str, ObservableFields] | None:
    """Finish an upload an earlier apply started; None when there is none to finish.

    Returns the YouTube ID with the fields the upload was started with.
    """
    session = _read_session(repo, new.video_id)
    if session is None:
        return None
    uri, size, path = session.session_uri, session.size, new.finished_file.path
    try:
        progress = youtube.upload_progress(uri, size)
        # A changed file cannot continue the bytes sent before; it starts over.
        if isinstance(progress, int) and session.sha256 == new.finished_file.sha256:
            _verify(media, path, session.sha256)
            progress = youtube.send_upload(uri, size, _reader(media, path), progress)
    except UploadSessionExpiredError:
        return None
    if isinstance(progress, str) and session.sha256 != new.finished_file.sha256:
        msg = (
            f"{new.video_id}: the earlier finished file was uploaded as {progress} before the "
            "file changed; delete that upload in YouTube Studio and remove "
            f"{SESSION_FILE} to upload the new file"
        )
        raise UserError(msg)
    return (progress, session.fields) if isinstance(progress, str) else None


def _verify(media: MediaStore, path: str, sha256: str) -> None:
    absent = media.unavailable()
    if absent is not None:
        msg = f"the finished file cannot be uploaded: {absent}"
        raise UserError(msg)
    verdict = media.verify(MediaFile(path, sha256))
    if verdict is not Verdict.OK:
        msg = f"finished file {path}: {verdict.value}"
        raise UserError(msg)


def _reader(media: MediaStore, path: str) -> Callable[[int, int], bytes]:
    def read(offset: int, length: int) -> bytes:
        return media.read_range(path, offset, length)

    return read


def _record(
    repo: Repository, new: NewUpload, youtube_id: str, sent: ObservableFields, now: datetime
) -> last_applied.LastApplied:
    """Write the upload into the manifest and the fields it was sent with as last applied.

    A re-upload moves the upload it replaces into the previous uploads.
    """
    parsed = manifest_schema.parse(new.video_id, repo.read_manifest_text(new.video_id))
    if isinstance(parsed, list):  # pragma: no cover - the plan's basis was checked first
        msg = f"{new.video_id}: the manifest has problems"
        raise UserError(msg)
    current = manifest_schema.Upload(youtube_id=youtube_id, uploaded_on=now.date())
    history = parsed.previous_uploads
    if new.replaces is not None:
        history = [*history, new.replaces]
    repo.write_manifest(parsed.model_copy(update={"upload": current, "previous_uploads": history}))
    state = last_applied.LastApplied.model_validate(
        sent.model_dump() | {"cover": None, "captions": {}, "youtube_id": youtube_id}
    )
    last_applied.write(repo, new.video_id, state)
    repo.text_file(new.video_id, SESSION_FILE).unlink(missing_ok=True)
    return state


def _read_session(repo: Repository, video_id: str) -> _Session | None:
    path = repo.text_file(video_id, SESSION_FILE)
    if not path.is_file():
        return None
    try:
        return _Session.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as error:
        msg = f"{video_id}: {SESSION_FILE} is invalid; it is written by apply only"
        raise UserError(msg) from error


def _media_type(path: str) -> str:
    return mimetypes.guess_type(path)[0] or "application/octet-stream"
