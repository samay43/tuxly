"""Installs packages from PyPI, npm and crates.io, always for the user only."""

import json
import re
import shlex
from pathlib import Path
from typing import Any

from .base import Change, ChangeTool, Effect, ToolFailed, ToolInputError, ToolRefused
from .changing import REASON, commands_change, home, home_path, is_hidden, short
from .runner import is_there, run_command

MAX_PACKAGES = 10
_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?"
_VERSION = r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,50}"
# Only names from the public registry. No files, folders, web addresses or options.
PACKAGES = {
    "pip": re.compile(rf"{_NAME}(?:\[[A-Za-z0-9,._-]{{1,100}}\])?(?:==({_VERSION}))?"),
    "npm": re.compile(rf"(?:@[a-z0-9][a-z0-9._-]{{0,98}}/)?{_NAME}(?:@{_VERSION})?"),
    "cargo": re.compile(rf"{_NAME}(?:@{_VERSION})?"),
}
SOURCES = {"pip": "PyPI", "npm": "npm", "cargo": "crates.io"}
WARNING = (
    "Anyone can publish there, and these packages can run their own code while they are being "
    "installed, with access to your files. Check that the names are spelled correctly."
)
# Asks the system's Python, because Tuxly's own runs in a virtual environment.
PIP_IS_BLOCKED = (
    "import os, sysconfig; "
    "print(os.path.exists(os.path.join(sysconfig.get_path('stdlib'), 'EXTERNALLY-MANAGED')))"
)
PYTHON = "/usr/bin/python3"
# Debian and Ubuntu leave this out of Python until python3-venv is installed.
VENV_WORKS = "import ensurepip, venv"
# Prints where this Python lives, and the versions of everything that is installed for it.
PIP_VERSIONS = """
import json, re, sys
from importlib import metadata
versions = {}
for package in metadata.distributions():
    if name := package.metadata["Name"]:
        versions.setdefault(re.sub("[-_.]+", "-", name).lower(), package.version)
print(json.dumps([sys.prefix, versions]))
"""
EXACT_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+)*")


def _check_packages(manager: str, packages: Any) -> list[str]:
    if not isinstance(packages, list) or not 1 <= len(packages) <= MAX_PACKAGES:
        raise ToolInputError(f"packages must be a list of 1 to {MAX_PACKAGES} names")
    for name in packages:
        if not isinstance(name, str) or not PACKAGES[manager].fullmatch(name):
            raise ToolInputError(
                f"each package must be a plain name from {SOURCES[manager]}, if needed with a "
                "version. Files, web addresses and options can't be used"
            )
    return packages


def _check_new_environment(folder: Path) -> None:
    """Python would also make an environment around files that are already in the folder."""
    if not folder.exists() or (folder.is_dir() and not any(folder.iterdir())):
        return
    if (folder / "bin" / "python").exists():
        raise ToolRefused(f"{short(folder)} has become a virtual environment in the meantime.")
    raise ToolRefused(f"{short(folder)} exists and is not a virtual environment.")


def _pip(packages: list[str], environment: str) -> tuple[list[list[str]], str]:
    if environment:
        folder = home_path(environment)
        # The environment itself is often called .venv, so only the folders above it count.
        if folder == home() or is_hidden(folder.parent):
            raise ToolRefused("a virtual environment can't go into a hidden folder.")
        python = folder / "bin" / "python"
        install = [str(python), "-m", "pip", "install", *packages]
        where = f"into the virtual environment {short(folder)}"
        if python.exists():
            return [install], where
        _check_new_environment(folder)
        return [[PYTHON, "-m", "venv", str(folder)], install], f"{where}, which is created first"
    if run_command([PYTHON, "-c", PIP_IS_BLOCKED]).stdout.strip() != "False":
        raise ToolFailed(
            "Nothing was changed: this distribution doesn't let pip install packages outside a "
            "virtual environment. Give a folder for one in `environment`, such as "
            "~/Projects/example/.venv for a project or ~/venvs/example for a tool."
        )
    return [[PYTHON, "-m", "pip", "install", "--user", *packages]], "for your user, in ~/.local"


