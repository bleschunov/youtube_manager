"""The channel a data repository belongs to, kept in `channel.json` at its root."""

import json
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, ValidationError

from youtube_manager.errors import UserError
from youtube_manager.store import write_json

if TYPE_CHECKING:
    from youtube_manager.store import Repository

CONFIG_FILE = "channel.json"


class ChannelConfig(BaseModel):
    """The configured channel; the tool works with no other."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    format_version: int = 1
    channel_id: str


def read(repo: Repository) -> str | None:
    """Return the configured channel ID, or None when none is configured."""
    path = repo.root / CONFIG_FILE
    if not path.is_file():
        return None
    try:
        return ChannelConfig.model_validate(json.loads(path.read_text(encoding="utf-8"))).channel_id
    except (json.JSONDecodeError, ValidationError) as error:
        msg = f"{CONFIG_FILE} is invalid: {error}"
        raise UserError(msg) from error


def require(repo: Repository) -> str:
    """Return the configured channel ID, or refuse when none is configured."""
    channel_id = read(repo)
    if channel_id is None:
        msg = "no channel is configured; run `youtube-manager login --channel <channel ID>`"
        raise UserError(msg)
    return channel_id


def resolve(repo: Repository, channel_id: str | None) -> str:
    """Return the channel to log in to: the configured one, or `channel_id` if none is."""
    configured = read(repo)
    if channel_id is None:
        return require(repo)
    if configured not in {None, channel_id}:
        msg = f"the repository is configured for channel {configured}, not {channel_id}"
        raise UserError(msg)
    return channel_id


def configure(repo: Repository, channel_id: str) -> None:
    """Record the repository's channel unless one is configured already."""
    if read(repo) is None:
        write_json(repo.root / CONFIG_FILE, ChannelConfig(channel_id=channel_id).model_dump())
