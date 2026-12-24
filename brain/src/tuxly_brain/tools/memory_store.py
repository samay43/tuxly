"""Tuxly's memory: one SQLite file on this computer, readable only by the user.

It is opened for each use and closed again, so `tuxly memory clear` can simply delete it.
"""

import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .base import ToolFailed

SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    distribution TEXT NOT NULL,
    text TEXT NOT NULL,
    checked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    task TEXT NOT NULL,
    result TEXT NOT NULL,
    backup TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS preferences (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Profile:
    """`distribution` tells whether the system was upgraded since the profile was made."""

    distribution: str
    text: str
    checked_at: datetime


@dataclass(frozen=True)
class Note:
    task: str
    result: str
    backup: str | None
    created_at: datetime


def memory_path() -> Path:
    data = os.environ.get("XDG_DATA_HOME", "")
    # The XDG standard says to ignore a path that is not absolute.
    base = Path(data) if data.startswith("/") else Path.home() / ".local/share"
    return base / "tuxly" / "memory.db"


@contextmanager
def _open() -> Iterator[sqlite3.Connection]:
    path = memory_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.parent.chmod(0o700)
        # Created by hand first, because SQLite would let other users read it.
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        path.chmod(0o600)
        with closing(sqlite3.connect(path)) as database, database:
            # Overwrite deleted text instead of leaving it in the file.
            database.execute("PRAGMA secure_delete = ON")
            if database.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
                raise ToolFailed("Tuxly's memory was made by a newer version of Tuxly.")
            database.executescript(f"{SCHEMA} PRAGMA user_version = {SCHEMA_VERSION};")
            yield database
    except (sqlite3.Error, OSError) as error:
        raise ToolFailed(
            f"Tuxly's memory at {path} can't be used: {error}. "
            "If it is damaged, `tuxly memory clear` removes it."
        ) from error


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def load_profile() -> Profile | None:
    with _open() as database:
        row = database.execute("SELECT distribution, text, checked_at FROM profile").fetchone()
    return Profile(row[0], row[1], datetime.fromisoformat(row[2])) if row else None


def save_profile(distribution: str, text: str) -> None:
    with _open() as database:
        database.execute(
            "REPLACE INTO profile (id, distribution, text, checked_at) VALUES (1, ?, ?, ?)",
            (distribution, text, _now()),
        )


def load_notes(search: str = "", limit: int = -1) -> list[Note]:
    """Newest first. A limit of -1 means all of them."""
    with _open() as database:
        rows = database.execute(
            "SELECT task, result, backup, created_at FROM notes "
            "WHERE instr(lower(task || ' ' || result), lower(?)) ORDER BY id DESC LIMIT ?",
            (search, limit),
        ).fetchall()
    return [Note(*row[:3], datetime.fromisoformat(row[3])) for row in rows]


def save_note(task: str, result: str, backup: str | None = None) -> int:
    """Returns the note's ID.

    It is made from the time, so that it isn't used again after `clear`, when a running plan can
    still have the ID of a note that is gone. It is always higher than the others, which keeps
    the notes in order.
    """
    with _open() as database:
        cursor = database.execute(
            "INSERT INTO notes (id, task, result, backup, created_at) VALUES "
            "(max(?, (SELECT coalesce(max(id), 0) + 1 FROM notes)), ?, ?, ?, ?)",
            (time.time_ns() // 1000, task, result, backup, _now()),
        )
    return cursor.lastrowid or 0


def update_note(note: int, task: str, result: str, backup: str | None) -> bool:
    """Returns False if the note is gone, for example after `clear`."""
    with _open() as database:
        cursor = database.execute(
            "UPDATE notes SET result = ?, backup = ? WHERE id = ? AND task = ?",
            (result, backup, note, task),
        )
    return cursor.rowcount > 0


def delete_note(note: int, task: str) -> None:
    with _open() as database:
        database.execute("DELETE FROM notes WHERE id = ? AND task = ?", (note, task))


def load_preferences() -> dict[str, str]:
    with _open() as database:
        return dict(database.execute("SELECT name, value FROM preferences ORDER BY name"))


def save_preference(name: str, value: str) -> None:
    with _open() as database:
        database.execute("REPLACE INTO preferences (name, value) VALUES (?, ?)", (name, value))


def clear() -> bool:
    """Delete everything, even a damaged file. Returns False if there was nothing."""
    path = memory_path()
    existed = path.exists()
    # SQLite keeps a journal next to the file if it was interrupted.
    for file in (path, path.with_name(path.name + "-journal")):
        file.unlink(missing_ok=True)
    return existed
