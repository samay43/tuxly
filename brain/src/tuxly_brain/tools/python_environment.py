"""Looks whether a Python virtual environment can still work, without running anything in it."""

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from .inside_folder import NotRead, kind, open_folder, read_file
from .scan import display_path

SETTINGS = "pyvenv.cfg"
MAX_SETTINGS = 16 * 1024
MAX_LINKS = 10
MAX_ENTRIES = 200
MAX_PATH = 300
# Where interpreters live, apart from the home folder. Looking anywhere else could, for example,
# connect to another computer, and only because a link in the folder says so.
SYSTEM_FOLDERS = ("/usr/", "/bin/", "/opt/", "/nix/store/", "/home/linuxbrew/")
INTERPRETER = re.compile(r"python(\d+(?:\.\d+)?)?")

REPAIR = (
    "It can't be repaired in place. The usual way is to delete or rename this folder, make a new "
    "environment, and install the project's packages again."
)


@dataclass(frozen=True)
class Environment:
    """`state` says whether it works, and `text` why.

    Both are Tuxly's own words. `interpreter` is a path from the environment's files, so it must be
    shown as data.
    """

    state: str
    text: str
    settings_read: bool = False
    interpreter: str = ""


def _settings(text: str) -> dict[str, str]:
    pairs = (line.partition("=") for line in text.splitlines())
    return {name.strip().lower(): value.strip() for name, _, value in pairs}


def _short_version(text: str) -> str:
    found = re.match(r"(\d{1,2}\.\d{1,3})(?!\d)", text)
    return found[1] if found else ""


def _interpreter(folder: int, path: Path) -> tuple[str, str]:
    """Follow bin/python by hand. Returns what it is, and the file outside if it leads there."""
    try:
        with open_folder(folder, ["bin"]) as programs:
            name = "python" if kind(programs, "python") else "python3"
            for _ in range(MAX_LINKS):
                found = kind(programs, name)
                if found is None:
                    return "missing", ""
                if found == stat.S_IFREG:
                    return "own", ""
                if found != stat.S_IFLNK:
                    return "strange", ""
                target = os.readlink(name, dir_fd=programs)
                if "/" in target:
                    return "outside", str(path / "bin" / target)
                name = target
    except FileNotFoundError:
        return "missing", ""
    except OSError:
        pass
    return "strange", ""


def _place(target: str, project: Path) -> str | None:
    """The path to look at, or None if it is not one where an interpreter would be.

    It comes from the environment's files, so it could be anything, also a sentence.
    """
    target = os.path.normpath(target)
    if len(target) > MAX_PATH or not re.fullmatch(r"[\w./+-]+", target):
        return None
    if not INTERPRETER.fullmatch(os.path.basename(target)):
        return None
    if Path(target).is_relative_to(project):
        return None
    homes = {str(Path.home()), str(Path.home().resolve())}
    allowed = (*SYSTEM_FOLDERS, *(f"{home}/" for home in homes))
    return target if target.startswith(allowed) else None


def find_interpreter(target: str) -> str | None:
    """Where this interpreter really is, or None if there is none. Raises OSError in doubt."""
    try:
        info = os.stat(target)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise OSError("not an ordinary file")
    return os.path.realpath(target)


def _library_versions(folder: int) -> set[str]:
    """The Python versions that packages are installed for."""
    found = set()
    try:
        with open_folder(folder, ["lib"]) as library, os.scandir(library) as entries:
            for _, entry in zip(range(MAX_ENTRIES), entries, strict=False):
                if match := re.fullmatch(r"python(\d+\.\d+)t?", entry.name):
                    found.add(match[1])
    except OSError:
        pass
    return found


def check_environment(folder: int, path: Path, project: Path) -> Environment | None:
    """Look at the open folder at `path`. Returns None if it is not a virtual environment."""
    try:
        text = read_file(folder, SETTINGS, MAX_SETTINGS)
    except NotRead as reason:
        return Environment("unknown", f"Its {SETTINGS} was not read: {reason}.")
    if text is None:
        return None
    settings = _settings(text)
    made_for = _short_version(settings.get("version") or settings.get("version_info") or "")
    made = f"It was made for Python {made_for}. " if made_for else ""

    def result(state: str, why: str, interpreter: str = "") -> Environment:
        repair = f" {REPAIR}" if state == "broken" else ""
        return Environment(state, f"{made}{why}{repair}", True, display_path(interpreter))

    what, where = _interpreter(folder, path)
    if what == "missing":
        return result("broken", "There is no Python in its bin folder.")
    if what == "strange":
        return result("unknown", "Its bin/python is not something that Tuxly can follow.")
    if what == "own":
        # A copy still needs the library of the Python that it was copied from.
        where = os.path.join(settings.get("home", ""), f"python{made_for}")
    place = _place(where, project)
    if place is None:
        return result("unknown", "Its Python is in an unusual place, so Tuxly didn't look there.")
    try:
        found = find_interpreter(place)
    except OSError:
        return result("unknown", "Tuxly can't see whether its Python is still there.", place)
    if found is None:
        return result("broken", "The Python that it needs is not on this computer any more.", place)
    real = INTERPRETER.fullmatch(os.path.basename(found))
    now = _short_version(real[1] or "") if real else ""
    packages = _library_versions(folder)
    if now and packages and now not in packages:
        old = ", ".join(sorted(packages))
        return result(
            "broken",
            f"Its Python is version {now} now, but its packages were installed for {old}, so they "
            "are not found.",
            place,
        )
    made_at = settings.get("command", "")
    places = {str(path), str(path.resolve())}
    if " -m venv " in made_at and not made_at.endswith(tuple(f" {place}" for place in places)):
        return result(
            "maybe broken",
            "It was made in another folder and then moved or copied. Its Python is there, but "
            "commands in its bin folder, such as pip, can still point to the old place.",
            place,
        )
    sure = "" if now and packages else " Tuxly can't tell whether the versions fit."
    return result(
        "no problem found", f"Its Python is on this computer. It was not run.{sure}", place
    )
