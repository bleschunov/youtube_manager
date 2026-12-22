"""A stateful fake of Google OAuth and the YouTube Data API, answering at the HTTP level.

Tests hand `FakeYouTube.transport()` to the CLI instead of the network, so every request the
tool makes is answered here and state is kept between requests. Grow it by adding channel or
video state and a handler to `_routes`; answer errors with `google_error` so they have the
shape the real API uses.
"""

import base64
import email
import email.message
import hashlib
import json
import secrets
import threading
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, cast
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

if TYPE_CHECKING:
    from collections.abc import Callable

TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_API = "https://www.googleapis.com/upload/youtube/v3"

MAX_RESULTS = 50
FIRST_UPLOAD_DAY = date(2024, 1, 1)
# Units each faked call costs against the daily quota, by method and resource (the path after
# `youtube/v3/`).
QUOTA_COST = {
    ("GET", "channels"): 1,
    ("GET", "playlistItems"): 1,
    ("GET", "videos"): 1,
    ("PUT", "videos"): 50,
    ("POST", "thumbnails/set"): 50,
    ("POST", "videos"): 1,
    ("GET", "captions"): 50,
    ("POST", "captions"): 400,
    ("PUT", "captions"): 450,
    ("DELETE", "captions"): 50,
}
# Status properties an update keeps when it leaves them out; the others are reset.
STATUS_KEPT = ("uploadStatus", "privacyStatus", "selfDeclaredMadeForKids", "containsSyntheticMedia")
# Snippet properties YouTube sets itself; an update keeps them whatever it sends.
SNIPPET_OUTPUT = ("publishedAt", "channelId", "thumbnails", "channelTitle", "liveBroadcastContent")

CLIENT_ID = "fake-client-id.apps.googleusercontent.com"
CLIENT_SECRET = "fake-client-secret"  # noqa: S105

type Handler = Callable[[httpx.Request], httpx.Response]


def google_error(status: int, reason: str, message: str) -> httpx.Response:
    """Return an error in the shape of the Google JSON APIs."""
    error = {"code": status, "message": message, "errors": [{"reason": reason, "message": message}]}
    return httpx.Response(status, json={"error": error})


def oauth_error(error: str, description: str) -> httpx.Response:
    """Return an error in the shape of the Google OAuth token endpoint."""
    return httpx.Response(400, json={"error": error, "error_description": description})


@dataclass
class FakeChannel:
    """One channel on the fake YouTube; `uploads` holds its YouTube IDs, newest first."""

    channel_id: str
    title: str
    uploads: list[str] = field(default_factory=list)

    @property
    def uploads_playlist(self) -> str:
        """Return the ID of the playlist YouTube keeps the channel's uploads in."""
        return "UU" + self.channel_id[2:]


@dataclass
class FakeVideo:
    """One upload, kept as the parts of the video resource the API returns.

    Tests change a video the way Studio would, by editing `snippet` or `status` directly.
    """

    youtube_id: str
    channel_id: str
    snippet: dict[str, object]
    status: dict[str, object]
    content_details: dict[str, object]
    thumbnail: bytes | None = None
    content: bytes | None = None

    def resource(self, parts: set[str]) -> dict[str, object]:
        """Return the video resource with only the requested parts, as videos.list does."""
        available = {
            "snippet": self.snippet,
            "status": self.status,
            "contentDetails": self.content_details,
        }
        item: dict[str, object] = {"kind": "youtube#video", "id": self.youtube_id}
        return item | {part: value for part, value in available.items() if part in parts}


@dataclass
class FakeCaption:
    """One captions track of an upload; `track_kind` is `standard`, `asr` or `forced`.

    An upload may hold several standard tracks in one language under different names.
    """

    caption_id: str
    youtube_id: str
    language: str
    content: bytes
    track_kind: str = "standard"
    name: str = ""

    def resource(self) -> dict[str, object]:
        """Return the caption resource as captions.list does."""
        snippet = {
            "videoId": self.youtube_id,
            "language": self.language,
            "name": self.name,
            "trackKind": self.track_kind,
            "isDraft": False,
            "status": "serving",
        }
        return {"kind": "youtube#caption", "id": self.caption_id, "snippet": snippet}


@dataclass
class FakeUploadSession:
    """A resumable upload under way: the video resource sent and the bytes received so far."""

    channel_id: str
    resource: dict[str, object]
    size: int
    received: bytearray = field(default_factory=bytearray)
    youtube_id: str | None = None


