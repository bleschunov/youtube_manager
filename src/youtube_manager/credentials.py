"""OAuth credentials: the system keyring locally, environment variables in CI.

Each place holds its own refresh token, so either can be revoked without breaking the other.
Credentials never appear in output: their repr hides the secrets.
"""

import json
import os
from dataclasses import dataclass, field

import keyring

from youtube_manager.errors import UserError

KEYRING_SERVICE = "youtube-manager"
ENV_CLIENT_ID = "YOUTUBE_MANAGER_CLIENT_ID"
ENV_CLIENT_SECRET = "YOUTUBE_MANAGER_CLIENT_SECRET"  # noqa: S105
ENV_REFRESH_TOKEN = "YOUTUBE_MANAGER_REFRESH_TOKEN"  # noqa: S105


@dataclass(frozen=True)
class Client:
    """A desktop OAuth client registered in Google Cloud."""

    client_id: str
    client_secret: str = field(repr=False)


@dataclass(frozen=True)
class Credentials:
    """What the tool needs to act on the channel, and where it came from."""

    client: Client
    refresh_token: str = field(repr=False)
    source: str = "keyring"


def read_client_secrets(text: str) -> Client:
    """Return the client from the JSON file Google lets a desktop client download."""
    try:
        installed = json.loads(text)["installed"]
        return Client(str(installed["client_id"]), str(installed["client_secret"]))
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        msg = "the client secrets file is not a Google desktop OAuth client file"
        raise UserError(msg) from error


def save(channel_id: str, credentials: Credentials) -> None:
    """Keep the credentials for a channel in the system keyring."""
    entry = {
        "client_id": credentials.client.client_id,
        "client_secret": credentials.client.client_secret,
        "refresh_token": credentials.refresh_token,
    }
    keyring.set_password(KEYRING_SERVICE, channel_id, json.dumps(entry))


def load(channel_id: str) -> Credentials:
    """Return the credentials from the environment if set there, else from the keyring."""
    names = (ENV_CLIENT_ID, ENV_CLIENT_SECRET, ENV_REFRESH_TOKEN)
    values = [os.environ.get(name, "") for name in names]
    if any(values):
        missing = [name for name, value in zip(names, values, strict=True) if not value]
        if missing:
            msg = f"CI credentials are incomplete; set {', '.join(missing)}"
            raise UserError(msg)
        client_id, client_secret, refresh_token = values
        return Credentials(Client(client_id, client_secret), refresh_token, "environment")
    stored = keyring.get_password(KEYRING_SERVICE, channel_id)
    if stored is None:
        msg = f"not logged in to channel {channel_id}; run `youtube-manager login`"
        raise UserError(msg)
    entry = json.loads(stored)
    client = Client(entry["client_id"], entry["client_secret"])
    return Credentials(client, entry["refresh_token"])
