"""Checks that every package in the list of app alternatives exists where the list says.

It asks Flathub, Fedora and Ubuntu about each ID, in the newest stable Fedora and the newest Ubuntu
LTS. It installs and downloads no package.

Exit code: 0 if everything was found, 1 if the list is wrong, 2 if a source could not be asked.
"""

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / "brain" / "src"))

from tuxly_brain.tools.alternatives import (  # noqa: E402
    WindowsApp,
    load_alternatives,
    parse_alternatives,
)

FLATHUB = "https://flathub.org/api/v2"
FEDORA_RELEASES = "https://bodhi.fedoraproject.org/releases/?state=current&rows_per_page=100"
FEDORA = "https://mdapi.fedoraproject.org"
UBUNTU = "https://api.launchpad.net/1.0/ubuntu"
TIMEOUT = 30
PAUSES = (2, 5, 15)  # Seconds before asking again when a source doesn't answer.
AT_ONCE = 4  # Questions to one source at the same time.
NO_SUCH_NAME = "tuxly-no-such-package"


class SourceDown(Exception):
    """A source gave no usable answer. That says nothing about the packages."""


def ask(url: str, missing: int | None = None) -> Any:
    """The JSON at this address, or None if the source answers with the code for "not there"."""
    problem = ""
    for pause in (0, *PAUSES):
        time.sleep(pause)
        request = urllib.request.Request(url, headers={"User-Agent": "tuxly"})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            error.close()
            if error.code == missing:
                return None
            problem = f"it answered with error {error.code}"
        except (OSError, HTTPException, ValueError) as error:
            problem = str(error) or type(error).__name__
    raise SourceDown(f"{url}: {problem}")


@dataclass(frozen=True)
class Source:
    """Where packages are looked up. `find` returns None, or what is wrong with a package."""

    name: str
    known: str  # A package that is certainly there.
    find: Callable[[str, bool], str | None]


def flathub() -> Source:
    def find(app_id: str, verified: bool) -> str | None:
        app = ask(f"{FLATHUB}/appstream/{quote(app_id)}", missing=404)
        if app is None:
            return "is not on Flathub"
        if not isinstance(app, dict) or app.get("id") != app_id:
            raise SourceDown(f"it gave no clear answer about {app_id}")
        if ask(f"{FLATHUB}/eol/message/{quote(app_id)}") is not None:
            return "gets no more updates on Flathub"
        status = ask(f"{FLATHUB}/verification/{quote(app_id)}/status")
        if not isinstance(status, dict) or not isinstance(status.get("verified"), bool):
            raise SourceDown(f"it gave no clear answer about {app_id}")
        if status["verified"] != verified:
            now = "verified" if status["verified"] else "not verified"
            return f"is {now} on Flathub, but the list says otherwise"
        return None

    return Source("Flathub", "org.mozilla.firefox", find)


def newest(versions: Iterable[str]) -> str:
    try:
        return max(versions, key=lambda version: [int(part) for part in version.split(".")])
    except ValueError:
        raise SourceDown("it gave no clear answer about its releases") from None


def fedora() -> Source:
    try:
        releases = ask(FEDORA_RELEASES)["releases"]
        version = newest(r["version"] for r in releases if r["id_prefix"] == "FEDORA")
    except (KeyError, TypeError):
        raise SourceDown("it gave no clear answer about its releases") from None

    def find(name: str, verified: bool) -> str | None:
        # 400 is also its answer for a release that it doesn't know. `check` notices that.
        package = ask(f"{FEDORA}/f{version}/pkg/{quote(name, safe='')}", missing=400)
        if package is None:
            return f"is not in Fedora {version}"
        if not isinstance(package, dict) or "repo" not in package:
            raise SourceDown(f"it gave no clear answer about {name}")
        return None

    return Source(f"Fedora {version}", "bash", find)