def developer_packages(
    manager: str, packages: list[str], reason: str, environment: str = ""
) -> Change:
    if not isinstance(manager, str) or manager not in PACKAGES:
        raise ToolInputError(f"manager must be one of: {', '.join(PACKAGES)}")
    packages = _check_packages(manager, packages)
    if environment and manager != "pip":
        raise ToolInputError("environment is only for pip")
    if manager == "pip":
        commands, where = _pip(packages, environment)
    elif manager == "npm":
        # Without --prefix, npm may use a folder that belongs to the system and ask for sudo.
        prefix = str(home() / ".local")
        commands = [["npm", "install", "--global", "--prefix", prefix, "--", *packages]]
        where = "for your user, in ~/.local"
    else:
        commands = [["cargo", "install", "--locked", "--", *packages]]
        where = "for your user, in ~/.cargo, after compiling them, which can take minutes"

    def check() -> None:
        # The user can put something into the folder while deciding.
        if len(commands) > 1:
            _check_new_environment(home_path(environment))

    return commands_change(
        commands,
        f"Installs {', '.join(packages)} from {SOURCES[manager]} {where}. {WARNING}",
        "medium",
        reason,
        check=check,
    )


# What is installed, by name.
Versions = dict[str, str]


def _split(manager: str, package: str) -> tuple[str, str]:
    """Return the name and the version that was asked for, which is empty if none was."""
    if manager == "pip":
        name, _, version = package.partition("==")
        # pip treats Foo.Bar and foo-bar as the same name.
        return re.sub("[-_.]+", "-", name.partition("[")[0]).lower(), version
    # An npm name can start with "@".
    name, _, version = package[1:].partition("@")
    return package[0] + name, version


def _pip_versions(python: str, environment: Path | None) -> Versions:
    # -B keeps Python from writing its own cache files.
    result = run_command([python, "-B", "-c", PIP_VERSIONS], user_path=True)
    try:
        prefix, versions = json.loads(result.stdout)
    except ValueError:
        raise ToolFailed(f"{python} doesn't work. {result.note}".strip()) from None
    if environment is not None and Path(prefix).resolve() != environment.resolve():
        raise ToolFailed(f"{python} doesn't belong to {short(environment)}.")
    return versions


