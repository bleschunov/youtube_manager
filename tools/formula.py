"""Write the Homebrew formula for a release of youtube-manager.

The formula installs the release's sdist into a virtualenv. Homebrew installs every package
with `--no-deps`, so each runtime dependency pinned in `uv.lock` becomes a `resource`;
dependencies only one platform needs go under `on_macos` or `on_linux`.

    uv run python tools/formula.py --sdist dist/youtube_manager-X.tar.gz --url URL > formula.rb
"""

import argparse
import hashlib
import tomllib
from pathlib import Path

from packaging.markers import Marker
from pydantic import BaseModel

PROJECT = "youtube-manager"
PYTHON = "python@3.14"
PYTHON_VERSION = "3.14"

# Marker environments of the Homebrew Python the formula installs with.
PLATFORMS = {
    platform: {
        "sys_platform": sys_platform,
        "platform_system": system,
        "os_name": "posix",
        "implementation_name": "cpython",
        "platform_python_implementation": "CPython",
        "python_version": PYTHON_VERSION,
        "python_full_version": f"{PYTHON_VERSION}.0",
    }
    for platform, sys_platform, system in (
        ("macos", "darwin", "Darwin"),
        ("linux", "linux", "Linux"),
    )
}

RESOURCE = """\
{indent}resource "{name}" do
{indent}  url "{url}"
{indent}  sha256 "{sha256}"
{indent}end
"""

TEMPLATE = """\
class YoutubeManager < Formula
  include Language::Python::Virtualenv

  desc "Channel manifests with import, plan and apply for YouTube"
  homepage "https://github.com/bleschunov/youtube_manager"
  url "{url}"
  sha256 "{sha256}"

  depends_on "rust" => :build
  depends_on "{python}"
{resources}
  def install
    virtualenv_install_with_resources
  end

  test do
    assert_match version.to_s, shell_output("#{{bin}}/youtube-manager --version")
  end
end
"""


class Dependency(BaseModel):
    """A package a locked package requires, perhaps only where `marker` holds."""

    name: str
    marker: str | None = None


class Sdist(BaseModel):
    """Where a locked package's source distribution is and its checksum."""

    url: str
    hash: str


class Package(BaseModel):
    """A package pinned in `uv.lock`."""

    name: str
    dependencies: list[Dependency] = []
    sdist: Sdist | None = None


class Lock(BaseModel):
    """The packages of `uv.lock`."""

    package: list[Package]


def render(lock: str, url: str, sha256: str) -> str:
    """Return the formula installing the sdist at `url` with the dependencies in `lock`."""
    locked = Lock.model_validate(tomllib.loads(lock))
    packages = {package.name: package for package in locked.package}
    needed = {platform: _runtime_closure(packages, env) for platform, env in PLATFORMS.items()}
    everywhere = set.intersection(*needed.values())
    blocks = []
    for platform, names in needed.items():
        only_here = sorted(names - everywhere)
        if only_here:
            inner = "\n".join(_resource(packages[name], "    ") for name in only_here)
            blocks.append(f"  on_{platform} do\n{inner}  end\n")
    blocks += [_resource(packages[name], "  ") for name in sorted(everywhere)]
    resources = "".join(f"\n{block}" for block in blocks)
    return TEMPLATE.format(url=url, sha256=sha256, python=PYTHON, resources=resources)


def _runtime_closure(packages: dict[str, Package], env: dict[str, str]) -> set[str]:
    """Names of the packages the project needs at run time in the marker environment `env`."""
    needed: set[str] = set()
    pending = [PROJECT]
    while pending:
        for dependency in packages[pending.pop()].dependencies:
            if dependency.name in needed:
                continue
            if dependency.marker and not Marker(dependency.marker).evaluate(env):
                continue
            needed.add(dependency.name)
            pending.append(dependency.name)
    return needed


def _resource(package: Package, indent: str) -> str:
    if package.sdist is None:
        msg = f"{package.name} has no sdist in uv.lock; Homebrew builds resources from source"
        raise ValueError(msg)
    digest = package.sdist.hash.removeprefix("sha256:")
    return RESOURCE.format(indent=indent, name=package.name, url=package.sdist.url, sha256=digest)


def main(argv: list[str] | None = None) -> None:
    """Print the formula for the sdist given on the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdist", type=Path, required=True, help="the release's sdist")
    parser.add_argument("--url", required=True, help="where the release serves the sdist")
    parser.add_argument("--lock", type=Path, default=Path("uv.lock"), help="the uv lockfile")
    args = parser.parse_args(argv)
    sha256 = hashlib.sha256(args.sdist.read_bytes()).hexdigest()
    print(render(args.lock.read_text(encoding="utf-8"), args.url, sha256), end="")  # noqa: T201


if __name__ == "__main__":
    main()