def ubuntu() -> Source:
    try:
        series = {
            entry["version"]: entry["name"]
            for entry in ask(f"{UBUNTU}/series")["entries"]
            # An LTS release comes out in April of every even year.
            if entry["supported"] is True and re.fullmatch(r"\d*[02468]\.04", entry["version"])
        }
        version = newest(series)
    except (KeyError, TypeError):
        raise SourceDown("it gave no clear answer about its releases") from None

    def find(name: str, verified: bool) -> str | None:
        query = {
            "ws.op": "getPublishedBinaries",
            "binary_name": name,
            "exact_match": "true",
            "status": "Published",
            "distro_arch_series": f"{UBUNTU}/{series[version]}/amd64",
        }
        try:
            found = ask(f"{UBUNTU}/+archive/primary?{urlencode(query)}")["entries"]
            versions = [
                entry["binary_package_version"]
                for entry in found
                if entry["binary_package_name"] == name
            ]
        except (KeyError, TypeError):
            raise SourceDown(f"it gave no clear answer about {name}") from None
        if not versions:
            return f"is not in Ubuntu {version} LTS"
        # Such as 1:1snap1-0ubuntu9.1 of firefox.
        if any(re.match(r"(?:\d+:)?\d+snap\d", found) for found in versions):
            return f"only fetches a snap in Ubuntu {version} LTS"
        return None

    return Source(f"Ubuntu {version} LTS", "bash", find)


SOURCES = {"flathub": flathub, "dnf": fedora, "apt": ubuntu}
Package = tuple[str, bool]


def packages(apps: Iterable[WindowsApp], key: str) -> dict[Package, list[str]]:
    """Every ID for one source, with the entries that have it."""
    found: dict[Package, list[str]] = {}
    for app in apps:
        for item in app.alternatives:
            if name := getattr(item, key):
                verified = item.verified if key == "flathub" else False
                where = f"{app.category}, {app.app} ({item.name})"
                found.setdefault((name, verified), []).append(where)
    return found


def check(key: str, wanted: dict[Package, list[str]]) -> tuple[list[str], str]:
    """Look up the packages of one source. Returns what is wrong, and why it stopped, if it did."""
    wrong = []
    try:
        source = SOURCES[key]()

        def make_sure() -> None:
            """A source that says yes or no to everything would make any answer worthless."""
            if (problem := source.find(source.known, True)) and " not in " in problem:
                raise SourceDown(f"it says that even {source.known} {problem}")
            if source.find(NO_SUCH_NAME, False) is None:
                raise SourceDown(f"it says that even {NO_SUCH_NAME} exists")

        make_sure()
        with ThreadPoolExecutor(AT_ONCE) as pool:
            questions = [pool.submit(source.find, *package) for package in wanted]
            try:
                answers = [question.result() for question in questions]
            except SourceDown:
                pool.shutdown(cancel_futures=True)
                raise
        # Only a source that still works, and says the same again, is believed.
        for package, answer in zip(wanted, answers, strict=True):
            if answer and (answer := source.find(*package)):
                make_sure()
                wrong += [f"{where}: {package[0]} {answer}" for where in wanted[package]]
    except SourceDown as error:
        return wrong, str(error)
    print(f"{source.name}: looked up {len(wanted)} packages, {len(wrong)} entries are wrong")
    return wrong, ""


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("list", type=Path, nargs="?", help="another list than Tuxly's own")
    path = parser.parse_args(arguments).list
    try:
        apps = parse_alternatives(path.read_text("utf-8")) if path else load_alternatives()
    except ValueError as error:
        print(f"WRONG     the list can't be read: {error}")
        return 1

    lists = {key: packages(apps, key) for key in SOURCES}
    with ThreadPoolExecutor(len(SOURCES)) as pool:
        results = dict(zip(lists, pool.map(check, lists, lists.values()), strict=True))
    wrong = [text for texts, _ in results.values() for text in texts]
    down = {key: problem for key, (_, problem) in results.items() if problem}
    for text in wrong:
        print(f"WRONG     {text}")
    for key, problem in down.items():
        print(f"NO ANSWER {key}: {problem}")
    if down:
        print(
            f"Network problem: the {', '.join(down)} packages could not all be checked. This "
            "doesn't mean that one is missing. Run this again later."
        )
    if wrong:
        print("The list is wrong. Fix the entries above in tools/alternatives.yaml.")
        return 1
    if down:
        return 2
    print(f"All {sum(map(len, lists.values()))} packages exist.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
