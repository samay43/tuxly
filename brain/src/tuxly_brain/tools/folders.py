"""Creates folders and shows what is inside them, only in the home folder."""

import os
import shlex
import stat

from .base import Change, ChangeTool, Effect, NothingDone, Tool, ToolFailed, ToolRefused
from .changing import REASON, check_reason, home_path, is_hidden, short, undo_new_folder
from .runner import section

MAX_ENTRIES = 100


def readable_size(size: int) -> str:
    for unit in ("B", "KiB", "MiB"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} GiB"


def _entry(entry: os.DirEntry[str]) -> str:
    # A file name can hold anything, even line breaks, so it must not look like more entries.
    name = entry.name if entry.name.isprintable() else repr(entry.name)
    try:
        if entry.is_symlink():
            return f"{name} (link)"
        if entry.is_dir():
            return f"{name}/"
        info = entry.stat(follow_symlinks=False)
    except OSError:
        return f"{name} (can't be read)"
    return (
        f"{name}  {readable_size(info.st_size)}"
        if stat.S_ISREG(info.st_mode)
        else f"{name} (special)"
    )


def list_folder(path: str) -> str:
    folder = home_path(path)
    if is_hidden(folder):
        raise ToolRefused("hidden folders hold settings and keys, so their contents aren't shown.")
    try:
        with os.scandir(folder) as found:
            entries = sorted(found, key=lambda entry: (not entry.is_dir(), entry.name.lower()))
    except FileNotFoundError:
        raise ToolFailed(f"{short(folder)} doesn't exist.") from None
    except NotADirectoryError:
        raise ToolFailed(f"{short(folder)} is a file, not a folder.") from None
    except OSError as error:
        raise ToolFailed(f"{short(folder)} can't be read: {error.strerror}") from None
    note = (
        f"Only the first {MAX_ENTRIES} of {len(entries)} are shown."
        if len(entries) > MAX_ENTRIES
        else ""
    )
    lines = "\n".join(map(_entry, entries[:MAX_ENTRIES]))
    return section(f"Inside {short(folder)}", lines or "It is empty.", note)


def create_folder(path: str, reason: str) -> Change:
    folder = home_path(path)
    if folder.exists():
        raise ToolFailed(f"Nothing was changed: {short(folder)} already exists.")

    def make() -> str:
        try:
            folder.mkdir(parents=True)
        except FileExistsError:
            raise NothingDone(f"{short(folder)} already exists, so it was not created.") from None
        except OSError as error:
            raise ToolFailed(f"Could not create {short(folder)}: {error.strerror}") from None
        return f"Created {short(folder)}."

    return Change(
        command=shlex.join(["mkdir", "-p", str(folder)]),
        explanation=f"Creates the empty folder {short(folder)}.",
        risk="low",
        needs_root=False,
        make=make,
        reason=check_reason(reason),
    )


def _created(path: str) -> Effect:
    folder = home_path(path)
    undo, undo_now = undo_new_folder(folder)

    def check(result: str) -> None:
        if not folder.is_dir():
            raise ToolFailed(f"{short(folder)} is not there.")

    return Effect(
        action=f"create the folder {short(folder)}",
        expected=f"the folder {short(folder)} is there",
        undo=undo,
        check=check,
        undo_now=undo_now,
        creates=folder,
    )


LIST = Tool(
    name="list_folder",
    description=(
        "List what is inside one folder in the person's home folder: names and sizes, not "
        "contents. Hidden folders can't be listed."
    ),
    progress="looking inside a folder",
    finished="looked inside a folder",
    input_schema={
        "type": "object",
        "properties": {"path": {"type": "string", "description": "For example ~/Projects/tuxly."}},
        "required": ["path"],
        "additionalProperties": False,
    },
    func=list_folder,
)

CREATE = ChangeTool(
    name="create_folder",
    description="Create a folder in the person's home folder, if they approve.",
    progress="preparing to create a folder",
    finished="created a folder",
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "For example ~/Projects/new-app."},
            "reason": REASON,
        },
        "required": ["path", "reason"],
        "additionalProperties": False,
    },
    plan=create_folder,
    effect=_created,
)
