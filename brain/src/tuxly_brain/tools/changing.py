"""What the tools that change something have in common."""

import re
import shlex
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from .base import Change, ToolFailed, ToolInputError, ToolRefused
from .runner import run_command

MAX_REASON = 200
MAX_PATH = 500
# Long enough for a big download on a slow connection.
CHANGE_TIMEOUT = 60 * 60
MAX_RESULT_CHARS = 1500

REASON = {
    "type": "string",
    "description": "Why this should help, in one plain sentence for the person.",
    "maxLength": MAX_REASON,
}


def check_reason(value: Any) -> str:
    if not isinstance(value, str) or len(value) > MAX_REASON or not value.isprintable():
        raise ToolInputError(f"reason must be one line of at most {MAX_REASON} characters")
    # Many spaces could push a part of it to where Tuxly's own words are.
    return " ".join(value.split())


def home() -> Path:
    return Path.home().resolve()


def home_path(value: Any) -> Path:
    """Return the real path of something inside the home folder. Refuses anything else."""
    if not isinstance(value, str) or not value.isprintable() or not 0 < len(value) <= MAX_PATH:
        raise ToolInputError("the path must be a normal path, such as ~/Projects")
    if value == "~" or value.startswith("~/"):
        path = home() / value[2:]
    elif value.startswith("/"):
        path = Path(value)
    else:
        raise ToolInputError("the path must start with ~/ or /")
    # Follows links and "..", so neither can lead out of the home folder.
    try:
        path = path.resolve()
    except (OSError, RuntimeError):
        raise ToolInputError("the path can't be read") from None
    if not path.is_relative_to(home()):
        raise ToolRefused(f"{value} is outside the home folder, and only that can be changed.")
    return path


def new_file_mode() -> int:
    """The permissions other programs of the user give a new file. It is never executable.

    Temporary files start out readable only by the user, and this opens them up as far as the
    user's umask allows. os.umask() can only read it by changing it for all threads.
    """
    try:
        umask = re.search(r"^Umask:\s*([0-7]+)$", Path("/proc/self/status").read_text(), re.M)
    except OSError:
        umask = None
    return 0o666 & ~(int(umask[1], 8) if umask else 0o077)


def is_hidden(path: Path) -> bool:
    """Is any folder on the way, or the file itself, hidden? Those hold settings and keys."""
    return any(part.startswith(".") for part in path.relative_to(home()).parts)


def short(path: Path) -> str:
    """The path as people write it, with ~ for the home folder. Quoted if it has spaces."""
    text = f"~/{path.relative_to(home())}" if path != home() else "~"
    return f"'{text}'" if " " in text else text


def undo_new_folder(folder: Path) -> tuple[str, Callable[[str | None], str]]:
    """How to undo creating a folder, beforehand and afterwards. Call it before that."""
    was_there = folder.exists() or folder.is_symlink()
    top = folder
    while not top.parent.exists():
        top = top.parent
    also = f", and {short(top)} if it is empty then" if top != folder else ""
    undo = f"delete the folder {short(folder)} with whatever is in it by then{also}"

    def undo_now(old_version: str | None) -> str:
        if was_there:
            return ""
        if folder.exists():
            return undo
        return f"delete the folder {short(top)} if it is empty" if top.exists() else ""

    return undo, undo_now


def shorten(output: str) -> str:
    """Installers print a lot, and the end says how it went."""
    return output if len(output) <= MAX_RESULT_CHARS else f"[...]\n{output[-MAX_RESULT_CHARS:]}"


def commands_change(
    commands: Sequence[Sequence[str]],
    explanation: str,
    risk: Literal["low", "medium", "high"],
    reason: str,
    *,
    details: str = "",
    done: str = "Done.",
    failed: str = "",
    env: Mapping[str, str] | None = None,
    check: Callable[[], None] = lambda: None,
) -> Change:
    """A change that runs these commands as the user, one after the other.

    What is shown is made from the same list that is run, so the two can't differ. `check` runs
    just before them, for something that could have changed while the user was deciding.
    """

    def make() -> str:
        check()
        output = ""
        for argv in commands:
            result = run_command(argv, CHANGE_TIMEOUT, user_path=True, env=env)
            output = shorten("\n".join(filter(None, (result.stdout, result.stderr))))
            if result.returncode != 0:
                problem = shorten(result.note)
                raise ToolFailed(f"`{shlex.join(argv)}` failed. {problem}\n{failed}".strip())
        return f"{done}\n{output}".strip()

    return Change(
        command=" && ".join(map(shlex.join, commands)),
        explanation=explanation,
        risk=risk,
        needs_root=False,
        make=make,
        reason=check_reason(reason),
        details=details,
    )
