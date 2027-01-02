"""The saved chats: one SQLite file on this computer, readable only by the user.

It is separate from Tuxly's memory, so that either can be deleted without the other. It is opened
for each use and closed again. Several windows can share it, each with its own brain.
"""

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .storage import data_folder, make_private

# Each entry brings the file from the version with its index to the next one. Never change an entry
# that was released: add another one.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """CREATE TABLE chats (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        # A question and everything that was done for it. AUTOINCREMENT, because the ID of a
        # deleted turn must never be used again: another window can still be writing to it.
        """CREATE TABLE turns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat TEXT NOT NULL REFERENCES chats ON DELETE CASCADE,
            question TEXT NOT NULL
        )""",
        "CREATE INDEX turns_of_chat ON turns (chat)",
        # What the window was sent, as JSON. A turn without an event that ends it was cut off, or
        # is still being answered.
        """CREATE TABLE events (
            id INTEGER PRIMARY KEY,
            turn INTEGER NOT NULL REFERENCES turns ON DELETE CASCADE,
            event TEXT NOT NULL
        )""",
        "CREATE INDEX events_of_turn ON events (turn)",
        # Has a row while deleted text may still be somewhere in the file.
        "CREATE TABLE cleanup (pending INTEGER PRIMARY KEY)",
    ),
)
# How long to wait for another window that is writing.
BUSY_TIMEOUT_S = 2


class HistoryError(Exception):
    """The saved chats can't be used. The message is written for the user."""


class ChatDeletedError(HistoryError):
    """The chat was there before, and somebody deleted it."""


@dataclass(frozen=True)
class SavedTurn:
    id: int
    question: str
    events: list[dict[str, Any]]


@dataclass(frozen=True)
class SavedChat:
    id: str
    title: str
    turns: list[SavedTurn]


@contextmanager
def _transaction(database: sqlite3.Connection) -> Iterator[None]:
    """All or nothing. IMMEDIATE, so that nothing read in it can be out of date."""
    database.execute("BEGIN IMMEDIATE")
    try:
        yield
        database.execute("COMMIT")
    except BaseException:
        # After some errors, such as a full disk, SQLite has already done this.
        if database.in_transaction:
            database.execute("ROLLBACK")
        raise


