"""What the hardware fixes have in common: one description of a fix, made into a change."""

import shlex
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .base import (
    Change,
    Effect,
    NothingDone,
    Risk,
    ToolFailed,
    ToolInputError,
    ToolRefused,
)
from .changing import check_reason, shorten
from .runner import is_there, run_command

# Connecting can take a while, for example when a Bluetooth device wakes up.
FIX_TIMEOUT = 60
OFFLINE_WARNING = (
    "This interrupts the network. If you use this computer from another one, such as over SSH, "
    "your session can end, and if the network doesn't come back, someone has to be at this "
    "computer to fix it."
)


@dataclass(frozen=True)
class Fix:
    """One fix, worked out from what the system reports at this moment.

    `commands` are complete, and only have names and numbers in them that the system itself
    reported. `subject` names the device for the user. `settle` is how many seconds to wait before
    `check`, which raises ToolFailed if the fix didn't work. The rest is as in Effect.
    """

    action: str
    commands: Sequence[Sequence[str]]
    explanation: str
    expected: str
    undo: str
    check: Callable[[], None]
    undo_now: Callable[[], str]
    risk: Risk = "low"
    subject: str = ""
    unchecked: str = ""
    settle: int = 0


def plain(name: str) -> str:
    """A name that a device gave itself, without characters that could change how it is shown."""
    kept = "".join(char if char.isprintable() else " " for char in name)
    return " ".join(kept.replace('"', "'").split()) or "(no name)"


def need(program: str) -> None:
    if not is_there(program):
        raise ToolFailed(f"Nothing was changed: `{program}` is not installed on this computer.")


def as_effect(fix: Fix) -> Effect:
    return Effect(
        action=fix.action,
        expected=fix.expected,
        undo=fix.undo,
        check=lambda result: fix.check(),
        undo_now=lambda old_version: fix.undo_now(),
        unchecked=fix.unchecked,
    )


def confirm(effect: Effect, result: str) -> str:
    """Look whether a change worked, and say that together with how to undo it."""
    try:
        effect.check(result)
    except ToolFailed as error:
        raise ToolFailed(
            f"The fix was carried out, but it is not confirmed that it worked. {error} "
            f"{_undo(effect)}".strip()
        ) from None
    unchecked = f" Not checked: {effect.unchecked}." if effect.unchecked else ""
    return f"Done and checked: {effect.expected}.{unchecked} To undo it: {effect.undo}."


def _undo(effect: Effect) -> str:
    try:
        undo = effect.undo_now(None)
    except ToolFailed:
        undo = effect.undo
    return f"To undo it: {undo}." if undo else "Tuxly sees nothing to undo."


def as_change(work_out: Callable[[], Fix], reason: str) -> Change:
    """The change that makes this fix. It is worked out again after the yes, and then compared."""
    shown = work_out()

    def make() -> str:
        try:
            fix = work_out()
        except (ToolFailed, ToolInputError, ToolRefused) as error:
            problem = str(error).removeprefix("Nothing was changed: ")
            raise NothingDone(
                f"Nothing was changed, because things are different now: {problem}"
            ) from None
        if (fix.commands, fix.subject) != (shown.commands, shown.subject):
            raise NothingDone(
                "Nothing was changed: the devices or settings are not the same any more as when "
                "the person was asked."
            )
        effect = as_effect(fix)
        for argv in fix.commands:
            result = run_command(argv, FIX_TIMEOUT)
            if result.returncode != 0:
                output = shorten("\n".join(filter(None, (result.stdout, result.note))))
                raise ToolFailed(f"`{shlex.join(argv)}` failed. {output}\n{_undo(effect)}")
        time.sleep(fix.settle)
        return confirm(effect, "")

    return Change(
        command=" && ".join(map(shlex.join, shown.commands)),
        explanation=shown.explanation,
        risk=shown.risk,
        needs_root=False,
        make=make,
        reason=check_reason(reason),
        details="\n".join(filter(None, (shown.subject, f"To undo it: {shown.undo}."))),
    )
