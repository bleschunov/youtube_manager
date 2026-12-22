from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import Cli
    from fake_youtube import FakeYouTube


def test_a_usage_error_is_printed_as_json_with_exit_code_2(cli: Cli) -> None:
    result = cli("new", "--json", "серф", "--no-such-option")

    assert result.exit_code == 2
    assert result.json() == {
        "ok": False,
        "error": "unrecognized arguments: --no-such-option",
    }


def test_a_usage_error_without_json_is_explained_to_people(cli: Cli) -> None:
    result = cli("new", "серф", "--no-such-option")

    assert result.exit_code == 2
    assert result.out == ""
    assert "unrecognized arguments: --no-such-option" in result.err


def test_a_missing_plan_file_is_an_error_not_a_traceback(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    result = cli("apply", str(tmp_path / "absent.json"), "--json")

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "error": f"cannot read the plan file: {tmp_path / 'absent.json'} does not exist",
    }
    assert connected.modifying_requests() == []


def test_a_plan_path_that_is_a_folder_or_not_text_is_an_error_not_a_traceback(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    binary = tmp_path / "plan.bin"
    binary.write_bytes(b"\xff\xfe\x00plan")

    folder = cli("apply", str(tmp_path), "--json")
    not_text = cli("apply", str(binary), "--json")

    assert (folder.exit_code, not_text.exit_code) == (1, 1)
    assert folder.json() == {
        "ok": False,
        "error": f"cannot read the plan file: {tmp_path} is a folder",
    }
    assert not_text.json() == {
        "ok": False,
        "error": f"cannot read the plan file: {binary} is not UTF-8 text",
    }
    assert connected.modifying_requests() == []


def test_an_unreadable_client_secrets_file_is_an_error_not_a_traceback(
    cli: Cli, tmp_path: Path
) -> None:
    secrets = tmp_path / "secrets.json"
    secrets.write_text("{}", encoding="utf-8")
    secrets.chmod(0)

    result = cli("login", "--client-secrets", str(secrets), "--channel", "UCx", "--json")

    secrets.chmod(0o600)
    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "error": f"cannot read the client secrets file: {secrets} is not readable",
    }


def test_a_missing_client_secrets_file_is_an_error_not_a_traceback(
    cli: Cli, tmp_path: Path
) -> None:
    result = cli(
        "login", "--client-secrets", str(tmp_path / "absent.json"), "--channel", "UCx", "--json"
    )

    assert result.exit_code == 1
    assert result.json() == {
        "ok": False,
        "error": f"cannot read the client secrets file: {tmp_path / 'absent.json'} does not exist",
    }


def test_a_refused_request_is_printed_as_json(cli: Cli) -> None:
    result = cli("status", "--json")

    assert result.exit_code == 1
    data = result.json()
    assert isinstance(data, dict)
    assert data["ok"] is False
    assert isinstance(data["error"], str)


def test_import_refuses_more_than_one_offline_step(cli: Cli, tmp_path: Path) -> None:
    result = cli("import", "--match", "--timelines", str(tmp_path), "--json")

    assert result.exit_code == 2
    assert result.json() == {
        "ok": False,
        "error": "argument --timelines: not allowed with argument --match",
    }


def test_a_plan_that_cannot_be_saved_is_refused_and_leaves_no_partial_file(
    cli: Cli, connected: FakeYouTube, tmp_path: Path
) -> None:
    taken = tmp_path / "plans"
    taken.mkdir()

    result = cli("plan", "--out", str(taken), "--json")

    assert result.exit_code == 1
    data = result.json()
    assert isinstance(data, dict)
    assert str(data["error"]).startswith(f"cannot save the plan to {taken}:")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["data", "plans"]
    assert connected.modifying_requests() == []