def _npm_versions(names: list[str]) -> Versions:
    # Read directly, because npm writes a log file each time it runs.
    versions: Versions = {}
    for name in names:
        file = home() / ".local/lib/node_modules" / name / "package.json"
        try:
            versions[name] = str(json.loads(file.read_text("utf-8"))["version"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise ToolFailed(f"{short(file)} can't be read: {error}") from None
    return versions


def _cargo_versions() -> Versions:
    result = run_command(["cargo", "install", "--list"], user_path=True)
    if result.returncode != 0:
        raise ToolFailed(f"cargo can't list what is installed. {result.note}".strip())
    return dict(re.findall(r"^(\S+) v([^\s:]+)", result.stdout, re.M))


def _fits(wanted: str, version: str) -> bool:
    """Is this the version that was asked for? Ranges and names such as "latest" always fit."""
    if not EXACT_VERSION.fullmatch(wanted):
        return True
    # 25.1 also stands for 25.1.0, and in npm and cargo for 25.1.3.
    return version == wanted or version.startswith(f"{wanted}.") or wanted == f"{version}.0"


def _undo_commands(manager: str, python: str) -> tuple[str, str, str]:
    """How to remove packages, how to install them, and what goes before a version."""
    prefix = f"--prefix {shlex.quote(str(home() / '.local'))}"
    pip = f"{shlex.quote(python)} -m pip"
    return {
        "pip": (f"{pip} uninstall", f"{pip} install", "=="),
        "npm": (f"npm uninstall --global {prefix}", f"npm install --global {prefix}", "@"),
        "cargo": ("cargo uninstall", "cargo install --locked", "@"),
    }[manager]


def _installed(manager: str, packages: list[str], environment: str = "") -> Effect:
    wanted = dict(_split(manager, package) for package in packages)
    folder = home_path(environment) if environment else None
    python = str(folder / "bin" / "python") if folder else PYTHON
    # An environment that is made with it. Its folder can be there already, if it is empty.
    is_new = folder is not None and not Path(python).exists()
    folder_was_there = folder is not None and folder.exists()

    def versions() -> Versions:
        if manager == "pip":
            return _pip_versions(python, folder)
        return _npm_versions(list(wanted)) if manager == "npm" else _cargo_versions()

    problem = ""
    if manager != "pip" and not is_there(manager, user_path=True):
        problem = f"{manager} is not installed."
    elif is_new and run_command([PYTHON, "-c", VENV_WORKS]).returncode != 0:
        problem = (
            "Python can't create virtual environments here yet. On Ubuntu and Debian, that needs "
            "the package python3-venv."
        )
    before: Versions = {} if is_new or problem else versions()

    def check(result: str) -> None:
        now = versions()
        missing = [name for name in wanted if name not in now]
        if missing:
            raise ToolFailed(f"This is not installed: {', '.join(missing)}.")
        for name, version in wanted.items():
            if not _fits(version, now[name]):
                raise ToolFailed(f"{name} has version {now[name]} instead of {version}.")

    def undo_packages(new: list[str], old: list[str]) -> str:
        remove, install, at = _undo_commands(manager, python)
        commands = []
        if new:
            commands.append(f"`{remove} {' '.join(new)}`")
        if old:
            commands.append(f"`{install} {' '.join(f'{name}{at}{before[name]}' for name in old)}`")
        return f"run {' and '.join(commands)}"

    def undo_now(old_version: str | None) -> str:
        if folder and is_new:
            return undo if folder.exists() and any(folder.iterdir()) else ""
        now = versions()
        # With pip, this also has what the packages needed themselves.
        new = sorted(now.keys() - before.keys())
        old = sorted(name for name in before if now.get(name) != before[name])
        return undo_packages(new, old) if new or old else ""

    if folder and is_new:
        undo = f"{'empty' if folder_was_there else 'delete'} the folder {short(folder)}"
    else:
        undo = undo_packages(
            [name for name in wanted if name not in before],
            [name for name in wanted if name in before],
        )
        if manager == "pip":
            undo += ", and the same for what else is installed or updated with it"
    where = f"into {short(folder)}" if folder else "for your user"
    there = f"in {short(folder)}, and its Python works" if folder else "for your user"
    return Effect(
        action=f"install {', '.join(packages)} with {manager} {where}",
        expected=f"{', '.join(packages)} {'is' if len(packages) == 1 else 'are'} installed {there}",
        undo=undo,
        check=check,
        undo_now=undo_now,
        problem=problem,
    )


TOOL = ChangeTool(
    name="developer_packages",
    description=(
        "Install packages from PyPI (pip), npm or crates.io (cargo), for this user only and never "
        "for the whole system. Prefer system_packages or Flathub when they have the same program. "
        "The person is warned that such packages can run their own code."
    ),
    progress="preparing to install developer packages",
    finished="installed developer packages",
    input_schema={
        "type": "object",
        "properties": {
            "manager": {"type": "string", "enum": list(PACKAGES)},
            "packages": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": MAX_PACKAGES,
                "description": 'Names, if needed with a version: ["black==25.1.0"] for pip, '
                '["typescript@5"] for npm and cargo.',
            },
            "environment": {
                "type": "string",
                "description": (
                    "Only for pip: the folder of a virtual environment in the home folder, created "
                    "if needed. Needed on Ubuntu and Debian, and best for a project."
                ),
                "default": "",
            },
            "reason": REASON,
        },
        "required": ["manager", "packages", "reason"],
        "additionalProperties": False,
    },
    plan=developer_packages,
    effect=_installed,
)
