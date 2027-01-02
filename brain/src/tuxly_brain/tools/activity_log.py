"""The activity log: what Tuxly asked to change on this computer, and what came of it.

It is a SQLite file of its own, readable only by the user, so it stays when the memory or the chats
are deleted. An entry is written before the person is asked, before the change starts and after it.
So if Tuxly or the computer stops in between, the entry says how far it got, and never more.
"""

import logging
import os
import sqlite3
import threading
import uuid
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import astuple, dataclass, field, fields, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar, Literal

from .base import Change, Plan
from .memory_store import memory_path
from .redact import redact

logger = logging.getLogger(__name__)

# The oldest ones are deleted beyond this. A plan counts as one, with all of its steps.
MAX_ACTIONS = 2000
# Enough for every package of an update of the whole system, which can be more than a thousand.
MAX_DETAILS = 200_000
MAX_RESULT = 4000
# How long undoing the change of a file is offered. The copies of old versions are kept for longer.
OFFER_UNDO = timedelta(days=90)
# How long to wait for another Tuxly that is writing.
BUSY_TIMEOUT_S = 2
# Each entry brings the file from the version with its index to the next one. Never change an entry
# that was released: add another one.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """CREATE TABLE entries (
            position INTEGER PRIMARY KEY AUTOINCREMENT,
            id TEXT NOT NULL UNIQUE,
            plan TEXT REFERENCES entries (id) ON DELETE CASCADE,
            step INTEGER,
            tool TEXT NOT NULL,
            status TEXT NOT NULL,
            process TEXT NOT NULL,
            goal TEXT NOT NULL,
            action TEXT NOT NULL,
            command TEXT NOT NULL,
            explanation TEXT NOT NULL,
            risk TEXT,
            needs_root INTEGER NOT NULL,
            only_reads INTEGER NOT NULL,
            reason TEXT NOT NULL,
            details TEXT NOT NULL,
            lines_left_out INTEGER NOT NULL,
            nothing_done INTEGER NOT NULL,
            stopped INTEGER NOT NULL,
            result TEXT NOT NULL,
            confirmed INTEGER,
            found TEXT NOT NULL,
            undo TEXT NOT NULL,
            old_version TEXT NOT NULL,
            asked_at TEXT,
            decided_at TEXT,
            ended_at TEXT
        )""",
        "CREATE INDEX steps_of_plan ON entries (plan)",
    ),
    ("ALTER TABLE entries ADD COLUMN saved_file TEXT NOT NULL DEFAULT ''",),
)

Status = Literal[
    "waiting", "asking", "declined", "stopped", "started", "done", "failed", "partial", "unknown"
]


# Here it is certain that this entry changed nothing.
NOTHING_CHANGED = ("waiting", "asking", "declined", "stopped")
LOOK_FIRST = (
    "It is not certain what Tuxly did here, so look first whether there is anything to undo."
)


class ActivityLogError(Exception):
    """The log can't be used. The message is written for the user."""


def _process() -> str:
    """Tells this run of Tuxly from every other one, also after a restart of the computer."""
    try:
        return f"{_boot()} {os.getpid()} {_started(os.getpid())}"
    except (OSError, IndexError):
        # Then its unfinished entries count as cut off, which claims nothing wrong.
        return ""


def _boot() -> str:
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def _started(pid: int) -> str:
    """When a process started. The name before that can have spaces and brackets in it."""
    return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[19]


def _is_running(process: str) -> bool:
    try:
        boot, pid, started = process.split()
        return boot == _boot() and started == _started(int(pid))
    except (OSError, ValueError, IndexError):
        return False


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Entry:
    """A change, a plan, or a step of a plan, which has the ID of its `plan`.

    The status says what is certain:

    - `waiting`: a step that the plan has not come to
    - `asking`: the person has not decided yet, so nothing was changed
    - `declined`: a no, or no answer in time
    - `stopped`: the answer was stopped before the change was started
    - `started`: approved. It may be done, or only in part
    - `done`, `failed`: what the tool reported
    - `partial`: a plan that ended before its last step was done
    - `unknown`: it broke off in a way that Tuxly doesn't know

    `nothing_done` means that a failed change certainly changed nothing, and `stopped` that the
    answer was stopped while the change was being made. `confirmed` is what a check afterwards
    came to, if there was one, and `found` says what it found. `old_version` is a file that can be
    put back, and `saved_file` a SavedFile as JSON. `undo` says how to undo it if it was made.
    Whether it was is only in the status, so use `Action.undo` instead.
    """

    tool: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    plan: str | None = None
    step: int | None = None
    status: Status = "asking"
    process: str = field(default_factory=_process)
    goal: str = ""
    action: str = ""
    command: str = ""
    explanation: str = ""
    risk: str | None = None
    needs_root: bool = False
    # Asked about because the system wants the password for it, but it changes nothing.
    only_reads: bool = False
    reason: str = ""
    details: str = ""
    # Lines that the person saw and that are not saved, because they can be the content of a file.
    lines_left_out: int = 0
    nothing_done: bool = False
    stopped: bool = False
    result: str = ""
    confirmed: bool | None = None
    found: str = ""
    undo: str = ""
    old_version: str = ""
    saved_file: str = ""
    asked_at: str | None = None
    decided_at: str | None = None
    ended_at: str | None = None

    @property
    def can_undo(self) -> bool:
        """Can Tuxly undo it itself? Only the change of a file, and only for a while."""
        if not self.saved_file or self.ended_at is None:
            return False
        return datetime.now(UTC) - datetime.fromisoformat(self.ended_at) < OFFER_UNDO


