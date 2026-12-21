"""A stateful fake of Google OAuth and the YouTube Data API, answering at the HTTP level.

Tests hand `FakeYouTube.transport()` to the CLI instead of the network, so every request the
tool makes is answered here and state is kept between requests. Grow it by adding channel or
video state and a handler to `_routes`; answer errors with `google_error` so they have the
shape the real API uses.
"""

import base64
import hashlib
import json
import secrets
import threading
import urllib.request
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

if TYPE_CHECKING:
    from collections.abc import Callable

TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
API = "https://www.googleapis.com/youtube/v3"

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
    """One channel on the fake YouTube."""

    channel_id: str
    title: str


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
    YouTube sends when the daily quota is spent.
    """

    channels: dict[str, FakeChannel] = field(default_factory=dict)
    account_channel: str | None = None
    refuse_consent: bool = False
    quota_exhausted: bool = False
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
        handler = self._routes().get((request.method, f"{url.scheme}://{url.host}{url.path}"))
        if handler is None:
            return google_error(404, "notFound", f"no fake for {request.method} {url}")
        return handler(request)

    def _routes(self) -> dict[tuple[str, str], Handler]:
        return {
            ("POST", TOKEN_URL): self._token,
            ("GET", f"{API}/channels"): self._authorized(self._channels_list),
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

    def _authorized(
        self, handler: Callable[[httpx.Request, FakeChannel | None], httpx.Response]
    ) -> Handler:
        def handle(request: httpx.Request) -> httpx.Response:
            scheme, _, token = request.headers.get("Authorization", "").partition(" ")
            channel_id = self._access_tokens.get(token) if scheme == "Bearer" else None
            if channel_id is None:
                return google_error(401, "authError", "Invalid Credentials")
            if self.quota_exhausted:
                return google_error(
                    403,
                    "quotaExceeded",
                    "The request cannot be completed because you have exceeded your quota.",
                )
            return handler(request, self.channels.get(channel_id))

        return handle

    def _channels_list(self, request: httpx.Request, channel: FakeChannel | None) -> httpx.Response:
        if request.url.params.get("mine") != "true":
            return google_error(400, "missingParameter", "only mine=true is faked")
        if channel is None:
            return httpx.Response(200, json={"kind": "youtube#channelListResponse", "items": []})
        item = {
            "kind": "youtube#channel",
            "id": channel.channel_id,
            "snippet": {"title": channel.title},
            "contentDetails": {"relatedPlaylists": {"uploads": "UU" + channel.channel_id[2:]}},
        }
        return httpx.Response(200, json={"kind": "youtube#channelListResponse", "items": [item]})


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
