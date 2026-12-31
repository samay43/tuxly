"""Empties the trash in the home folder: exactly the items that the user has seen, and no others.

The names of what someone threw away are private. They are only on the card, which numbers them.
Everything else, such as results and errors, goes to the activity log too, so it has only the
numbers.
"""

import os
import re
import shutil
import stat
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from .base import Change, Effect, NotConfirmed, NothingDone, ToolFailed, ToolRefused
from .changing import home, short
from .scan import human_size
from .space import free_space, freed

# The user has to see everything that would be gone for good, and a longer list is not read.
MAX_ITEMS = 300
MOUNTS = Path("/proc/self/mountinfo")
BY_HAND = (
    "To empty it yourself, open the Files app, choose Trash at the side, look through it, and "
    "press Empty Trash."
)


class LeaveAlone(Exception):
    """Deleting this item could go wrong. The message says why, and `where` in which part of it."""

    def __init__(self, why: str, where: Path) -> None:
        super().__init__(why)
        self.where = where


@dataclass(frozen=True)
class Item:
    """Something in the trash. `state` is different once anything in it has changed."""

    path: Path
    info: Path
    origin: str
    deleted: str
    size: int
    state: tuple[int, ...]


@dataclass(frozen=True)
class Trash:
    """What can be deleted, the biggest first, and what has to be left alone."""

    items: list[Item]
    others: list[LeaveAlone]


def _folder() -> Path:
    return home() / ".local/share/Trash"


def _plain(text: str) -> str:
    """A name can have line breaks and other characters that would change what the user reads."""
    return text if text.isprintable() else ascii(text)


def _mounts() -> list[Path]:
    """Every place where something is mounted.

    A folder of the same drive can be mounted in another one too (`mount --bind`), and then nothing
    else tells it from an ordinary folder. Deleting that one would delete the real files.
    """
    try:
        # As bytes, because reading it as text would turn a carriage return into the end of a line.
        lines = os.fsdecode(MOUNTS.read_bytes()).split("\n")
        # The kernel writes a space as \040, for example.
        places = [
            Path(re.sub(r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), line.split(" ")[4]))
            for line in lines
            if line
        ]
    except (OSError, IndexError):
        places = []
    if not places:
        raise ToolRefused(
            f"it can't be checked whether another folder is mounted inside the trash. {BY_HAND}"
        )
    return places


def _look(path: Path) -> tuple[int, tuple[int, ...]]:
    """The size of an item, and what tells whether it has changed. Follows no links.

    Raises LeaveAlone if it can't be deleted as a whole, or if that could reach something else.
    """
    for mount in _mounts():
        if mount == path or path in mount.parents:
            raise LeaveAlone("another folder or drive is mounted in it", mount)
    size = 0
    seen = set()
    entries = []
    current = path
    try:
        device = path.lstat().st_dev
        waiting = [path]
        while waiting:
            current = waiting.pop()
            state = current.lstat()
            if state.st_dev != device:
                raise LeaveAlone("another folder or drive is mounted in it", current)
            # Not the time of the last change of the content, because any program can set that.
            entries.append((state.st_ino, state.st_ctime_ns, state.st_size))
            if state.st_ino not in seen:
                seen.add(state.st_ino)
                size += state.st_blocks * 512
            if stat.S_ISDIR(state.st_mode):
                if not os.access(current, os.R_OK | os.W_OK | os.X_OK):
                    raise LeaveAlone("a folder in it is protected", current)
                with os.scandir(current) as found:
                    waiting += [Path(entry.path) for entry in found]
    except OSError:
        raise LeaveAlone("a part of it can't be read", current) from None
    return size, (len(entries), hash(tuple(sorted(entries))))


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


def look_into_trash() -> Trash:
    trash = _folder()
    mounts = _mounts()
    for folder in (trash, trash / "files", trash / "info"):
        try:
            state = folder.lstat()
        except FileNotFoundError:
            if folder.name == "info":
                # Only the notes are missing, and there can still be files.
                continue
            return Trash([], [])
        if not stat.S_ISDIR(state.st_mode) or state.st_uid != os.getuid() or folder in mounts:
            raise ToolRefused(f"{short(trash)} is not a normal trash folder. {BY_HAND}")
    if trash.resolve() != trash:
        raise ToolRefused(f"a link leads to {short(trash)}. {BY_HAND}")
    if (trash / "files").lstat().st_dev != home().stat().st_dev:
        raise ToolRefused(f"the trash is on another drive. {BY_HAND}")
    items, others = [], []
    try:
        paths = sorted((trash / "files").iterdir())
    except OSError as error:
        raise ToolFailed(f"Nothing was changed. The trash can't be read: {error}") from None
    for path in paths:
        info = trash / "info" / f"{path.name}.trashinfo"
        try:
            size, state_now = _look(path)
        except LeaveAlone as reason:
            others.append(reason)
            continue
        origin, deleted = _origin(info)
        items.append(Item(path, info, origin, deleted, size, state_now))
    return Trash(sorted(items, key=lambda item: (-item.size, item.path.name)), others)


