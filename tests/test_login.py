from typing import TYPE_CHECKING

from fake_youtube import CLIENT_SECRET, client_secrets

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli, Result
    from fake_youtube import FakeYouTube

CHANNEL = "UCfakechannel0000000001"
OTHER_CHANNEL = "UCfakechannel0000000002"


def _login(cli: Cli, tmp_path: Path, *extra: str) -> Result:
    secrets_file = tmp_path / "client_secret.json"
    secrets_file.write_text(client_secrets(), encoding="utf-8")
    return cli("login", "--client-secrets", str(secrets_file), *extra)


def test_status_after_login_names_the_connected_channel(
    cli: Cli, youtube: FakeYouTube, tmp_path: Path
) -> None:
    youtube.add_channel(CHANNEL, "Серф и путешествия")

    login = _login(cli, tmp_path, "--channel", CHANNEL)
    status = cli("status", "--json")

    assert login.exit_code == 0, login.err
    assert status.exit_code == 0, status.out
    assert status.json() == {
        "ok": True,
        "channel_id": CHANNEL,
        "channel_title": "Серф и путешествия",
        "credentials": "keyring",
    }


def test_login_and_status_never_print_secrets(
    cli: Cli, youtube: FakeYouTube, tmp_path: Path
) -> None:
    youtube.add_channel(CHANNEL, "Серф")

    results = [
        _login(cli, tmp_path, "--channel", CHANNEL),
        _login(cli, tmp_path, "--json"),
        cli("status"),
        cli("status", "--json"),
    ]

    assert [result.exit_code for result in results] == [0, 0, 0, 0]
    printed = "".join(result.out + result.err for result in results)
    assert youtube.issued_secrets
    for secret in [*youtube.issued_secrets, CLIENT_SECRET]:
        assert secret not in printed


def test_login_refuses_a_channel_other_than_the_configured_one(
    cli: Cli, youtube: FakeYouTube, tmp_path: Path, repo: Path
) -> None:
    youtube.add_channel(CHANNEL, "Серф")
    youtube.add_channel(OTHER_CHANNEL, "Чужой канал")
    youtube.account_channel = OTHER_CHANNEL
    (repo / "channel.json").write_text(f'{{"channel_id": "{CHANNEL}"}}', encoding="utf-8")

    login = _login(cli, tmp_path)
    status = cli("status", "--json")

    assert login.exit_code == 1
    assert OTHER_CHANNEL in login.err
    assert CHANNEL in login.err
    assert status.exit_code == 1
    assert status.json() == {
        "ok": False,
        "error": f"not logged in to channel {CHANNEL}; run `youtube-manager login`",
    }


def test_login_refuses_a_channel_option_that_differs_from_the_configured_channel(
    cli: Cli, youtube: FakeYouTube, tmp_path: Path, repo: Path
) -> None:
    youtube.add_channel(CHANNEL, "Серф")
    _login(cli, tmp_path, "--channel", CHANNEL)
    before = (repo / "channel.json").read_text(encoding="utf-8")

    result = _login(cli, tmp_path, "--channel", OTHER_CHANNEL)

    assert result.exit_code == 1
    assert f"configured for channel {CHANNEL}" in result.err
    assert (repo / "channel.json").read_text(encoding="utf-8") == before


def test_login_without_a_configured_channel_asks_for_one(
    cli: Cli, youtube: FakeYouTube, tmp_path: Path
) -> None:
    youtube.add_channel(CHANNEL, "Серф")

    result = _login(cli, tmp_path)

    assert result.exit_code == 1
    assert "--channel" in result.err


def test_login_reports_refused_consent_and_configures_nothing(
    cli: Cli, youtube: FakeYouTube, tmp_path: Path, repo: Path
) -> None:
    youtube.add_channel(CHANNEL, "Серф")
    youtube.refuse_consent = True

    result = _login(cli, tmp_path, "--channel", CHANNEL)

    assert result.exit_code == 1
    assert result.err == "error: login was not completed: access_denied\n"
    assert not (repo / "channel.json").exists()


def test_login_rejects_a_file_that_is_not_a_desktop_client(cli: Cli, tmp_path: Path) -> None:
    secrets_file = tmp_path / "client_secret.json"
    secrets_file.write_text('{"web": {}}', encoding="utf-8")

    result = cli("login", "--client-secrets", str(secrets_file), "--channel", CHANNEL)

    assert result.exit_code == 1
    assert "desktop OAuth client" in result.err


def test_login_refuses_a_google_account_without_a_channel(
    cli: Cli, youtube: FakeYouTube, tmp_path: Path
) -> None:
    youtube.add_channel(CHANNEL, "Серф")
    youtube.account_channel = "account-without-a-channel"

    result = _login(cli, tmp_path, "--channel", CHANNEL)

    assert result.exit_code == 1
    assert result.err == "error: the Google account has no YouTube channel\n"
