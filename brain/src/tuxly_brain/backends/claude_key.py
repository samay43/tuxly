"""Finds the user's own key for the Claude API."""

import os
import shlex
from pathlib import Path

VARIABLE = "ANTHROPIC_API_KEY"

_PROJECT = Path(__file__).resolve().parents[4]
# Only the file in Tuxly's own folder. One in the folder where Tuxly was started could belong to
# another project, and charge someone else.
ENV_FILE = _PROJECT / ".env" if (_PROJECT / "brain" / "pyproject.toml").is_file() else None


def take_key() -> str:
    """The key from the environment, or an empty text.

    It is taken out, so that no program that Tuxly starts can get it from there.
    """
    return os.environ.pop(VARIABLE, "").strip()


def key_from_file() -> tuple[str, str]:
    """The key from .env, and a warning for the user. Both can be empty."""
    if ENV_FILE is None:
        return "", ""
    try:
        text = ENV_FILE.read_text("utf-8")
        private = not ENV_FILE.stat().st_mode & 0o077
    except FileNotFoundError:
        return "", ""
    except OSError as error:
        return "", f"{ENV_FILE} can't be read, so no API key from it is used: {error.strerror}"
    except UnicodeDecodeError:
        return "", f"{ENV_FILE} isn't a text file, so no API key from it is used."
    found = ""
    for line in text.splitlines():
        name, _, value = line.strip().removeprefix("export ").partition("=")
        if name.strip() == VARIABLE:
            found = value.split(" #")[0].strip().strip("\"'")
    if not found or private:
        return found, ""
    return found, (
        f"The permissions of {ENV_FILE} don't keep other users of this computer away from your "
        f"API key. To change that, run: chmod 600 {shlex.quote(str(ENV_FILE))}"
    )