def _count(number: int) -> str:
    return f"{number} item{'' if number == 1 else 's'}"


def _left_alone(others: list[LeaveAlone]) -> str:
    reasons = Counter(map(str, others))
    return ", ".join(f"{_count(number)} ({why})" for why, number in reasons.items())


def _name(item: Item) -> str:
    """Where it was. The note next to it can be wrong, so also its real name if that differs."""
    real = _plain(item.path.name)
    if not item.origin:
        return real
    if Path(item.origin).name == item.path.name:
        return _plain(item.origin)
    return f"{_plain(item.origin)}  (in the trash as: {real})"


def _is_as_shown(item: Item) -> bool:
    try:
        return _look(item.path)[1] == item.state
    except (LeaveAlone, ToolRefused):
        return False


def _is_there(item: Item) -> bool:
    return os.path.lexists(item.path)


def _delete(item: Item) -> None:
    # rmtree follows no links, also not if someone puts one there meanwhile.
    if stat.S_ISDIR(item.path.lstat().st_mode):
        shutil.rmtree(item.path)
    else:
        item.path.unlink()
    item.info.unlink(missing_ok=True)


def _numbers(numbers: list[int]) -> str:
    shown = ", ".join(map(str, numbers[:20]))
    more = f" and {len(numbers) - 20} more" if len(numbers) > 20 else ""
    return f"item{'' if len(numbers) == 1 else 's'} {shown}{more} on the card"


def _empty(shown: list[Item]) -> str:
    before = free_space([_folder()])
    gone, partly, changed, failed = [], [], [], []
    for number, item in enumerate(shown, 1):
        # Right before each one, because deleting the ones before it can take minutes.
        if not _is_as_shown(item):
            changed.append(number)
            continue
        try:
            _delete(item)
        except OSError:
            pass
        if not _is_there(item):
            gone.append(number)
        else:
            (failed if _is_as_shown(item) else partly).append(number)
    if not gone and not partly:
        raise NothingDone(
            "Nothing was changed. The trash is not as it was shown any more, or can't be deleted."
        )
    parts = []
    if gone:
        parts.append(f"Deleted {len(gone)} of {_count(len(shown))} for good.")
    if partly:
        parts.append(
            f"A PART of {_numbers(partly)} IS GONE for good, and the rest could not be deleted."
        )
    if changed:
        parts.append(
            f"Left alone, because it is not as it was shown any more: {_numbers(changed)}."
        )
    if failed:
        parts.append(f"Still there, because it could not be deleted: {_numbers(failed)}.")
    parts.append(freed(before, sum(shown[number - 1].size for number in gone)))
    if len(gone) < len(shown):
        raise NotConfirmed(" ".join(parts))
    return " ".join(parts)


def empty_trash(reason: str) -> Change:
    trash = look_into_trash()
    shown = trash.items
    if not shown:
        if trash.others:
            raise ToolFailed(
                f"Nothing was changed. Tuxly leaves alone what is in the trash: "
                f"{_left_alone(trash.others)}. {BY_HAND}"
            )
        raise ToolFailed("Nothing was changed. The trash is empty.")
    total = sum(item.size for item in shown)
    if len(shown) > MAX_ITEMS:
        raise ToolFailed(
            f"Nothing was changed. The trash has {_count(len(shown))} ({human_size(total)}). That "
            f"is too many to show, and nobody should delete for good what they have not seen. "
            f"{BY_HAND}"
        )
    explanation = (
        f"Deletes {_count(len(shown))} in your trash ({human_size(total)}) FOR GOOD. This can't be "
        "undone, and Tuxly makes no copy. Look through the list first. Only the trash in your home "
        "folder is emptied, not those on other drives. The activity log keeps the number and the "
        "size, but not the names."
    )
    rows = [
        f"{number:>3}. {human_size(item.size):>10}  {item.deleted or 'no date':<10}  {_name(item)}"
        for number, item in enumerate(shown, 1)
    ]
    if trash.others:
        explanation += f" Left alone: {_left_alone(trash.others)}. The end of the list has them."
        rows += ["", "Left alone:"]
        rows += [f"  {_plain(short(other.where))}: {other}" for other in trash.others]
    return Change(
        command=f"delete the numbered items below in {short(_folder())}",
        explanation=explanation,
        risk="high",
        needs_root=False,
        make=lambda: _empty(shown),
        reason=reason,
        details="\n".join(rows),
    )


def emptied() -> Effect:
    before = look_into_trash().items

    def check(result: str) -> None:
        if left := [item for item in before if _is_there(item)]:
            raise NotConfirmed(f"{_count(len(left))} of the trash are still there.")

    def undo_now(old: str | None) -> str:
        # Also if only a part of an item is gone.
        if all(_is_as_shown(item) for item in before):
            return ""
        return "not possible, because it is gone for good"

    return Effect(
        action="empty the trash",
        expected="what is in the trash now is gone",
        undo="NOT POSSIBLE: what is deleted from the trash is gone for good",
        check=check,
        undo_now=undo_now,
    )
