"""Finds the user's own key for the Claude API."""

import os
from pathlib import Path

VARIABLE = "ANTHROPIC_API_KEY"

_PROJECT = Path(__file__).resolve().parents[4]
# Only the file in Tuxly's own folder. One in the folder where Tuxly was started could belong to
# another project, and charge someone else.
ENV_FILE = _PROJECT / ".env" if (_PROJECT / "brain" / "pyproject.toml").is_file() else None


def _from_file() -> str:
    try:
        text = ENV_FILE.read_text("utf-8") if ENV_FILE else ""
    except (OSError, UnicodeDecodeError):
        return ""
    found = ""
    for line in text.splitlines():
        name, _, value = line.strip().removeprefix("export ").partition("=")
        if name.strip() == VARIABLE:
            found = value.split(" #")[0].strip().strip("\"'")
    return found


def find_key() -> str:
    """The key from the environment or else from .env, or an empty text.

    It is taken out of the environment, because every program that Tuxly starts would get it too,
    such as the installer of a Python package.
    """
    return os.environ.pop(VARIABLE, "").strip() or _from_file()