@dataclass
class _Grant:
    channel_id: str
    code_challenge: str
    redirect_uri: str


@dataclass
class FakeYouTube:
    """Google accounts and YouTube channels.

    The person at the browser signs in to `account_channel`; an account whose ID is not among
    `channels` has no channel. Set `quota_exhausted` to answer every API call with the 403 that
    YouTube sends when the daily quota is spent, or `quota_remaining` to the units left today;
    during an `outage` every API call gets a 502 page that is not JSON.
    `refuse_update` maps a YouTube ID to the reason a 400 answers its videos.update with, and
    `refuse_captions` to the reason one answers any change to its captions with; the
    connection drops on a videos.update of a YouTube ID in `drop_update`. `captions`
    holds every captions track by its ID. Access tokens expire as an hour passes: with
    `expire_tokens_at` set to a method and URL, such as `("PUT", f"{API}/videos")`, every access
    token issued so far has expired when the next such request arrives; refresh tokens keep
    working.

    Resumable uploads keep their sessions in `upload_sessions`. The network can be made to fail
    during them: `drop_upload_after` keeps that many bytes of the file, then the connection
    drops; `lose_responses` is how many of the next answers to session URIs are lost after
    YouTube acted on the request; `refuse_chunks` is how many of the next chunks YouTube
    answers with 503 without taking them; `stall_chunks` is how many of the next chunks YouTube
    answers with 308 without taking them; with `refuse_chunks_for` set, every chunk is refused
    for good with that reason.

    The uploads listing can repeat items, as the real API was seen to do: with
    `repeat_across_pages` set, each page after the first starts again with that many uploads
    from the end of the page before.
    """

    channels: dict[str, FakeChannel] = field(default_factory=dict)
    videos: dict[str, FakeVideo] = field(default_factory=dict)
    account_channel: str | None = None
    refuse_consent: bool = False
    quota_exhausted: bool = False
    quota_remaining: int | None = None
    outage: bool = False
    refuse_update: dict[str, str] = field(default_factory=dict)
    refuse_captions: dict[str, str] = field(default_factory=dict)
    drop_update: set[str] = field(default_factory=set)
    captions: dict[str, FakeCaption] = field(default_factory=dict)
    upload_sessions: dict[str, FakeUploadSession] = field(default_factory=dict)
    drop_upload_after: int | None = None
    lose_responses: int = 0
    refuse_chunks: int = 0
    stall_chunks: int = 0
    refuse_chunks_for: str | None = None
    expire_tokens_at: tuple[str, str] | None = None
    repeat_across_pages: int = 0
    requests: list[httpx.Request] = field(default_factory=list)
    issued_secrets: list[str] = field(default_factory=list)
    _codes: dict[str, _Grant] = field(default_factory=dict)
    _refresh_tokens: dict[str, str] = field(default_factory=dict)
    _access_tokens: dict[str, str] = field(default_factory=dict)

    def add_channel(self, channel_id: str, title: str) -> FakeChannel:
        """Create a channel; the first one is the one the browser signs in to."""
        channel = FakeChannel(channel_id, title)
        self.channels[channel_id] = channel
        self.account_channel = self.account_channel or channel_id
        return channel

    def add_video(
        self, channel_id: str, youtube_id: str, title: str, duration: str = "PT10M"
    ) -> FakeVideo:
        """Upload a public, processed video; it becomes the channel's newest upload."""
        channel = self.channels[channel_id]
        published_on = FIRST_UPLOAD_DAY + timedelta(days=len(channel.uploads))
        published_at = f"{published_on.isoformat()}T10:00:00Z"
        video = FakeVideo(
            youtube_id,
            channel_id,
            snippet={
                "publishedAt": published_at,
                "channelId": channel_id,
                "title": title,
                "description": "",
                "thumbnails": {
                    "default": {"url": f"https://i.ytimg.com/vi/{youtube_id}/default.jpg"}
                },
                "channelTitle": channel.title,
                "categoryId": "22",
                "liveBroadcastContent": "none",
                "defaultAudioLanguage": "ru",
                "localized": {"title": title, "description": ""},
            },
            status={
                "uploadStatus": "processed",
                "privacyStatus": "public",
                "license": "youtube",
                "embeddable": True,
                "publicStatsViewable": True,
                "madeForKids": False,
                "selfDeclaredMadeForKids": False,
            },
            content_details={
                "duration": duration,
                "dimension": "2d",
                "definition": "hd",
                "caption": "false",
                "licensedContent": False,
                "projection": "rectangular",
            },
        )
        self.videos[youtube_id] = video
        channel.uploads.insert(0, youtube_id)
        return video

    def transport(self) -> httpx.MockTransport:
        """Return the transport the CLI sends its requests through."""
        return httpx.MockTransport(self._handle)

    def modifying_requests(self) -> list[httpx.Request]:
        """Return the requests that could change the channel: anything but reads and tokens."""
        return [
            request
            for request in self.requests
            if request.method != "GET" and str(request.url) != TOKEN_URL
        ]

    def grant_refresh_token(self, channel_id: str) -> str:
        """Return a refresh token obtained elsewhere, such as the separate one CI keeps."""
        refresh_token = self._issue("refresh")
        self._refresh_tokens[refresh_token] = channel_id
        return refresh_token

    def revoke_tokens(self) -> None:
        """Invalidate every token, as when the user revokes access in their Google account."""
        self._refresh_tokens.clear()
        self._access_tokens.clear()

    def open_browser(self, url: str) -> None:
        """Play the person at the browser: consent at Google, which redirects to the tool."""
        query = {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}
        assert query["client_id"] == CLIENT_ID
        assert query["code_challenge_method"] == "S256"
        assert query["access_type"] == "offline"
        if self.refuse_consent or self.account_channel is None:
            answer = {"error": "access_denied", "state": query["state"]}
        else:
            code = self._issue("code")
            grant = _Grant(self.account_channel, query["code_challenge"], query["redirect_uri"])
            self._codes[code] = grant
            answer = {"code": code, "state": query["state"]}
        redirect = f"{query['redirect_uri']}?{urlencode(answer)}"
        # The tool waits for this redirect on a loopback server, so it must arrive from elsewhere.
        threading.Thread(target=_visit, args=(redirect,), daemon=True).start()

    def _issue(self, kind: str) -> str:
        value = f"{kind}-{secrets.token_hex(8)}"
        self.issued_secrets.append(value)
        return value

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = request.url
        if self.expire_tokens_at == (request.method, f"{url.scheme}://{url.host}{url.path}"):
            self.expire_tokens_at = None
            self._access_tokens.clear()
        handler = self._routes().get((request.method, f"{url.scheme}://{url.host}{url.path}"))
        if handler is None:
            return google_error(404, "notFound", f"no fake for {request.method} {url}")
        return handler(request)

    def _routes(self) -> dict[tuple[str, str], Handler]:
        return {
            ("POST", TOKEN_URL): self._token,
            ("GET", f"{API}/channels"): self._authorized(self._channels_list),
            ("GET", f"{API}/playlistItems"): self._authorized(self._playlist_items_list),
            ("GET", f"{API}/videos"): self._authorized(self._videos_list),
            ("PUT", f"{API}/videos"): self._authorized(self._videos_update),
            ("POST", f"{UPLOAD_API}/thumbnails/set"): self._authorized(self._thumbnails_set),
            ("POST", f"{UPLOAD_API}/videos"): self._authorized(self._videos_insert),
            ("PUT", f"{UPLOAD_API}/videos"): self._signed_in(self._upload_bytes),
            ("GET", f"{API}/captions"): self._authorized(self._captions_list),
            ("POST", f"{UPLOAD_API}/captions"): self._authorized(self._captions_insert),
            ("PUT", f"{UPLOAD_API}/captions"): self._authorized(self._captions_update),
            ("DELETE", f"{API}/captions"): self._authorized(self._captions_delete),
        }

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        if (form.get("client_id"), form.get("client_secret")) != (CLIENT_ID, CLIENT_SECRET):
            return httpx.Response(401, json={"error": "invalid_client"})
        match form.get("grant_type"):
            case "authorization_code":
                return self._exchange_code(form)
            case "refresh_token":
                return self._refresh(form)
            case _:
                return oauth_error("unsupported_grant_type", "Invalid grant_type.")

    def _refresh(self, form: dict[str, str]) -> httpx.Response:
        channel_id = self._refresh_tokens.get(form.get("refresh_token", ""))
        if channel_id is None:
            return oauth_error("invalid_grant", "Token has been expired or revoked.")
        return httpx.Response(200, json=self._access_token(channel_id))

    def _exchange_code(self, form: dict[str, str]) -> httpx.Response:
        grant = self._codes.pop(form.get("code", ""), None)
        verifier = form.get("code_verifier", "").encode()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier).digest()).rstrip(b"=")
        if (
            grant is None
            or challenge.decode() != grant.code_challenge
            or form.get("redirect_uri") != grant.redirect_uri
        ):
            return oauth_error("invalid_grant", "Bad Request")
        refresh_token = self._issue("refresh")
        self._refresh_tokens[refresh_token] = grant.channel_id
        return httpx.Response(
            200, json=self._access_token(grant.channel_id) | {"refresh_token": refresh_token}
        )

    def _access_token(self, channel_id: str) -> dict[str, object]:
        access_token = self._issue("access")
        self._access_tokens[access_token] = channel_id
        return {"access_token": access_token, "expires_in": 3599, "token_type": "Bearer"}

    def _signed_in(self, handler: Handler) -> Handler:
        """Answer only requests that carry a valid access token, without spending quota."""

        def handle(request: httpx.Request) -> httpx.Response:
            scheme, _, token = request.headers.get("Authorization", "").partition(" ")
            if scheme != "Bearer" or token not in self._access_tokens:
                return google_error(401, "authError", "Invalid Credentials")
            return handler(request)

        return handle

    def _authorized(
        self, handler: Callable[[httpx.Request, FakeChannel | None], httpx.Response]
    ) -> Handler:
        def handle(request: httpx.Request) -> httpx.Response:
            scheme, _, token = request.headers.get("Authorization", "").partition(" ")
            channel_id = self._access_tokens.get(token) if scheme == "Bearer" else None
            if channel_id is None:
                return google_error(401, "authError", "Invalid Credentials")
            if self.outage:
                return httpx.Response(502, text="<html>Bad Gateway</html>")
            cost = QUOTA_COST[request.method, request.url.path.split("/youtube/v3/", 1)[1]]
            remaining = self.quota_remaining
            if self.quota_exhausted or (remaining is not None and remaining < cost):
                return google_error(
                    403,
                    "quotaExceeded",
                    "The request cannot be completed because you have exceeded your quota.",
                )
            if remaining is not None:
                self.quota_remaining = remaining - cost
            return handler(request, self.channels.get(channel_id))

        return handle

    def _channels_list(self, request: httpx.Request, channel: FakeChannel | None) -> httpx.Response:
        if request.url.params.get("mine") != "true":
            return google_error(400, "missingParameter", "only mine=true is faked")
        if channel is None:
            return httpx.Response(200, json={"kind": "youtube#channelListResponse", "items": []})
        parts = _parts(request)
        available = {
            "snippet": {"title": channel.title},
            "contentDetails": {"relatedPlaylists": {"uploads": channel.uploads_playlist}},
        }
        item: dict[str, object] = {"kind": "youtube#channel", "id": channel.channel_id}
        item |= {part: value for part, value in available.items() if part in parts}
        return httpx.Response(200, json={"kind": "youtube#channelListResponse", "items": [item]})

    def _playlist_items_list(
        self, request: httpx.Request, channel: FakeChannel | None
    ) -> httpx.Response:
        params = request.url.params
        if channel is None or params.get("playlistId") != channel.uploads_playlist:
            return google_error(404, "playlistNotFound", "The playlist cannot be found.")
        size = int(params.get("maxResults", "5"))
        if not 0 <= size <= MAX_RESULTS:
            return google_error(400, "invalidParameter", "maxResults is out of range")
        start = int(params.get("pageToken", "page-0").removeprefix("page-"))
        page = channel.uploads[start : start + size]
        body: dict[str, object] = {
            "kind": "youtube#playlistItemListResponse",
            "items": [
                {
                    "kind": "youtube#playlistItem",
                    "contentDetails": {"videoId": youtube_id},
                }
                for youtube_id in page
            ],
            "pageInfo": {"totalResults": len(channel.uploads), "resultsPerPage": size},
        }
        if start + size < len(channel.uploads):
            body["nextPageToken"] = f"page-{start + size - self.repeat_across_pages}"
        return httpx.Response(200, json=body)

    def _videos_list(self, request: httpx.Request, channel: FakeChannel | None) -> httpx.Response:
        ids = [video for video in request.url.params.get("id", "").split(",") if video]
        if len(ids) > MAX_RESULTS:
            return google_error(400, "invalidFilters", "at most 50 video IDs at once")
        parts = _parts(request)
        visible = [
            self.videos[youtube_id]
            for youtube_id in ids
            if youtube_id in self.videos
            and (
                (channel is not None and self.videos[youtube_id].channel_id == channel.channel_id)
                or self.videos[youtube_id].status["privacyStatus"] == "public"
            )
        ]
        items = [video.resource(parts) for video in visible]
        return httpx.Response(200, json={"kind": "youtube#videoListResponse", "items": items})

    def _videos_update(self, request: httpx.Request, channel: FakeChannel | None) -> httpx.Response:
        """Replace the sent parts whole, resetting what they leave out, as videos.update does."""
        body = json.loads(request.content)
        video = self.videos.get(body.get("id", ""))
        if video is None or channel is None or video.channel_id != channel.channel_id:
            return google_error(404, "videoNotFound", "The video cannot be found.")
        parts = _parts(request)
        if video.youtube_id in self.drop_update:
            msg = "connection reset by peer"
            raise httpx.ReadError(msg, request=request)
        refused = None
        if video.youtube_id in self.refuse_update:
            reason = self.refuse_update[video.youtube_id]
            refused = google_error(400, reason, "The request metadata is invalid.")
        elif set(body) - {"id"} != parts:
            refused = google_error(400, "unexpectedPart", "every part sent must be named in part")
        snippet = _replaced_snippet(video.snippet, body["snippet"]) if "snippet" in parts else None
        status = _replaced_status(video.status, body["status"]) if "status" in parts else None
        for part in (refused, snippet, status):
            if isinstance(part, httpx.Response):
                return part
        if isinstance(snippet, dict):
            video.snippet = snippet
        if isinstance(status, dict):
            video.status = status
        return httpx.Response(200, json=video.resource(parts))

    def _thumbnails_set(
        self, request: httpx.Request, channel: FakeChannel | None
    ) -> httpx.Response:
        """Keep the sent image as the video's cover."""
        video = self.videos.get(request.url.params.get("videoId", ""))
        if video is None or channel is None or video.channel_id != channel.channel_id:
            return google_error(404, "videoNotFound", "The video cannot be found.")
        if request.headers.get("Content-Type") not in {"image/jpeg", "image/png"}:
            return google_error(400, "invalidImage", "The provided image content is invalid.")
        if not request.content:
            return google_error(400, "mediaBodyRequired", "The request has no image.")
        video.thumbnail = request.content
        return httpx.Response(200, json={"kind": "youtube#thumbnailSetResponse", "items": []})

    def _videos_insert(self, request: httpx.Request, channel: FakeChannel | None) -> httpx.Response:
        """Start a resumable upload; its session URI is in the Location header."""
        assert channel is not None
        assert request.url.params.get("uploadType") == "resumable"
        resource = json.loads(request.content)
        if set(resource) != _INSERTED or _parts(request) != _INSERTED:
            return google_error(400, "unexpectedPart", "snippet and status are sent and named")
        snippet = _replaced_snippet({}, resource["snippet"])
        if isinstance(snippet, httpx.Response):
            return snippet
        size = int(request.headers["X-Upload-Content-Length"])
        upload_id = f"session-{len(self.upload_sessions) + 1}"
        self.upload_sessions[upload_id] = FakeUploadSession(channel.channel_id, resource, size)
        location = f"{UPLOAD_API}/videos?uploadType=resumable&upload_id={upload_id}"
        return httpx.Response(200, headers={"Location": location})

    def _upload_bytes(self, request: httpx.Request) -> httpx.Response:
        """Take bytes of a resumable upload, or report how many arrived (`bytes */TOTAL`)."""
        response = self._upload_answer(request)
        if self.lose_responses:
            self.lose_responses -= 1
            msg = "the answer was lost"
            raise httpx.ReadError(msg, request=request)
        return response

    def _upload_answer(self, request: httpx.Request) -> httpx.Response:
        session = self.upload_sessions.get(request.url.params.get("upload_id", ""))
        if session is None:
            return google_error(404, "notFound", "The upload session does not exist.")
        if session.youtube_id is None:
            span, _, total = request.headers["Content-Range"].removeprefix("bytes ").partition("/")
            assert int(total) == session.size
            first = None if span == "*" else int(span.split("-")[0])
            refused = None if first is None else self._receive(session, first, request)
            if refused is not None:
                return refused
            if len(session.received) < session.size:
                return _resume_incomplete(session)
            self._insert_video(session)
        # Once the upload is done, every request to its session answers with the new video.
        video = self.videos[cast("str", session.youtube_id)]
        return httpx.Response(201, json=video.resource(_INSERTED))

    def _receive(
        self, session: FakeUploadSession, first: int, request: httpx.Request
    ) -> httpx.Response | None:
        """Keep the bytes of a chunk sent from where the upload stands, or refuse them."""
        assert first == len(session.received)
        if self.refuse_chunks_for is not None:
            return google_error(403, self.refuse_chunks_for, "The upload was refused.")
        if self.refuse_chunks:
            self.refuse_chunks -= 1
            return google_error(503, "backendError", "The service is unavailable.")
        if self.stall_chunks:
            self.stall_chunks -= 1
            return _resume_incomplete(session)
        content = request.content
        if self.drop_upload_after is not None:
            kept = max(self.drop_upload_after - len(session.received), 0)
            if kept < len(content):
                self.drop_upload_after = None
                session.received += content[:kept]
                msg = "the connection dropped"
                raise httpx.WriteError(msg, request=request)
        session.received += content
        return None

    def _insert_video(self, session: FakeUploadSession) -> FakeVideo:
        channel = self.channels[session.channel_id]
        youtube_id = f"uploaded{len(self.upload_sessions):03d}"
        video = self.add_video(channel.channel_id, youtube_id, title="")
        sent = cast("dict[str, object]", session.resource["snippet"])
        video.snippet = {k: v for k, v in video.snippet.items() if k in SNIPPET_OUTPUT} | sent
        video.snippet["localized"] = {
            "title": sent["title"],
            "description": sent.get("description", ""),
        }
        status = cast("dict[str, object]", session.resource.get("status", {}))
        video.status = {
            "uploadStatus": "uploaded",
            "privacyStatus": "public",
            "license": "youtube",
            "embeddable": True,
            "publicStatsViewable": True,
        } | status
        video.status["madeForKids"] = video.status.get("selfDeclaredMadeForKids", False)
        video.content = bytes(session.received)
        session.youtube_id = youtube_id
        return video

    def _own_video(self, youtube_id: str, channel: FakeChannel | None) -> FakeVideo | None:
        video = self.videos.get(youtube_id)
        if video is None or channel is None or video.channel_id != channel.channel_id:
            return None
        return video

    def _captions_list(self, request: httpx.Request, channel: FakeChannel | None) -> httpx.Response:
        youtube_id = request.url.params.get("videoId", "")
        if self._own_video(youtube_id, channel) is None:
            return google_error(404, "videoNotFound", "The video cannot be found.")
        items = [c.resource() for c in self.captions.values() if c.youtube_id == youtube_id]
        return httpx.Response(200, json={"kind": "youtube#captionListResponse", "items": items})

    def _captions_insert(
        self, request: httpx.Request, channel: FakeChannel | None
    ) -> httpx.Response:
        metadata, content = _multipart(request)
        snippet = metadata.get("snippet")
        writable = {"videoId", "language", "name", "isDraft"}
        if not isinstance(snippet, dict) or set(snippet) - writable:
            return google_error(400, "invalidMetadata", "The request contains invalid metadata.")
        youtube_id = str(snippet.get("videoId", ""))
        if self._own_video(youtube_id, channel) is None:
            return google_error(404, "videoNotFound", "The video cannot be found.")
        language, name = str(snippet["language"]), str(snippet.get("name", ""))
        refused = self._refused_insert(youtube_id, language, name)
        if refused is not None:
            return refused
        caption = FakeCaption(
            f"caption-{len(self.captions) + 1}", youtube_id, language, content, name=name
        )
        self.captions[caption.caption_id] = caption
        return httpx.Response(200, json=caption.resource())

    def _refused_insert(self, youtube_id: str, language: str, name: str) -> httpx.Response | None:
        """Return the refusal of a new track; an upload holds one per language and name."""
        if youtube_id in self.refuse_captions:
            return google_error(400, self.refuse_captions[youtube_id], "The captions were refused.")
        if any(
            (c.youtube_id, c.language, c.name, c.track_kind)
            == (youtube_id, language, name, "standard")
            for c in self.captions.values()
        ):
            message = "The video already has a caption track with this language and name."
            return google_error(409, "captionExists", message)
        return None

    def _captions_update(
        self, request: httpx.Request, channel: FakeChannel | None
    ) -> httpx.Response:
        metadata, content = _multipart(request)
        caption = self.captions.get(str(metadata.get("id", "")))
        if caption is None or self._own_video(caption.youtube_id, channel) is None:
            return google_error(404, "captionNotFound", "The caption track cannot be found.")
        if caption.youtube_id in self.refuse_captions:
            reason = self.refuse_captions[caption.youtube_id]
            return google_error(400, reason, "The captions were refused.")
        if caption.track_kind == "asr":
            return google_error(403, "forbidden", "Automatic captions cannot be updated.")
        caption.content = content
        return httpx.Response(200, json=caption.resource())

    def _captions_delete(
        self, request: httpx.Request, channel: FakeChannel | None
    ) -> httpx.Response:
        caption = self.captions.get(request.url.params.get("id", ""))
        if caption is None or self._own_video(caption.youtube_id, channel) is None:
            return google_error(404, "captionNotFound", "The caption track cannot be found.")
        if caption.youtube_id in self.refuse_captions:
            reason = self.refuse_captions[caption.youtube_id]
            return google_error(400, reason, "The captions were refused.")
        del self.captions[caption.caption_id]
        return httpx.Response(204)


