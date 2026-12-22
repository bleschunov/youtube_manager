import json
from typing import TYPE_CHECKING

from fake_youtube import CLIENT_ID, CLIENT_SECRET

if TYPE_CHECKING:
    from pathlib import Path

    import pytest
    from conftest import Cli
    from fake_youtube import FakeYouTube

CHANNEL = "UCfakechannel0000000001"
OTHER_CHANNEL = "UCfakechannel0000000002"


def _configure(repo: Path, channel_id: str) -> None:
    (repo / "channel.json").write_text(
        json.dumps({"format_version": 1, "channel_id": channel_id}), encoding="utf-8"
    )


def _ci_credentials(monkeypatch: pytest.MonkeyPatch, refresh_token: str) -> None:
    monkeypatch.setenv("YOUTUBE_MANAGER_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("YOUTUBE_MANAGER_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("YOUTUBE_MANAGER_REFRESH_TOKEN", refresh_token)


def test_status_uses_ci_credentials_from_the_environment(
    cli: Cli, youtube: FakeYouTube, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    youtube.add_channel(CHANNEL, "Серф")
    _configure(repo, CHANNEL)
    _ci_credentials(monkeypatch, youtube.grant_refresh_token(CHANNEL))

    result = cli("status", "--json")

    assert result.json() == {
        "ok": True,
        "channel_id": CHANNEL,
        "channel_title": "Серф",
        "credentials": "environment",
    }


def test_status_refuses_credentials_for_another_channel(
    cli: Cli, youtube: FakeYouTube, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    youtube.add_channel(CHANNEL, "Серф")
    youtube.add_channel(OTHER_CHANNEL, "Чужой канал")
    _configure(repo, CHANNEL)
    _ci_credentials(monkeypatch, youtube.grant_refresh_token(OTHER_CHANNEL))

    result = cli("status")

    assert result.exit_code == 1
    assert result.err == (
        f"error: connected to channel {OTHER_CHANNEL} (Чужой канал), "
        f"but the repository is for channel {CHANNEL}\n"
    )


def test_status_names_the_missing_variable_when_ci_credentials_are_incomplete(
    cli: Cli, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(repo, CHANNEL)
    _ci_credentials(monkeypatch, "")

    result = cli("status")

    assert result.exit_code == 1
    assert "YOUTUBE_MANAGER_REFRESH_TOKEN" in result.err


def test_status_asks_to_log_in_again_when_access_was_revoked(
    cli: Cli, youtube: FakeYouTube, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    youtube.add_channel(CHANNEL, "Серф")
    _configure(repo, CHANNEL)
    _ci_credentials(monkeypatch, youtube.grant_refresh_token(CHANNEL))
    youtube.revoke_tokens()

    result = cli("status")

    assert result.exit_code == 1
    assert "youtube-manager login" in result.err


def test_status_without_a_configured_channel_says_how_to_configure_one(cli: Cli) -> None:
    result = cli("status")

    assert result.exit_code == 1
    assert "youtube-manager login --channel" in result.err


def test_status_reports_an_invalid_channel_file(cli: Cli, repo: Path) -> None:
    (repo / "channel.json").write_text('{"channel": "UC"}', encoding="utf-8")

    result = cli("status")

    assert result.exit_code == 1
    assert result.err.startswith("error: channel.json is invalid")


def test_status_reports_an_exhausted_quota(
    cli: Cli, youtube: FakeYouTube, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    youtube.add_channel(CHANNEL, "Серф")
    _configure(repo, CHANNEL)
    _ci_credentials(monkeypatch, youtube.grant_refresh_token(CHANNEL))
    youtube.quota_exhausted = True

    result = cli("status", "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "error": "YouTube answered 403 quotaExceeded: The request cannot be completed "
        "because you have exceeded your quota.",
    }


def test_status_only_reads_from_youtube(
    cli: Cli, youtube: FakeYouTube, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    youtube.add_channel(CHANNEL, "Серф")
    _configure(repo, CHANNEL)
    _ci_credentials(monkeypatch, youtube.grant_refresh_token(CHANNEL))

    cli("status")

    assert youtube.requests
    assert youtube.modifying_requests() == []


def test_status_reports_an_answer_youtube_did_not_explain(
    cli: Cli, youtube: FakeYouTube, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    youtube.add_channel(CHANNEL, "Серф")
    _configure(repo, CHANNEL)
    _ci_credentials(monkeypatch, youtube.grant_refresh_token(CHANNEL))
    youtube.outage = True

    result = cli("status", "--json")

    assert result.exit_code == 1
    assert result.json() == {"ok": False, "error": "YouTube answered 502"}