COLUMNS = tuple(column.name for column in fields(Entry))
# Written by Tuxly itself and never by a model or a command, so nothing in them has to be hidden.
_PLAIN = {"id", "plan", "status", "process", "saved_file", "asked_at", "decided_at", "ended_at"}
_SAVE = (
    f"INSERT INTO entries ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))}) "
    f"ON CONFLICT (id) DO UPDATE SET {', '.join(f'{name} = excluded.{name}' for name in COLUMNS)}"
)


def _clean(name: str, value: object) -> object:
    """Without secrets, and without halves of characters, which can't be saved."""
    if name in _PLAIN or not isinstance(value, str):
        return value
    text = redact(value).encode(errors="replace").decode()
    # Only now, because half a secret would not be recognised any more.
    if name == "details" and len(text) > MAX_DETAILS:
        return f"{text[:MAX_DETAILS]}\n[{len(text) - MAX_DETAILS} more characters are not saved]"
    if name == "result" and len(text) > MAX_RESULT:
        return f"[...]\n{text[-MAX_RESULT:]}"
    return text


def log_path() -> Path:
    return memory_path().with_name("activity.db")


def _make_private(path: Path) -> None:
    """SQLite would let other users read a new file. Its journal gets the same permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    path.chmod(0o600)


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


def _version(database: sqlite3.Connection) -> int:
    version: int = database.execute("PRAGMA user_version").fetchone()[0]
    if version > len(MIGRATIONS):
        raise ActivityLogError(
            f"The activity log at {log_path()} was made by a newer version of Tuxly"
        )
    return version


@contextmanager
def _open() -> Iterator[sqlite3.Connection]:
    path = log_path()
    try:
        _make_private(path)
        # No isolation level: transactions are only where this file starts them.
        with closing(
            sqlite3.connect(path, timeout=BUSY_TIMEOUT_S, isolation_level=None)
        ) as database:
            version = _version(database)
            database.execute("PRAGMA foreign_keys = ON")
            # Overwrite deleted text instead of leaving it in the file.
            database.execute("PRAGMA secure_delete = ON")
            if version < len(MIGRATIONS):
                with _transaction(database):
                    # Read again, because another Tuxly can have done it in the meantime.
                    for statements in MIGRATIONS[_version(database) :]:
                        for statement in statements:
                            database.execute(statement)
                    database.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
            yield database
    except (sqlite3.Error, OSError) as error:
        raise ActivityLogError(f"The activity log at {path} can't be used: {error}") from error


def _save(entries: Sequence[Entry]) -> None:
    rows = [
        tuple(_clean(name, value) for name, value in zip(COLUMNS, astuple(entry), strict=True))
        for entry in entries
    ]
    with _open() as database, _transaction(database):
        # A plan comes before its steps, which refer to it.
        database.executemany(_SAVE, rows)
        database.execute(
            "DELETE FROM entries WHERE plan IS NULL AND position <= (SELECT position FROM entries "
            "WHERE plan IS NULL ORDER BY position DESC LIMIT 1 OFFSET ?)",
            (MAX_ACTIONS,),
        )


# Reading


@dataclass(frozen=True)
class Action:
    """A change, or a plan with its steps, as it is known now.

    `state` is the status with what follows from it: `running` or `asking` only while that Tuxly
    still runs, `unknown` for a change that nobody saw the end of, and `not_run` for a step that
    its plan never came to.
    """

    entry: Entry
    state: str
    steps: tuple["Action", ...] = ()

    @property
    def undo(self) -> str:
        """How to undo it. Unless it is certain that Tuxly made it, the text says so first."""
        undo = self.entry.undo
        if not undo or (self.state == "done" and self.entry.confirmed is not False):
            return undo
        return f"{LOOK_FIRST} {undo[:1].upper()}{undo[1:]}"


def _state(entry: Entry, plan: Entry | None) -> str:
    alive = _is_running(entry.process)
    match entry.status:
        case "waiting":
            going_on = plan is not None and plan.status in ("asking", "started")
            return "waiting" if alive and going_on else "not_run"
        case "asking" if not alive:
            # The start is saved before anything is changed, so this never got that far.
            return "stopped"
        case "started" if alive:
            return "running"
        case "started":
            return "unknown" if entry.tool != "run_plan" else "partial"
    return entry.status


def load(limit: int = -1) -> list[Action]:
    """The newest first. A limit of -1 means all of them. Doesn't create the file."""
    if not log_path().exists():
        return []
    columns = ", ".join(COLUMNS)
    with _open() as database:
        actions = [
            _entry(row)
            for row in database.execute(
                f"SELECT {columns} FROM entries WHERE plan IS NULL ORDER BY position DESC LIMIT ?",
                (limit,),
            )
        ]
        return [
            Action(
                entry,
                _state(entry, None),
                tuple(
                    Action(step, _state(step, entry))
                    for step in map(
                        _entry,
                        database.execute(
                            f"SELECT {columns} FROM entries WHERE plan = ? ORDER BY step",
                            (entry.id,),
                        ),
                    )
                ),
            )
            for entry in actions
        ]


