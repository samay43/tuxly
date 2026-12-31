"""Empties the trash in the home folder: exactly the items that the user has seen, and no others."""

import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from .base import Change, Effect, NotConfirmed, NothingDone, ToolFailed, ToolRefused
from .changing import home, short
from .scan import human_size
from .space import free_space, freed

# The user has to see everything that would be gone for good, and a longer list is not read.
MAX_ITEMS = 300
BY_HAND = (
    "To empty it yourself, open the Files app, choose Trash at the side, look through it, and "
    "press Empty Trash."
)


@dataclass(frozen=True)
class Item:
    """Something in the trash. `state` is different once anything in it has changed."""

    path: Path
    info: Path
    origin: str
    deleted: str
    size: int
    state: tuple[int, ...]


def _folder() -> Path:
    return home() / ".local/share/Trash"


def _plain(text: str) -> str:
    """A name can have line breaks and other characters that would change what the user reads."""
    return text if text.isprintable() else ascii(text)


def _look(path: Path, device: int) -> tuple[int, tuple[int, ...]]:
    """The size of an item, and what tells whether it has changed. Follows no links."""
    size = count = newest = 0
    seen = set()
    top = path.lstat()
    waiting = [path]
    while waiting:
        current = waiting.pop()
        state = current.lstat()
        if state.st_dev != device:
            raise ToolRefused(
                f"another drive is connected inside {_plain(path.name)} in the trash, so Tuxly "
                f"doesn't touch it. {BY_HAND}"
            )
        count += 1
        newest = max(newest, state.st_mtime_ns, state.st_ctime_ns)
        if (state.st_dev, state.st_ino) not in seen:
            seen.add((state.st_dev, state.st_ino))
            size += state.st_blocks * 512
        if stat.S_ISDIR(state.st_mode):
            with os.scandir(current) as entries:
                waiting += [Path(entry.path) for entry in entries]
    return size, (top.st_ino, count, size, newest)


def _origin(info: Path) -> tuple[str, str]:
    """Where it was, and when it was deleted, from the note next to it."""
    try:
        if not stat.S_ISREG(info.lstat().st_mode):
            return "", ""
        with info.open(encoding="utf-8", errors="replace") as file:
            lines = file.read(10_000).splitlines()
    except OSError:
        return "", ""
    fields = dict(line.split("=", 1) for line in lines if "=" in line)
    date = fields.get("DeletionDate", "")[:10]
    return unquote(fields.get("Path", "")), date if date.isprintable() else ""


def items() -> list[Item]:
    """Everything in the trash, the biggest first."""
    trash = _folder()
    for folder in (trash, trash / "files", trash / "info"):
        try:
            state = folder.lstat()
        except FileNotFoundError:
            if folder.name == "info":
                # Only the notes are missing, and there can still be files.
                continue
            return []
        if not stat.S_ISDIR(state.st_mode) or state.st_uid != os.getuid():
            raise ToolRefused(f"{short(trash)} is not a normal trash folder. {BY_HAND}")
    if trash.resolve() != trash:
        raise ToolRefused(f"a link leads to {short(trash)}. {BY_HAND}")
    found = []
    device = (trash / "files").lstat().st_dev
    if device != home().stat().st_dev:
        raise ToolRefused(f"the trash is on another drive. {BY_HAND}")
    try:
        for path in (trash / "files").iterdir():
            info = trash / "info" / f"{path.name}.trashinfo"
            size, state_now = _look(path, device)
            origin, deleted = _origin(info)
            found.append(Item(path, info, origin or path.name, deleted, size, state_now))
    except OSError as error:
        raise ToolFailed(f"Nothing was changed. The trash can't be read: {error}") from None
    return sorted(found, key=lambda item: (-item.size, item.path.name))


def _count(number: int) -> str:
    return f"{number} item{'' if number == 1 else 's'}"


def _delete(item: Item) -> None:
    # rmtree follows no links, also not if someone puts one there meanwhile.
    if stat.S_ISDIR(item.path.lstat().st_mode):
        shutil.rmtree(item.path)
    else:
        item.path.unlink()
    item.info.unlink(missing_ok=True)


def empty_trash(reason: str) -> Change:
    shown = items()
    if not shown:
        raise ToolFailed("Nothing was changed. The trash is empty.")
    total = sum(item.size for item in shown)
    if len(shown) > MAX_ITEMS:
        raise ToolFailed(
            f"Nothing was changed. The trash has {_count(len(shown))} ({human_size(total)}). That "
            f"is too many to show, and nobody should delete for good what they have not seen. "
            f"{BY_HAND}"
        )

    def make() -> str:
        try:
            now = {item.path: item.state for item in items()}
        except (ToolFailed, ToolRefused) as error:
            raise NothingDone(f"Nothing was changed. {error}") from None
        same = [item for item in shown if now.get(item.path) == item.state]
        if not same:
            raise NothingDone("Nothing was changed. The trash is not as it was shown any more.")
        before = free_space([_folder()])
        problems = []
        for item in same:
            try:
                _delete(item)
            except OSError as error:
                problems.append(f"{_plain(item.path.name)}: {error.strerror}")
        left = [item for item in shown if os.path.lexists(item.path)]
        gone = [item for item in shown if item not in left]
        text = f"Deleted {len(gone)} of {_count(len(shown))} for good. " + freed(
            before, sum(item.size for item in gone)
        )
        if left:
            names = ", ".join(_plain(item.path.name) for item in left[:10])
            raise NotConfirmed(
                f"{text} Still there, because it changed after it was shown or could not be "
                f"deleted: {names}{' and more' if len(left) > 10 else ''}. "
                f"{'; '.join(problems[:5])}".strip()
            )
        return text

    return Change(
        command=f"delete everything in {short(_folder())} that is listed below",
        explanation=(
            f"Deletes {_count(len(shown))} in your trash ({human_size(total)}) FOR GOOD. This "
            "can't be undone, and Tuxly makes no copy. Look through the list first. Only the trash "
            "in your home folder is emptied, not those on other drives."
        ),
        risk="high",
        needs_root=False,
        make=make,
        reason=reason,
        details="\n".join(
            f"{human_size(item.size):>10}  {item.deleted or 'no date':<10}  {_plain(item.origin)}"
            for item in shown
        ),
    )


def emptied() -> Effect:
    before = {item.path for item in items()}

    def still_there() -> set[Path]:
        return {path for path in before if os.path.lexists(path)}

    def check(result: str) -> None:
        if left := still_there():
            raise NotConfirmed(f"{_count(len(left))} of the trash are still there.")

    return Effect(
        action="empty the trash",
        expected="what is in the trash now is gone",
        undo="NOT POSSIBLE: what is deleted from the trash is gone for good",
        check=check,
        undo_now=lambda old: (
            "not possible, because it is gone for good" if still_there() != before else ""
        ),
    )
