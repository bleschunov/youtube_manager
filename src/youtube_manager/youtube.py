"""The YouTube adapter: the only code that talks to YouTube.

Get a `YouTube` through `connect`, which verifies the channel before anything else is sent.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from youtube_manager import oauth
from youtube_manager.errors import UserError

if TYPE_CHECKING:
    import httpx

    from youtube_manager.credentials import Credentials

API = "https://www.googleapis.com/youtube/v3"


@dataclass(frozen=True)
class ChannelInfo:
    """What YouTube reports about the channel the credentials act on."""

    channel_id: str
    title: str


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
        data = self._get("channels", part="id,snippet", mine="true")
        items = data.get("items")
        if not isinstance(items, list) or not items:
            msg = "the Google account has no YouTube channel"
            raise YouTubeError(msg)
        item = items[0]
        return ChannelInfo(item["id"], item["snippet"]["title"])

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