# The parts an upload's final answer holds.
_INSERTED = {"snippet", "status"}


def _resume_incomplete(session: FakeUploadSession) -> httpx.Response:
    """Answer 308 with the bytes received so far, as YouTube does for an unfinished upload."""
    received = len(session.received)
    headers = {"Range": f"bytes=0-{received - 1}"} if received else {}
    return httpx.Response(308, headers=headers)


def _multipart(request: httpx.Request) -> tuple[dict[str, object], bytes]:
    """Return the JSON metadata and the file of a multipart/related upload."""
    header = f"Content-Type: {request.headers['Content-Type']}\r\n\r\n".encode()
    message = email.message_from_bytes(header + request.content)
    metadata, file = cast("list[email.message.Message]", message.get_payload())
    content = cast("bytes", file.get_payload(decode=True))
    return json.loads(cast("bytes", metadata.get_payload(decode=True))), content


def _replaced_snippet(
    old: dict[str, object], sent: dict[str, object]
) -> dict[str, object] | httpx.Response:
    """Return the snippet after an update: what it leaves out is cleared or reset."""
    if not sent.get("title"):
        return google_error(400, "invalidTitle", "The request does not specify a title.")
    if not sent.get("categoryId"):
        return google_error(400, "invalidCategoryId", "The request does not specify a category.")
    kept = {key: old[key] for key in SNIPPET_OUTPUT if key in old}
    if "defaultLanguage" in old:
        kept["defaultLanguage"] = old["defaultLanguage"]
    new = kept | {"description": "", "defaultAudioLanguage": "en-US"} | sent
    new["localized"] = {"title": new["title"], "description": new["description"]}
    return new


