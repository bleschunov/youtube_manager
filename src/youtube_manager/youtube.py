"""The YouTube adapter: the only code that talks to YouTube.

Get a `YouTube` through `connect`, which verifies the channel before anything else is sent.
"""

import json
import secrets
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import batched
from typing import TYPE_CHECKING, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from youtube_manager import oauth
from youtube_manager.errors import UserError
from youtube_manager.managed import ObservableFields

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from youtube_manager.credentials import Credentials

API = "https://www.googleapis.com/youtube/v3"
# Requests that carry a file, such as a cover, go to the upload endpoint.
UPLOAD_API = "https://www.googleapis.com/upload/youtube/v3"
# The most IDs videos.list takes, and the largest page playlistItems.list returns.
PAGE_SIZE = 50
VIDEO_PARTS = "snippet,status,contentDetails"
# Status properties the tool does not manage; an update sends them back as YouTube holds them,
# because a status sent without them resets them.
UNMANAGED_STATUS = ("publicStatsViewable", "containsSyntheticMedia")
# A resumable upload sends the file in chunks of this size, a multiple of 256 KiB.
UPLOAD_CHUNK = 32 * 256 * 1024
# Seconds to wait before each retry of an upload that made no progress; then it gives up.
UPLOAD_RETRY_DELAYS = (1, 2, 4, 8, 16, 32, 64)
# Answers after which an upload is retried: YouTube is briefly unable to take it.
RETRIABLE_STATUS = frozenset({500, 502, 503, 504})
# The answer to a chunk of an unfinished upload.
RESUME_INCOMPLETE = 308


@dataclass(frozen=True)
class ChannelInfo:
    """What YouTube reports about the channel the credentials act on."""

    channel_id: str
    title: str
    uploads_playlist: str


@dataclass(frozen=True)
class ObservedVideo:
    """What YouTube reports about one upload."""

    youtube_id: str
    fields: ObservableFields
    duration: timedelta
    published_on: date
    # Why YouTube will not show the upload, such as `rejected: duplicate`; None while it may.
    problem: str | None = None


class _ApiModel(BaseModel):
    # Only what the tool reads is declared; YouTube may add properties at any time.
    model_config = ConfigDict(alias_generator=to_camel, frozen=True)


class _Snippet(_ApiModel):
    title: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    category_id: str
    default_language: str | None = None
    default_audio_language: str | None = None
    published_at: datetime


class _Status(_ApiModel):
    privacy_status: Literal["private", "unlisted", "public"]
    publish_at: datetime | None = None
    license: Literal["youtube", "creativeCommon"]
    embeddable: bool
    made_for_kids: bool
    self_declared_made_for_kids: bool | None = None
    upload_status: str | None = None
    failure_reason: str | None = None
    rejection_reason: str | None = None

    def problem(self) -> str | None:
        """Return why YouTube rejected the upload or failed to process it, if it did."""
        if self.upload_status == "rejected":
            return f"rejected: {self.rejection_reason}"
        if self.upload_status == "failed":
            return f"failed: {self.failure_reason}"
        return None


class _ContentDetails(_ApiModel):
    duration: timedelta


class _Video(_ApiModel):
    id: str
    snippet: _Snippet
    status: _Status
    content_details: _ContentDetails

    def observed(self) -> ObservedVideo:
        snippet, status = self.snippet, self.status
        made_for_kids = status.self_declared_made_for_kids
        fields = ObservableFields(
            title=snippet.title,
            description=snippet.description,
            tags=snippet.tags,
            category_id=snippet.category_id,
            default_language=snippet.default_language,
            default_audio_language=snippet.default_audio_language,
            # A private video with a release time is scheduled to go public then.
            access="public" if status.publish_at else status.privacy_status,
            release_at=status.publish_at,
            license=status.license,
            embeddable=status.embeddable,
            made_for_kids=status.made_for_kids if made_for_kids is None else made_for_kids,
        )
        return ObservedVideo(
            self.id,
            fields,
            self.content_details.duration,
            snippet.published_at.date(),
            status.problem(),
        )


class _VideoList(_ApiModel):
    items: list[_Video]


class _StatusOnly(_ApiModel):
    status: dict[str, object]


class _StatusList(_ApiModel):
    items: list[_StatusOnly]


@dataclass(frozen=True)
class CaptionTrack:
    """A captions track of an upload."""

    caption_id: str
    language: str


class _CaptionSnippet(_ApiModel):
    language: str
    track_kind: str


