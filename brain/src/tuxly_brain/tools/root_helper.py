"""Asks the helper in brain/helper to do something as root: make a change, or read the health of a
disk.

The helper is started through pkexec. The system itself asks for the password, so it never
passes through Tuxly.
"""

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .base import NothingDone, ToolFailed
from .redact import redact
from .runner import environment

VERSION = 4
PKEXEC = "/usr/bin/pkexec"
HELPER = "/usr/local/libexec/tuxly-helper"
# Actions that change nothing. What went wrong with them must not sound like a change.
READING = {"read_disk_health"}
INSTALL_HINT = "The steps are in brain/README.md, under 'Setting up changes that need root'."


@dataclass(frozen=True)
class Reply:
    """`backup` is where the helper put the old version of a file it replaced. `undo` is what it
    needs to put the file back, also if there was none before."""

    message: str = ""
    backup: str | None = None
    undo: str | None = None


def _nothing_done(action: str, why: str) -> NothingDone:
    done = "read" if action in READING else "changed"
    return NothingDone(f"Nothing was {done}: {why}")


def _outdated(action: str) -> NothingDone:
    return _nothing_done(action, f"Tuxly's helper must be updated. {INSTALL_HINT}")


def check_helper(action: str) -> None:
    """Raises NothingDone if the helper is missing or outdated, as far as its file shows that."""
    try:
        program = Path(HELPER).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise _nothing_done(action, f"Tuxly's helper is not installed. {INSTALL_HINT}") from None
    except OSError:
        # Not known, so the helper has to say it itself.
        return
    version = re.search(r"^VERSION = (\d+)$", program, re.MULTILINE)
    if version and int(version[1]) != VERSION:
        raise _outdated(action)


def ask_helper(action: str, **fields: Any) -> Reply:
    """Do one thing as root. Raises ToolFailed if that didn't work."""
    # Before pkexec, so that nobody types a password for nothing.
    check_helper(action)
    reading = action in READING
    request = json.dumps({"version": VERSION, "action": action, **fields})
    try:
        # No timeout: the user may take a while to type the password, and the helper has its own.
        done = subprocess.run(
            [PKEXEC, HELPER],
            input=request,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment(),
            check=False,
        )
    except OSError as error:
        raise _nothing_done(action, f"could not start pkexec: {error}") from error
    if done.returncode == 126:
        raise _nothing_done(action, "the password window was closed.")
    if done.returncode == 127:
        raise _nothing_done(
            action,
            "the system did not give permission. The password may have been wrong, or this account "
            "may not be an administrator.",
        )
    if done.returncode != 0:
        # The helper itself always ends with 0, so it was killed or crashed.
        doubt = "" if reading else ", so a part of the change may be done"
        raise ToolFailed(
            f"Tuxly's helper ended unexpectedly{doubt}. "
            f"{redact(done.stderr.strip())[-500:]}".strip()
        )
    try:
        reply = json.loads(done.stdout)
        status, message = reply["status"], redact(reply["message"])
    except (ValueError, KeyError, TypeError):
        advice = "" if reading else " Check whether the change was made."
        raise ToolFailed(f"The helper gave no clear answer.{advice}") from None
    if status == "ok":
        return Reply(message, reply.get("backup"), reply.get("undo"))
    if status == "outdated":
        raise _outdated(action)
    if status == "refused":
        raise _nothing_done(action, f"Tuxly's helper refused. {message}")
    if status == "unfinished":
        raise ToolFailed(message)
    raise ToolFailed(message if reading else f"The change failed. {message}")
