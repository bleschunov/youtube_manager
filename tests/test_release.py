import tomllib
from pathlib import Path

import formula
import pytest

from youtube_manager.cli import main

ROOT = Path(__file__).parent.parent


def _project_version() -> str:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version: str = pyproject["project"]["version"]
    return version


def test_version_prints_the_installed_release(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        main(["--version"])

    assert exited.value.code == 0
    assert capsys.readouterr().out.strip() == f"youtube-manager {_project_version()}"


LOCK = """
version = 1
requires-python = ">=3.14"

[[package]]
name = "youtube-manager"
version = "0.3.0"
source = { editable = "." }
dependencies = [
    { name = "httpx" },
    { name = "keyring" },
]

[package.dev-dependencies]
dev = [{ name = "pytest" }]

[[package]]
name = "httpx"
version = "1.0.0"
source = { registry = "https://pypi.org/simple" }
dependencies = [{ name = "idna" }]
sdist = { url = "https://files.example/httpx-1.0.0.tar.gz", hash = "sha256:aaa1" }

[[package]]
name = "idna"
version = "3.0"
source = { registry = "https://pypi.org/simple" }
sdist = { url = "https://files.example/idna-3.0.tar.gz", hash = "sha256:bbb2" }

[[package]]
name = "keyring"
version = "25.0"
source = { registry = "https://pypi.org/simple" }
dependencies = [
    { name = "jeepney", marker = "sys_platform == 'linux'" },
    { name = "pywin32-ctypes", marker = "sys_platform == 'win32'" },
]
sdist = { url = "https://files.example/keyring-25.0.tar.gz", hash = "sha256:ccc3" }

[[package]]
name = "jeepney"
version = "0.9"
source = { registry = "https://pypi.org/simple" }
sdist = { url = "https://files.example/jeepney-0.9.tar.gz", hash = "sha256:ddd4" }

[[package]]
name = "pywin32-ctypes"
version = "0.2"
source = { registry = "https://pypi.org/simple" }
sdist = { url = "https://files.example/pywin32-ctypes-0.2.tar.gz", hash = "sha256:eee5" }

[[package]]
name = "pytest"
version = "9.0"
source = { registry = "https://pypi.org/simple" }
sdist = { url = "https://files.example/pytest-9.0.tar.gz", hash = "sha256:fff6" }
"""

RELEASE_URL = (
    "https://github.com/bleschunov/youtube_manager/releases/download/v0.3.0/"
    "youtube_manager-0.3.0.tar.gz"
)


def test_formula_installs_the_release_sdist_into_a_virtualenv() -> None:
    text = formula.render(LOCK, RELEASE_URL, "123abc")

    assert "class YoutubeManager < Formula" in text
    assert f'url "{RELEASE_URL}"' in text
    assert 'sha256 "123abc"' in text
    assert 'depends_on "python@3.14"' in text
    assert "virtualenv_install_with_resources" in text
    assert 'shell_output("#{bin}/youtube-manager --version")' in text


def test_formula_lists_runtime_dependencies_as_resources_for_the_platform() -> None:
    text = formula.render(LOCK, RELEASE_URL, "123abc")

    # Homebrew's style wants platform blocks before the other resources.
    expected = """\
  on_linux do
    resource "jeepney" do
      url "https://files.example/jeepney-0.9.tar.gz"
      sha256 "ddd4"
    end
  end

  resource "httpx" do
    url "https://files.example/httpx-1.0.0.tar.gz"
    sha256 "aaa1"
  end

  resource "idna" do
    url "https://files.example/idna-3.0.tar.gz"
    sha256 "bbb2"
  end

  resource "keyring" do
    url "https://files.example/keyring-25.0.tar.gz"
    sha256 "ccc3"
  end
"""
    assert expected in text
    assert "pytest" not in text
    assert "pywin32" not in text


def test_formula_command_pins_the_built_sdist_by_checksum(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lock = tmp_path / "uv.lock"
    lock.write_text(LOCK, encoding="utf-8")
    sdist = tmp_path / "youtube_manager-0.3.0.tar.gz"
    sdist.write_bytes(b"hello")

    formula.main(["--lock", str(lock), "--sdist", str(sdist), "--url", RELEASE_URL])

    text = capsys.readouterr().out
    assert 'sha256 "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"' in text
    assert f'url "{RELEASE_URL}"' in text
    assert 'resource "httpx" do' in text
