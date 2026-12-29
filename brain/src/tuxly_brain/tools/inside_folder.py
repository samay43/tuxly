"""Opens files and folders below a folder without ever following a link.

Every name is opened relative to the folder it is in, which is already open. So a link can't lead
elsewhere, and swapping something between a check and its use doesn't help either.
"""

import os
import stat
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
# Without O_NONBLOCK, opening a pipe would wait for someone to write to it.
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class NotRead(Exception):
    """This file is left out. The message is the reason, as a part of a sentence."""


@contextmanager
def open_folder(start: str | int, parts: Sequence[str] = ()) -> Iterator[int]:
    """Open a folder below `start`, which is a path or an open folder. Raises OSError."""
    if any(part in ("", ".", "..") or "/" in part for part in parts):
        raise ValueError("these are not plain names")
    folder = os.open(start, _FOLDER) if isinstance(start, str) else os.dup(start)
    try:
        for part in parts:
            inner = os.open(part, _FOLDER, dir_fd=folder)
            os.close(folder)
            folder = inner
        yield folder
    finally:
        os.close(folder)


def kind(folder: int, name: str) -> int | None:
    """The file type of an entry itself, not of what it links to. None if it isn't there.

    Raises OSError if that can't be seen, which is not the same.
    """
    try:
        return stat.S_IFMT(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode)
    except FileNotFoundError:
        return None


def read_file(folder: int, name: str, max_bytes: int) -> str | None:
    """Read a small text file in an open folder. Returns None if there is none."""
    if "/" in name:
        raise ValueError("this is not a plain name")
    # Looked at first, because opening a device can already do something.
    found = kind(folder, name)
    if found is None:
        return None
    if found == stat.S_IFLNK:
        raise NotRead("it is a link")
    if found != stat.S_IFREG:
        raise NotRead("it is not an ordinary file")
    try:
        with open(os.open(name, _FILE, dir_fd=folder), "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise NotRead("it is not an ordinary file")
            if info.st_nlink > 1:
                raise NotRead("the same file also has a name somewhere else")
            data = file.read(max_bytes + 1)
    except OSError as error:
        raise NotRead(f"it can't be opened: {error.strerror}") from None
    if len(data) > max_bytes:
        raise NotRead(f"it is larger than {max_bytes // 1024} KiB")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise NotRead("it is not a text file") from None
