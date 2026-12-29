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
LONGEST_PAUSE = 120  # When a source asks for more, it counts as down.
AT_ONCE = 4  # Questions to one source at the same time.
NO_SUCH_NAME = "tuxly-no-such-package"


class SourceDown(Exception):
    """A source gave no usable answer. That says nothing about the packages."""


def ask(url: str, missing: int | None = None) -> Any:
    """The JSON at this address, or None if the source answers with the code for "not there"."""
    problem, asked_to_wait = "", 0
    for pause in (0, *PAUSES):
        time.sleep(max(pause, asked_to_wait))
        asked_to_wait = 0
        request = urllib.request.Request(url, headers={"User-Agent": "tuxly"})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            error.close()
            if error.code == missing:
                return None
            problem = f"it answered with error {error.code}"
            seconds = (error.headers or {}).get("Retry-After") or ""
            asked_to_wait = int(seconds) if re.fullmatch(r"[0-9]{1,9}", seconds) else 0
            if asked_to_wait > LONGEST_PAUSE:
                break
        except (OSError, HTTPException, ValueError, RecursionError) as error:
            problem = str(error) or type(error).__name__
    raise SourceDown(f"{url}: {problem}")


@dataclass(frozen=True)
class Source:
    """Where packages are looked up."""

    name: str
    known: str  # A package that is certainly there.
    find: Callable[[str], Any]  # What the source knows about a package, or None if it's missing.
    # What is wrong with a package that exists, if anything. Gets its name, what was found, and
    # whether the list calls it verified.
    flaw: Callable[[str, Any, bool], str | None] = lambda name, found, verified: None

    def problem(self, name: str, verified: bool) -> str | None:
        found = self.find(name)
        if found is None:
            return f"is not in {self.name}"
        return self.flaw(name, found, verified)

    def make_sure(self) -> None:
        """A source that says yes or no to everything would make any other answer worthless."""
        if self.find(self.known) is None:
            raise SourceDown(f"it says that even {self.known} doesn't exist")
        if self.find(NO_SUCH_NAME) is not None:
            raise SourceDown(f"it says that even {NO_SUCH_NAME} exists")


def flathub() -> Source:
    def find(app_id: str) -> Any:
        app = ask(f"{FLATHUB}/appstream/{quote(app_id, safe='')}", missing=404)
        if app is not None and (not isinstance(app, dict) or app.get("id") != app_id):
            raise SourceDown(f"it gave no clear answer about {app_id}")
        return app

    def flaw(app_id: str, app: Any, verified: bool) -> str | None:
        # An old app stays on Flathub, for example after it got a new ID.
        if ask(f"{FLATHUB}/eol/message/{quote(app_id, safe='')}") is not None:
            return "gets no more updates on Flathub"
        status = ask(f"{FLATHUB}/verification/{quote(app_id, safe='')}/status")
        if not isinstance(status, dict) or not isinstance(status.get("verified"), bool):
            raise SourceDown(f"it gave no clear answer about {app_id}")
        if status["verified"] == verified:
            return None
        return f"has `verified: {str(verified).lower()}`, but Flathub says otherwise"

    return Source("Flathub", "org.mozilla.firefox", find, flaw)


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

    def find(name: str) -> Any:
        # 400 is also its answer for a release that it doesn't know. `make_sure` notices that.
        package = ask(f"{FEDORA}/f{version}/pkg/{quote(name, safe='')}", missing=400)
        if package is not None and (not isinstance(package, dict) or "repo" not in package):
            raise SourceDown(f"it gave no clear answer about {name}")
        return package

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

    def find(name: str) -> list[str] | None:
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
        return versions or None

    def flaw(name: str, versions: Any, verified: bool) -> str | None:
        # Such as 1:1snap1-0ubuntu9.1 of firefox.
        if any(re.match(r"(?:\d+:)?\d+snap\d", version) for version in versions):
            return "only fetches a snap, which doesn't come from Ubuntu's own repositories"
        return None

    return Source(f"Ubuntu {version} LTS", "bash", find, flaw)


# By their key in the list
SOURCES = {"flathub": flathub, "dnf": fedora, "apt": ubuntu}
NAMES = {"flathub": "Flathub", "dnf": "Fedora", "apt": "Ubuntu"}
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
        source.make_sure()
        with ThreadPoolExecutor(AT_ONCE) as pool:
            questions = [pool.submit(source.problem, *package) for package in wanted]
            try:
                answers = [question.result() for question in questions]
            except SourceDown:
                pool.shutdown(cancel_futures=True)
                raise
        # Only a source that still works, and says the same again, is believed.
        for package, answer in zip(wanted, answers, strict=True):
            if answer and (answer := source.problem(*package)):
                source.make_sure()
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
    down = {NAMES[key]: problem for key, (_, problem) in results.items() if problem}
    for text in wrong:
        print(f"WRONG     {text}")
    for name, problem in down.items():
        print(f"NO ANSWER {name}: {problem}")
    if down:
        print(
            f"Network problem: the packages of {', '.join(down)} could not all be checked. This "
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
