"""Google OAuth for a desktop client: loopback redirect with PKCE, and token refresh."""

import base64
import hashlib
import secrets
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import TYPE_CHECKING, override
from urllib.parse import parse_qs, urlencode, urlsplit

from youtube_manager.errors import UserError

if TYPE_CHECKING:
    from collections.abc import Callable

    import httpx

    from youtube_manager.credentials import Client

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
LOGIN_TIMEOUT_SECONDS = 300


@dataclass(frozen=True)
class Tokens:
    """An access token for now and a refresh token for later; neither is ever printed."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)


class _Redirect(HTTPServer):
    query: dict[str, str] | None = None


class _RedirectHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        query = parse_qs(urlsplit(self.path).query)
        if isinstance(self.server, _Redirect):
            self.server.query = {key: values[0] for key, values in query.items()}
        body = b"Done. You can close this tab and return to the terminal."
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @override
    def log_message(self, format: str, *args: object) -> None:
        """Keep the redirect, which carries the code, out of the terminal."""


def authorize(client: Client, http: httpx.Client, open_browser: Callable[[str], object]) -> Tokens:
    """Send the person to Google to consent and return the tokens it grants."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    state = secrets.token_urlsafe(16)
    with _Redirect(("127.0.0.1", 0), _RedirectHandler) as server:
        server.timeout = LOGIN_TIMEOUT_SECONDS
        redirect_uri = f"http://127.0.0.1:{server.server_port}"
        params = {
            "client_id": client.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": SCOPE,
            "code_challenge": challenge.decode(),
            "code_challenge_method": "S256",
            "state": state,
            "access_type": "offline",
            "prompt": "consent",
        }
        open_browser(f"{AUTH_URL}?{urlencode(params)}")
        server.handle_request()
        query = server.query or {}
    if query.get("state") != state or "code" not in query:
        msg = f"login was not completed: {query.get('error', 'no answer from the browser')}"
        raise UserError(msg)
    data = _token_request(
        http,
        client,
        grant_type="authorization_code",
        code=query["code"],
        code_verifier=verifier,
        redirect_uri=redirect_uri,
    )
    return Tokens(str(data["access_token"]), str(data["refresh_token"]))


def refresh(client: Client, http: httpx.Client, refresh_token: str) -> str:
    """Return a fresh access token."""
    data = _token_request(http, client, grant_type="refresh_token", refresh_token=refresh_token)
    return str(data["access_token"])


def _token_request(http: httpx.Client, client: Client, **form: str) -> dict[str, object]:
    response = http.post(
        TOKEN_URL,
        data={"client_id": client.client_id, "client_secret": client.client_secret, **form},
    )
    if response.status_code != 200:  # noqa: PLR2004
        msg = "Google refused the credentials; run `youtube-manager login` again"
        raise UserError(msg)
    data: dict[str, object] = response.json()
    return data
