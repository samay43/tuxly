"""Asks the helper in brain/helper to make a change as root.

The helper is started through pkexec. The system itself asks for the password, so it never
passes through Tuxly.
"""

import json
import os
import subprocess
from typing import Any

from .base import ToolFailed
from .redact import redact

VERSION = 1
PKEXEC = "/usr/bin/pkexec"
HELPER = "/usr/local/libexec/tuxly-helper"
INSTALL_HINT = "The steps are in brain/README.md, under 'Setting up changes that need root'."


def ask_helper(action: str, **fields: Any) -> str:
    """Make one change and return a message about the result. Raises ToolFailed."""
    if not os.path.exists(HELPER):
        raise ToolFailed(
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
            check=False,
        )
    except OSError as error:
        raise ToolFailed(f"Nothing was changed: could not start pkexec: {error}") from error
    if done.returncode == 126:
        raise ToolFailed("Nothing was changed: the password window was closed.")
    if done.returncode != 0:
        raise ToolFailed(
            "Nothing was changed: the system did not give permission. The password may have been "
            "wrong, or this account may not be an administrator."
        )
    try:
        reply = json.loads(done.stdout)
        status, message = reply["status"], redact(reply["message"])
    except (ValueError, KeyError, TypeError):
        raise ToolFailed(
            "The helper gave no clear answer. Check whether the change was made."
        ) from None
    if status == "ok":
        backup = reply.get("backup")
        return f"{message}\nBackup of the old version: {backup}".strip() if backup else message
    if status == "outdated":
        raise ToolFailed(f"Nothing was changed: Tuxly's helper must be updated. {INSTALL_HINT}")
    if status == "refused":
        raise ToolFailed(f"Nothing was changed: Tuxly's helper refused. {message}")
    raise ToolFailed(f"The change failed. {message}")