def _read_events(texts: Iterable[str]) -> list[Any]:
    """Up to the first one that can't be read. The turn is then simply cut off there."""
    events = []
    for text in texts:
        try:
            events.append(json.loads(text))
        except (ValueError, RecursionError):
            break
    return events


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class ChatStore:
    """Every method raises HistoryError if the file can't be used."""

    def __init__(self) -> None:
        self.path = data_folder() / "chats.db"

    def _version(self, database: sqlite3.Connection) -> int:
        version: int = database.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise HistoryError(
                f"The saved chats at {self.path} were made by a newer version of Tuxly. "
                "Update Tuxly to see them. They were not changed."
            )
        return version

    def _migrate(self, database: sqlite3.Connection) -> None:
        if self._version(database) == len(MIGRATIONS):
            return
        with _transaction(database):
            # Read again, because another window can have done it in the meantime.
            for statements in MIGRATIONS[self._version(database) :]:
                for statement in statements:
                    database.execute(statement)
            database.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        path = self.path
        try:
            make_private(path)
            # No isolation level: transactions are only where this file starts them.
            with closing(
                sqlite3.connect(path, timeout=BUSY_TIMEOUT_S, isolation_level=None)
            ) as database:
                # Before anything is written, so that a newer file stays as it is.
                self._version(database)
                for setting in (
                    "foreign_keys = ON",
                    "secure_delete = ON",
                    # Otherwise VACUUM copies the chats to a file in a shared folder.
                    "temp_store = MEMORY",
                ):
                    database.execute(f"PRAGMA {setting}")
                self._migrate(database)
                yield database
        except (sqlite3.Error, OSError) as error:
            raise HistoryError(f"The saved chats at {path} can't be used: {error}.") from error

    def list_chats(self) -> list[dict[str, str]]:
        """The one with the newest question first."""
        with self._open() as database:
            rows = database.execute(
                "SELECT id, title, updated_at FROM chats "
                "ORDER BY (SELECT max(id) FROM turns WHERE chat = chats.id) DESC"
            ).fetchall()
        return [{"id": id_, "title": title, "updated_at": updated} for id_, title, updated in rows]

    def _turns(
        self, database: sqlite3.Connection, chat: str, after: int, limit: int
    ) -> list[SavedTurn]:
        """The last turns after the one with the ID `after`, oldest first. -1 means no limit."""
        rows = database.execute(
            "SELECT id, question FROM turns WHERE chat = ? AND id > ? ORDER BY id DESC LIMIT ?",
            (chat, after, limit),
        ).fetchall()
        return [
            SavedTurn(
                turn,
                question,
                _read_events(
                    event
                    for (event,) in database.execute(
                        "SELECT event FROM events WHERE turn = ? ORDER BY id", (turn,)
                    )
                ),
            )
            for turn, question in reversed(rows)
        ]

    def load_chat(self, chat: str) -> SavedChat | None:
        with self._open() as database, _transaction(database):
            row = database.execute("SELECT title FROM chats WHERE id = ?", (chat,)).fetchone()
            return SavedChat(chat, row[0], self._turns(database, chat, 0, -1)) if row else None

    def start_turn(
        self,
        chat: str,
        title: str,
        question: str,
        last_turn: int | None,
        limit: int,
        known: bool = False,
    ) -> tuple[int, list[SavedTurn]]:
        """Save a question. Returns its ID, and the turns after `last_turn`, at most `limit`.

        `last_turn` is the last one that the caller knows, or None if it knows none of them.
        `known` means that the chat was saved before, even so. Raises ChatDeletedError if it was,
        and is gone.
        """
        with self._open() as database, _transaction(database):
            updated = database.execute(
                "UPDATE chats SET updated_at = ? WHERE id = ?", (_now(), chat)
            )
            if not updated.rowcount:
                if known or last_turn is not None:
                    raise ChatDeletedError("This chat was deleted. Start a new chat to go on.")
                database.execute("INSERT INTO chats VALUES (?, ?, ?)", (chat, title, _now()))
            others = self._turns(database, chat, last_turn or 0, limit)
            cursor = database.execute(
                "INSERT INTO turns (chat, question) VALUES (?, ?)", (chat, question)
            )
            return cursor.lastrowid or 0, others

    def add_event(self, turn: int, event: dict[str, Any]) -> None:
        """Raises ChatDeletedError if the turn was deleted in the meantime."""
        with self._open() as database:
            cursor = database.execute(
                "INSERT INTO events (turn, event) SELECT id, ? FROM turns WHERE id = ?",
                (json.dumps(event), turn),
            )
        if not cursor.rowcount:
            raise ChatDeletedError("This chat was deleted, so the rest of the answer isn’t saved.")

    def delete_chat(self, chat: str) -> str | None:
        """Remove a chat and its text from the file. It is no error if it is already gone.

        Returns a text for the user if it is gone, but parts of it can still be in the file.
        """
        with self._open() as database:
            with _transaction(database):
                if database.execute("DELETE FROM chats WHERE id = ?", (chat,)).rowcount:
                    database.execute("INSERT OR IGNORE INTO cleanup VALUES (1)")
            return self._clean_up(database)

    def delete_all(self) -> tuple[list[str], str | None]:
        """Remove all chats. Returns their IDs, and the same text as `delete_chat`."""
        with self._open() as database:
            with _transaction(database):
                rows = database.execute("DELETE FROM chats RETURNING id").fetchall()
                if rows:
                    database.execute("INSERT OR IGNORE INTO cleanup VALUES (1)")
            return [chat for (chat,) in rows], self._clean_up(database)

    def clean_up(self) -> str | None:
        """Finish a deletion that was interrupted. Doesn't create the file."""
        if not self.path.exists():
            return None
        with self._open() as database:
            return self._clean_up(database)

    def _clean_up(self, database: sqlite3.Connection) -> str | None:
        """Write the whole file again, without what was deleted.

        `secure_delete` alone is not enough: when SQLite moves rows between pages, it can leave
        parts of old ones behind.
        """
        if not database.execute("SELECT 1 FROM cleanup").fetchone():
            return None
        try:
            database.execute("VACUUM")
            database.execute("DELETE FROM cleanup")
        except sqlite3.Error as error:
            return (
                f"The chat is deleted, but parts of its text can still be in {self.path}: {error}. "
                "Tuxly tries again when it deletes another chat, and each time it starts."
            )
        return None
