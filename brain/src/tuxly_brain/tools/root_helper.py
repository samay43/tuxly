"""Asks the helper in brain/helper to make a change as root.

The helper is started through pkexec. The system itself asks for the password, so it never
passes through Tuxly.
"""

import json
import os
import subprocess
from dataclasses import dataclass
from typing import Any

from .base import NothingDone, ToolFailed
from .redact import redact
from .runner import environment

VERSION = 2
PKEXEC = "/usr/bin/pkexec"
HELPER = "/usr/local/libexec/tuxly-helper"
INSTALL_HINT = "The steps are in brain/README.md, under 'Setting up changes that need root'."


@dataclass(frozen=True)
class Reply:
    """`backup` is where the helper put the old version of a file it replaced."""

    message: str = ""
    backup: str | None = None


def ask_helper(action: str, **fields: Any) -> Reply:
    """Make one change as root. Raises ToolFailed if that didn't work."""
    if not os.path.exists(HELPER):
        raise NothingDone(
            f"Nothing was changed: Tuxly's helper for root changes is not installed. {INSTALL_HINT}"
        )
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
        raise NothingDone(f"Nothing was changed: could not start pkexec: {error}") from error
    if done.returncode == 126:
        raise NothingDone("Nothing was changed: the password window was closed.")
    if done.returncode == 127:
        raise NothingDone(
            "Nothing was changed: the system did not give permission. The password may have been "
            "wrong, or this account may not be an administrator."
        )
    if done.returncode != 0:
        # The helper itself always ends with 0, so it was killed or crashed.
        raise ToolFailed(
            "Tuxly's helper ended unexpectedly, so a part of the change may be done. "
            f"{redact(done.stderr.strip())[-500:]}".strip()
        )
    try:
        reply = json.loads(done.stdout)
        status, message = reply["status"], redact(reply["message"])
    except (ValueError, KeyError, TypeError):
        raise ToolFailed(
            "The helper gave no clear answer. Check whether the change was made."
        ) from None
    if status == "ok":
        return Reply(message, reply.get("backup"))
    if status == "outdated":
        raise NothingDone(f"Nothing was changed: Tuxly's helper must be updated. {INSTALL_HINT}")
    if status == "refused":
        raise NothingDone(f"Nothing was changed: Tuxly's helper refused. {message}")
    raise ToolFailed(f"The change failed. {message}")