class _Caption(_ApiModel):
    id: str
    snippet: _CaptionSnippet


class _CaptionList(_ApiModel):
    items: list[_Caption]


class _PlaylistItemDetails(_ApiModel):
    video_id: str


class _PlaylistItem(_ApiModel):
    content_details: _PlaylistItemDetails


class _PlaylistPage(_ApiModel):
    items: list[_PlaylistItem]
    next_page_token: str | None = None


class YouTubeError(UserError):
    """YouTube refused a request; `reason` is YouTube's, such as `quotaExceeded`."""

    def __init__(self, message: str, reason: str | None = None) -> None:
        """Keep the message and YouTube's reason."""
        super().__init__(message)
        self.reason = reason


class UploadSessionExpiredError(YouTubeError):
    """YouTube no longer knows a resumable upload session; the upload starts over."""


class YouTube:
    """An authorized session with one channel."""

    def __init__(
        self,
        http: httpx.Client,
        access_token: str,
        sleep: Callable[[float], object] = time.sleep,
        refresh: Callable[[], str] | None = None,
    ) -> None:
        """Wrap an HTTP client and an access token.

        `sleep` waits between upload retries; `refresh` returns a fresh access token, asked for
        once when YouTube answers 401 because the token expired, as during a long upload.
        """
        self._http = http
        self._access_token = access_token
        self._sleep = sleep
        self._refresh = refresh

    def channel(self) -> ChannelInfo:
        """Return the channel the credentials act on."""
        data = self._get("channels", part="id,snippet,contentDetails", mine="true")
        items = data.get("items")
        if not isinstance(items, list) or not items:
            msg = "the Google account has no YouTube channel"
            raise YouTubeError(msg)
        item = items[0]
        uploads = item["contentDetails"]["relatedPlaylists"]["uploads"]
        return ChannelInfo(item["id"], item["snippet"]["title"], uploads)

    def upload_ids(self) -> list[str]:
        """Return the YouTube IDs of every upload of the channel, newest first."""
        playlist = self.channel().uploads_playlist
        ids: list[str] = []
        page_token = ""
        while True:
            params = {"part": "contentDetails", "playlistId": playlist}
            params["maxResults"] = str(PAGE_SIZE)
            if page_token:
                params["pageToken"] = page_token
            page = self._get_as(_PlaylistPage, "playlistItems", **params)
            ids += [item.content_details.video_id for item in page.items]
            if not page.next_page_token:
                return ids
            page_token = page.next_page_token

    def videos(self, youtube_ids: list[str]) -> list[ObservedVideo]:
        """Return what YouTube reports about the given uploads; unknown IDs are left out."""
        observed: list[ObservedVideo] = []
        for batch in batched(youtube_ids, PAGE_SIZE, strict=False):
            found = self._get_as(_VideoList, "videos", part=VIDEO_PARTS, id=",".join(batch))
            observed += [video.observed() for video in found.items]
        return observed

    def update(self, youtube_id: str, fields: ObservableFields, now: datetime) -> None:
        """Make YouTube hold the given fields for an upload (videos.update, 50 units).

        A public video with a release time still ahead is sent as private with that time, so
        YouTube publishes it then. YouTube replaces each part whole, so the complete snippet and
        status are always sent, with the status properties the tool does not manage read first
        (videos.list, 1 unit).
        """
        found = self._get_as(_StatusList, "videos", part="status", id=youtube_id)
        # An upload YouTube no longer has is left to videos.update to refuse.
        current = found.items[0].status if found.items else {}
        status = _status(fields, now) | {k: current[k] for k in UNMANAGED_STATUS if k in current}
        body = {"id": youtube_id, "snippet": _snippet(fields), "status": status}
        response = self._request(
            "PUT", f"{API}/videos", params={"part": "snippet,status"}, body=body
        )
        if response.is_error:
            raise _error(response)

    def set_thumbnail(self, youtube_id: str, content: bytes, media_type: str) -> None:
        """Make an image the upload's cover (thumbnails.set, 50 units)."""
        response = self._request(
            "POST",
            f"{UPLOAD_API}/thumbnails/set",
            params={"videoId": youtube_id, "uploadType": "media"},
            content=content,
            headers={"Content-Type": media_type},
        )
        if response.is_error:
            raise _error(response)

    def start_upload(
        self, fields: ObservableFields, size: int, media_type: str, now: datetime
    ) -> str:
        """Start a resumable upload of a new video (videos.insert) and return its session URI.

        The video gets the given fields; the session URI is where its bytes go.
        """
        body = {"snippet": _snippet(fields), "status": _status(fields, now)}
        response = self._request(
            "POST",
            f"{UPLOAD_API}/videos",
            params={"uploadType": "resumable", "part": "snippet,status"},
            body=body,
            headers={"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": media_type},
        )
        if response.is_error:
            raise _error(response)
        return response.headers["Location"]

    def upload_progress(self, session_uri: str, size: int) -> int | str:
        """Return how many bytes of an upload YouTube has, or the YouTube ID once it is done.

        Raises `UploadSessionExpiredError` when YouTube no longer knows the session.
        """
        return self._retrying(session_uri, size, None, None)

    def send_upload(
        self, session_uri: str, size: int, read: Callable[[int, int], bytes], offset: int
    ) -> str:
        """Send an upload's bytes from offset on and return the YouTube ID of the new video.

        `read(offset, length)` returns part of the file. After a network failure or a brief
        refusal, it asks YouTube how much arrived and goes on from there, waiting longer after
        each try that made no progress until it gives up.
        """
        result = self._retrying(session_uri, size, read, offset)
        if isinstance(result, int):  # pragma: no cover - sending goes on until the end
            msg = "the upload ended before the file was sent"
            raise YouTubeError(msg)
        return result

    def _retrying(
        self,
        session_uri: str,
        size: int,
        read: Callable[[int, int], bytes] | None,
        offset: int | None,
    ) -> int | str:
        delays = iter(UPLOAD_RETRY_DELAYS)
        # The most bytes YouTube is known to have; the delays start again only past it.
        furthest = -1 if offset is None else offset
        while True:
            try:
                result = self._upload_step(session_uri, size, read, offset)
            except (httpx.TransportError, _Retriable) as error:
                self._wait(delays, str(error))
                offset = None
                continue
            if isinstance(result, str) or read is None:
                return result
            if result > furthest:
                furthest, delays = result, iter(UPLOAD_RETRY_DELAYS)
            elif offset is not None:
                # YouTube answered a chunk without taking it.
                self._wait(delays, "YouTube took none of the bytes sent")
            offset = result

    def _wait(self, delays: Iterator[float], cause: str) -> None:
        """Wait the next retry delay, or give up when none is left."""
        delay = next(delays, None)
        if delay is None:
            msg = f"the upload was interrupted ({cause}); apply again to resume it"
            raise YouTubeError(msg)
        self._sleep(delay)

    def _upload_step(
        self,
        session_uri: str,
        size: int,
        read: Callable[[int, int], bytes] | None,
        offset: int | None,
    ) -> int | str:
        """Send one chunk from offset, or ask for the progress when offset is None."""
        if offset is None or read is None:
            content, span = b"", "*"
        else:
            content = read(offset, min(UPLOAD_CHUNK, size - offset))
            span = f"{offset}-{offset + len(content) - 1}"
        response = self._request(
            "PUT",
            session_uri,
            content=content,
            headers={"Content-Range": f"bytes {span}/{size}"},
        )
        if response.status_code == RESUME_INCOMPLETE:
            received = response.headers.get("Range")
            return 0 if received is None else int(received.rpartition("-")[2]) + 1
        if response.status_code == httpx.codes.NOT_FOUND:
            msg = "YouTube no longer knows the upload session"
            raise UploadSessionExpiredError(msg)
        if response.status_code in RETRIABLE_STATUS:
            raise _Retriable(response.status_code)
        if response.is_error:
            raise _error(response)
        video_id: str = response.json()["id"]
        return video_id

    def caption_tracks(self, youtube_id: str) -> list[CaptionTrack]:
        """Return the upload's standard captions tracks (captions.list, 50 units).

        Automatic (ASR) and forced tracks are not the tool's and are left out.
        """
        found = self._get_as(_CaptionList, "captions", part="snippet", videoId=youtube_id)
        return [
            CaptionTrack(item.id, item.snippet.language)
            for item in found.items
            if item.snippet.track_kind.lower() == "standard"
        ]

    def insert_captions(self, youtube_id: str, language: str, content: bytes) -> str:
        """Add a captions track to an upload and return its ID (captions.insert, 400 units)."""
        snippet = {"videoId": youtube_id, "language": language, "name": "", "isDraft": False}
        sent = self._send_file("POST", "captions", {"snippet": snippet}, content)
        return _Caption.model_validate(sent).id

    def update_captions(self, caption_id: str, content: bytes) -> None:
        """Replace the file of a captions track (captions.update, 450 units)."""
        metadata: dict[str, object] = {"id": caption_id, "snippet": {"isDraft": False}}
        self._send_file("PUT", "captions", metadata, content)

    def delete_captions(self, caption_id: str) -> None:
        """Delete a captions track (captions.delete, 50 units)."""
        response = self._request("DELETE", f"{API}/captions", params={"id": caption_id})
        if response.is_error:
            raise _error(response)

    def _send_file(
        self, method: str, resource: str, metadata: dict[str, object], content: bytes
    ) -> dict[str, object]:
        boundary = f"youtube-manager-{secrets.token_hex(8)}"
        body = b"".join(
            [
                f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode(),
                json.dumps(metadata).encode(),
                f"\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n".encode(),
                content,
                f"\r\n--{boundary}--\r\n".encode(),
            ]
        )
        response = self._request(
            method,
            f"{UPLOAD_API}/{resource}",
            params={"part": "snippet", "uploadType": "multipart"},
            content=body,
            headers={"Content-Type": f"multipart/related; boundary={boundary}"},
        )
        if response.is_error:
            raise _error(response)
        data: dict[str, object] = response.json()
        return data

    def _request(  # noqa: PLR0913 - the parts of an HTTP request
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        body: object = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """Send an authorized request; on 401 refresh the access token and send it once more."""
        request = self._http.build_request(
            method, url, params=params, json=body, content=content, headers=headers
        )
        response = self._send(request)
        if response.status_code == httpx.codes.UNAUTHORIZED and self._refresh is not None:
            self._access_token = self._refresh()
            response = self._send(request)
        return response

    def _send(self, request: httpx.Request) -> httpx.Response:
        request.headers["Authorization"] = f"Bearer {self._access_token}"
        return self._http.send(request)

    def _get_as[M: BaseModel](self, model: type[M], resource: str, **params: str) -> M:
        return model.model_validate(self._get(resource, **params))

    def _get(self, resource: str, **params: str) -> dict[str, object]:
        response = self._request("GET", f"{API}/{resource}", params=params)
        if response.is_error:
            raise _error(response)
        data: dict[str, object] = response.json()
        return data


class _Retriable(Exception):  # noqa: N818 - a signal, not an error
    """YouTube briefly could not take an upload's bytes."""

    def __init__(self, status: int) -> None:
        super().__init__(f"YouTube answered {status}")


def _snippet(fields: ObservableFields) -> dict[str, object]:
    snippet: dict[str, object] = {
        "title": fields.title,
        "description": fields.description,
        "tags": fields.tags,
        "categoryId": fields.category_id,
    }
    if fields.default_language is not None:
        snippet["defaultLanguage"] = fields.default_language
    if fields.default_audio_language is not None:
        snippet["defaultAudioLanguage"] = fields.default_audio_language
    return snippet


def _status(fields: ObservableFields, now: datetime) -> dict[str, object]:
    status: dict[str, object] = {"privacyStatus": fields.access}
    if fields.access == "public" and fields.release_at is not None and fields.release_at > now:
        status = {"privacyStatus": "private", "publishAt": fields.release_at.isoformat()}
    return status | {
        "license": fields.license,
        "embeddable": fields.embeddable,
        "selfDeclaredMadeForKids": fields.made_for_kids,
    }


def connect(
    http: httpx.Client,
    credentials: Credentials,
    channel_id: str,
    sleep: Callable[[float], object] = time.sleep,
) -> YouTube:
    """Return a session with the configured channel, refusing any other."""

    def refresh() -> str:
        return oauth.refresh(credentials.client, http, credentials.refresh_token)

    youtube = YouTube(http, refresh(), sleep, refresh)
    verify(youtube, channel_id)
    return youtube


def verify(youtube: YouTube, channel_id: str) -> ChannelInfo:
    """Return the connected channel, refusing if it is not the configured one."""
    channel = youtube.channel()
    if channel.channel_id != channel_id:
        msg = (
            f"connected to channel {channel.channel_id} ({channel.title}), "
            f"but the repository is for channel {channel_id}"
        )
        raise UserError(msg)
    return channel


def _error(response: httpx.Response) -> YouTubeError:
    try:
        error = response.json()["error"]
        reason = error["errors"][0]["reason"]
        message = error["message"]
    except ValueError, KeyError, IndexError, TypeError:
        return YouTubeError(f"YouTube answered {response.status_code}")
    return YouTubeError(f"YouTube answered {response.status_code} {reason}: {message}", reason)