def _replaced_status(
    old: dict[str, object], sent: dict[str, object]
) -> dict[str, object] | httpx.Response:
    """Return the status after an update: what it leaves out is kept or reset.

    A release time (`publishAt`) is taken only for a private video sent as private; one already
    past publishes the video at once.
    """
    publish_at = sent.get("publishAt")
    if publish_at is not None and (
        sent.get("privacyStatus") != "private" or old["privacyStatus"] != "private"
    ):
        return google_error(400, "invalidPublishAt", "Only a private video can be scheduled.")
    kept = {key: old[key] for key in STATUS_KEPT if key in old}
    new = kept | {"license": "youtube", "embeddable": False, "publicStatsViewable": False} | sent
    if isinstance(publish_at, str) and datetime.fromisoformat(publish_at) <= datetime.now(UTC):
        del new["publishAt"]
        new["privacyStatus"] = "public"
    new["madeForKids"] = new.get("selfDeclaredMadeForKids", False)
    return new


def _parts(request: httpx.Request) -> set[str]:
    return set(request.url.params.get("part", "").split(","))


def _visit(url: str) -> None:
    with urllib.request.urlopen(url, timeout=10):  # noqa: S310
        pass


def client_secrets() -> str:
    """Return the client secrets file Google lets a desktop OAuth client download."""
    return json.dumps(
        {
            "installed": {
                "client_id": CLIENT_ID,
                "client_secret": CLIENT_SECRET,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": TOKEN_URL,
                "redirect_uris": ["http://localhost"],
            }
        }
    )
