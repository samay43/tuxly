"""The checked table of everyday names, against the real repositories and Flathub."""

import gzip
import platform
import re
import time
import urllib.request

import pytest

from tuxly_brain.tools import ToolFailed, flathub, run_tool, software, system_packages
from tuxly_brain.tools.runner import run_command
from tuxly_brain.tools.vendor_repositories import REPOSITORIES

TRIES = 4


def _again(function, *arguments):
    """A website can be unreachable for a moment, which says nothing about the table."""
    for attempt in range(1, TRIES + 1):
        try:
            return function(*arguments)
        except (OSError, ToolFailed):
            if attempt == TRIES:
                raise
            time.sleep(5 * attempt)


@pytest.mark.parametrize(
    "app",
    [app for app in software.APPS if app.package and not app.repository],
    ids=lambda a: a.title,
)
def test_the_distribution_has_these_itself(app, ran, distribution):
    found = software.packages([app.package])[app.package]
    assert re.search(r"\d", found.version) and found.summary
    assert found.download > 0
    if distribution == "fedora":
        assert found.source in system_packages.OWN_SOURCES["fedora"]
    else:
        assert "ubuntu.com/ubuntu" in found.source
    text = run_tool("find_software", {"query": app.title}).text
    assert f'package "{app.package}"' in text and found.version in text


def _vendor_has(app, distribution) -> bool:
    """Ask the vendor's repository itself. It isn't set up here, and nothing is installed."""
    if distribution == "fedora":
        url = REPOSITORIES[app.repository]["dnf"][0].replace("$basearch", platform.machine())
        query = ["dnf", f"--repofrompath=vendor,{url}", "--repo=vendor", "repoquery"]
        result = run_command([*query, "--queryformat=%{name}\\n", app.package], 60)
        if result.returncode != 0:
            raise ToolFailed(result.note)
        return app.package in result.stdout.split()
    url = REPOSITORIES[app.repository]["apt-get"][0].rstrip("/")
    with urllib.request.urlopen(
        f"{url}/dists/stable/main/binary-amd64/Packages.gz", timeout=60
    ) as response:
        records = gzip.decompress(response.read()).decode()
    return f"\nPackage: {app.package}\n" in f"\n{records}"


@pytest.mark.parametrize(
    "app", [app for app in software.APPS if app.repository], ids=lambda a: a.title
)
def test_the_vendor_has_these(app, distribution):
    assert _again(_vendor_has, app, distribution)


def test_the_distribution_does_not_have_the_others(recorder):
    """Otherwise its own package should be preferred, and `why` would be wrong."""
    others = [app.package for app in software.APPS if app.repository]
    assert "vlc" in software.packages(["vlc"])
    assert software.packages(["discord", "spotify-client", "zoom-client", *others]) == {}


@pytest.mark.parametrize("app", [app for app in software.APPS if app.app_id], ids=lambda a: a.title)
def test_flathub_has_these(app):
    text = _again(flathub.about, app.app_id)
    assert re.search(r"^Version: \d\S+\. Download: [\d.]+ MiB\.", text), text
    assert "Size once installed: " in text and "unknown" not in text