def find(entry_id: str) -> Entry | None:
    """One change, also a step of a plan."""
    if not log_path().exists():
        return None
    with _open() as database:
        row = database.execute(
            f"SELECT {', '.join(COLUMNS)} FROM entries WHERE id = ?", (entry_id,)
        ).fetchone()
    return None if row is None else _entry(row)


def _entry(row: tuple[object, ...]) -> Entry:
    values = dict(zip(COLUMNS, row, strict=True))
    for name in ("needs_root", "only_reads", "nothing_done", "stopped", "confirmed"):
        if values[name] is not None:
            values[name] = bool(values[name])
    return Entry(**values)  # type: ignore[arg-type]


# Writing


class Recording:
    """A change, or a plan with its steps, while it happens.

    What is known is set at once, and `save` writes all of it from whatever thread. Writing can
    wait for another program, and has a lock of its own, so that setting something never waits.
    """

    # Those whose end is missing in the log. They are saved with the next one that can be.
    behind: ClassVar[set["Recording"]] = set()

    def __init__(self, entries: Sequence[Entry]) -> None:
        self.entries = list(entries)
        # Why the log is not up to date, for the user. Empty if it is.
        self.problem = ""
        # Is any of this in the log? Then the log would be wrong without what follows.
        self.is_in_log = False
        # Held only for a moment, because stopping needs it too.
        self.lock = threading.RLock()
        self.writing = threading.Lock()

    def save(self) -> bool:
        """Never raises, because a problem with the log must not hide what happened."""
        if not self._write():
            return False
        for other in list(Recording.behind):
            if not other._write():
                break
        return True

    def _write(self) -> bool:
        with self.writing:
            # Copied only now, so that nothing older is written after something newer.
            with self.lock:
                entries = list(self.entries)
            try:
                _save(entries)
            except ActivityLogError as error:
                self.problem = str(error)
            except Exception:
                logger.exception("Saving the activity log failed")
                self.problem = "Something went wrong inside Tuxly while saving the activity log"
            else:
                self.problem = ""
                self.is_in_log = True
                Recording.behind.discard(self)
                return True
            if self.is_in_log:
                Recording.behind.add(self)
            return False


class Recorded:
    """One entry of a recording."""

    def __init__(self, recording: Recording, index: int = 0) -> None:
        self.recording = recording
        self.index = index

    @property
    def entry(self) -> Entry:
        return self.recording.entries[self.index]

    def set(self, **values: object) -> None:
        with self.recording.lock:
            entry = replace(self.entry, **values)  # type: ignore[arg-type]
            if entry.only_reads or entry.nothing_done or entry.status in NOTHING_CHANGED:
                # Whoever sets it, and in whatever order: what is there now is the user's own.
                entry = replace(entry, undo="", old_version="", saved_file="")
            self.recording.entries[self.index] = entry

    def ask(self, change: Change) -> None:
        self.set(
            status="asking",
            command=change.command,
            explanation=change.explanation,
            risk=change.risk,
            needs_root=change.needs_root,
            only_reads=change.only_reads,
            reason=change.reason,
            details=change.details if change.log_details else "",
            lines_left_out=0 if change.log_details else len(change.details.splitlines()),
            asked_at=now(),
        )

    def decline(self) -> None:
        self.set(status="declined", decided_at=now(), ended_at=now())

    def begin(self) -> bool:
        """Returns False if the answer was stopped before this."""
        with self.recording.lock:
            if self.entry.status == "stopped":
                return False
            self.set(status="started", decided_at=now())
            return True

    def stop(self) -> None:
        """The answer was stopped. A change that has begun goes on, and its end is still saved."""
        with self.recording.lock:
            if self.entry.status == "asking":
                self.set(status="stopped", ended_at=now())
            elif self.entry.status == "started":
                self.set(stopped=True)

    def end(self, status: Status, result: str = "", **values: object) -> None:
        self.set(status=status, result=result, ended_at=now(), **values)


def record_change(tool: str) -> Recorded:
    return Recorded(Recording([Entry(tool)]))


def record_plan(tool: str, plan: Plan) -> Recorded:
    """The entry of the plan. Those of its steps come after it, so step 1 has the index 1."""
    whole = Entry(tool, goal=plan.goal, asked_at=now())
    steps = [
        Entry(
            step.tool,
            plan=whole.id,
            step=number,
            status="waiting",
            action=step.action,
            command=step.command,
            explanation=step.explanation,
            risk=step.risk,
            needs_root=step.needs_root,
            reason=step.reason,
            lines_left_out=len(step.details.splitlines()),
        )
        for number, step in enumerate(plan.steps, start=1)
    ]
    return Recorded(Recording([whole, *steps]))
