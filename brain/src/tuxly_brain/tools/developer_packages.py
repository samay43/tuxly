"""Installs packages from PyPI, npm and crates.io, always for the user only."""

import re
from typing import Any

from .base import Change, ChangeTool, ToolFailed, ToolInputError, ToolRefused
from .changing import REASON, commands_change, home, home_path, is_hidden, short
from .runner import run_command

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
        if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
            raise ToolRefused(f"{short(folder)} exists and is not a virtual environment.")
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
    return commands_change(
        commands,
        f"Installs {', '.join(packages)} from {SOURCES[manager]} {where}. {WARNING}",
        "medium",
        reason,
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
)
