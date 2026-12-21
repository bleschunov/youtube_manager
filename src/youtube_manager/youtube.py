"""The YouTube adapter: the only code that talks to YouTube.

Get a `YouTube` through `connect`, which verifies the channel before anything else is sent.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import batched
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from youtube_manager import oauth
from youtube_manager.errors import UserError
from youtube_manager.managed import ManagedFields

if TYPE_CHECKING:
    import httpx

    from youtube_manager.credentials import Credentials

API = "https://www.googleapis.com/youtube/v3"
# The most IDs videos.list takes, and the largest page playlistItems.list returns.
PAGE_SIZE = 50
VIDEO_PARTS = "snippet,status,contentDetails"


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
    fields: ManagedFields
    duration: timedelta
    published_on: date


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
        fields = ManagedFields(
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
            self.id, fields, self.content_details.duration, snippet.published_at.date()
        )


class _VideoList(_ApiModel):
    items: list[_Video]


class _PlaylistItemDetails(_ApiModel):
    video_id: str


class _PlaylistItem(_ApiModel):
    content_details: _PlaylistItemDetails


class _PlaylistPage(_ApiModel):
    items: list[_PlaylistItem]
    next_page_token: str | None = None


class YouTubeError(UserError):
    """YouTube refused a request."""


class YouTube:
    """An authorized session with one channel."""

    def __init__(self, http: httpx.Client, access_token: str) -> None:
        """Wrap an HTTP client and an access token."""
        self._http = http
        self._headers = {"Authorization": f"Bearer {access_token}"}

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

    def _get_as[M: BaseModel](self, model: type[M], resource: str, **params: str) -> M:
        return model.model_validate(self._get(resource, **params))

    def _get(self, resource: str, **params: str) -> dict[str, object]:
        response = self._http.get(f"{API}/{resource}", params=params, headers=self._headers)
        if response.is_error:
            raise YouTubeError(_describe_error(response))
        data: dict[str, object] = response.json()
        return data


def connect(http: httpx.Client, credentials: Credentials, channel_id: str) -> YouTube:
    """Return a session with the configured channel, refusing any other."""
    access_token = oauth.refresh(credentials.client, http, credentials.refresh_token)
    youtube = YouTube(http, access_token)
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


def _describe_error(response: httpx.Response) -> str:
    try:
        error = response.json()["error"]
        reason = error["errors"][0]["reason"]
        message = error["message"]
    except ValueError, KeyError, IndexError, TypeError:
        return f"YouTube answered {response.status_code}"
    return f"YouTube answered {response.status_code} {reason}: {message}"
