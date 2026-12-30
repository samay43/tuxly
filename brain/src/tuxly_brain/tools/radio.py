"""Which radios are blocked, as the kernel reports it. The same as `rfkill list`."""

from pathlib import Path

from .base import ToolFailed
from .runner import is_there

RFKILL = Path("/sys/class/rfkill")


def blocked(kind: str) -> str:
    """How radios of this kind, wlan or bluetooth, are blocked: "hard", "soft" or not at all."""
    found = ""
    for radio in sorted(RFKILL.glob("*")):
        try:
            if (radio / "type").read_text().strip() != kind:
                continue
            if (radio / "hard").read_text().strip() == "1":
                return "hard"
            if (radio / "soft").read_text().strip() == "1":
                found = "soft"
        except OSError:
            # An adapter that was just unplugged.
            continue
    return found


def undo_words(kind: str, off: str, was_on: bool, was_blocked: bool, is_on: bool) -> str:
    """How to get back to a radio that was off, blocked, or both. Empty if nothing is different."""
    commands = [off] if is_on and not was_on else []
    if was_blocked and not blocked(kind):
        commands.append(f"rfkill block {kind}")
    return f"run {' and '.join(f'`{command}`' for command in commands)}" if commands else ""


def unblock(kind: str) -> list[list[str]]:
    """The command that lifts a block, if there is one that a command can lift."""
    match blocked(kind):
        case "hard":
            raise ToolFailed(
                "Nothing was changed: the radio is switched off by a switch or key on the "
                "computer, or in its firmware settings. No command can change that."
            )
        case "soft" if is_there("rfkill"):
            return [["rfkill", "unblock", kind]]
    return []
