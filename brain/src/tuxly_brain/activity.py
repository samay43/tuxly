"""Shows the activity log in the terminal and to the window, and exports it to a file."""

import argparse
import asyncio
import os
import stat
import sys
import tempfile
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI
from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import JSONResponse

from .terminal import show_progress, terminal_approval
from .tools.activity_log import MAX_ACTIONS, Action, ActivityLogError, load, log_path
from .tools.redact import redact
from .tools.undo import undo

# As many as the window shows. The rest is in an export.
RECENT = 30
# Left out for the window: what only Tuxly needs, and what can be long.
NOT_SENT = {
    "tool",
    "plan",
    "process",
    "status",
    "details",
    "lines_left_out",
    "only_reads",
    "saved_file",
}

# Where the window can export to. The terminal can write anywhere.
FOLDERS = {"home": "", "documents": "Documents", "downloads": "Downloads"}


class ExportError(Exception):
    """The file can't be written. The message is written for the user."""


class FileExists(ExportError):
    """There is a file already, and the user hasn't said that it can be replaced."""


# As text


# For what only reads. It never has an end that leaves something behind.
READING = {
    "declined": "Not approved: a no, or no answer in time. Nothing was read",
    "stopped": "Stopped before it was started. Nothing was read",
    "done": "Approved and read",
    "failed": "Approved, but it could not be read",
    "unknown": "Approved and started. How it ended is not known, but it only reads",
}


def describe_state(action: Action) -> str:
    """How it went, in words that claim no more than what is known."""
    entry = action.entry
    if entry.only_reads and action.state in READING:
        return READING[action.state]
    match action.state:
        case "waiting":
            return "Waiting for its turn"
        case "asking":
            return "Waiting for your decision"
        case "declined":
            return "Not approved: a no, or no answer in time. Nothing was changed"
        case "stopped":
            return "Stopped before it was started. Nothing was changed"
        case "not_run":
            return "Not done, because the plan ended before it"
        case "running":
            return "Approved and started. No end has been noted yet"
        case "partial":
            return "Approved, but it ended before all steps were done"
        case "done" if action.steps:
            return "Approved. All steps were done and checked"
        case "done":
            text = "Approved and done"
            if entry.stopped:
                text += ", after you had stopped the answer"
            if entry.confirmed is False:
                text += ", but the check could not confirm it"
            elif entry.confirmed:
                text += ". The check confirmed it"
            return text
        case "failed":
            text = "Approved, but it failed" if entry.decided_at else "It could not be made"
            return text + (
                ". Nothing was changed" if entry.nothing_done else ". A part of it may be done"
            )
    return "Approved and started. How it ended is not known, so check before you do it again"


def _time(value: str | None) -> str:
    return f"{datetime.fromisoformat(value).astimezone():%Y-%m-%d %H:%M:%S}" if value else ""


def _facts(action: Action) -> Iterable[tuple[str, str]]:
    entry = action.entry
    yield "Result", describe_state(action)
    yield "Goal, in the model's words", entry.goal
    yield "Command", entry.command
    yield "What it does", entry.explanation
    yield "Reason, in the model's words", entry.reason
    root = ", needs administrator rights" if entry.needs_root else ""
    yield "Risk", f"{entry.risk}{root}" if entry.risk else ""
    yield "Decided", _time(entry.decided_at)
    yield "Ended", _time(entry.ended_at)
    yield "What changes", entry.details
    if entry.lines_left_out:
        yield "What changes", f"{entry.lines_left_out} lines were shown to you. They are not saved."
    yield "What the tool reported", entry.result
    yield "What the check found", entry.found
    yield "Undo", action.undo
    yield "Old version", entry.old_version


def _lines(action: Action, title: str, indent: str) -> Iterable[str]:
    yield f"{indent}{title}"
    for label, text in _facts(action):
        lines = text.splitlines()
        if len(lines) == 1:
            yield f"{indent}  {label}: {lines[0]}"
        elif lines:
            yield f"{indent}  {label}:"
            # With a mark, so that output of a command can't look like a line from Tuxly.
            yield from (f"{indent}    | {line}" for line in lines)


def as_text(actions: Sequence[Action]) -> str:
    lines: list[str] = []
    for action in actions:
        kind = "Reading" if action.entry.only_reads else "Change"
        if action.steps:
            kind = f"Plan with {len(action.steps)} steps"
        lines += _lines(action, f"{_time(action.entry.asked_at)}  {kind}", "")
        for step in action.steps:
            text = step.entry.action
            title = f"Step {step.entry.step}: {text[:1].upper()}{text[1:]}"
            lines += _lines(step, title, "  ")
        lines.append("")
    # Output of a command can hold characters that move the cursor and hide other lines.
    return "\n".join(
        "".join(char if char.isprintable() or char == "\t" else "\ufffd" for char in line)
        for line in lines
    )


def export_text(actions: Sequence[Action]) -> str:
    # Hidden again, because Tuxly may know more kinds of secrets now than when this was saved.
    return redact(
        "Tuxly's activity log: what it asked you to approve on this computer, newest first.\n"
        f"Exported on {datetime.now().astimezone():%Y-%m-%d %H:%M:%S %Z}. "
        f"Tuxly keeps the last {MAX_ACTIONS} of them.\n"
        "Text that looks like a password, token or key is hidden, but Tuxly can't recognise every "
        "secret. Read this before you share it.\n\n"
        f"{as_text(actions) or 'Nothing yet.'}\n"
    )


# As a file


def _write(file: int, text: str) -> None:
    with os.fdopen(file, "w", encoding="utf-8", errors="replace") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())


def _create(target: str, text: str, folder: int | None = None) -> None:
    """Write a new file. Fails if anything is there, also a link, so nothing is overwritten."""
    file = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=folder)
    try:
        _write(file, text)
    except BaseException:
        # Tuxly has just made it, and half a log could be taken for all of it.
        os.unlink(target, dir_fd=folder)
        raise


def write_export(target: str, replace: bool = False) -> None:
    """Write the log to this file, which only the user can read. `target` is an absolute path."""
    text = export_text(load())
    folder = os.path.dirname(target)
    if os.path.isdir(target):
        raise ExportError(f"{target} is a folder. Add a name for the file.")
    try:
        if not replace:
            _create(target, text)
            return
        if os.path.lexists(target) and not stat.S_ISREG(os.lstat(target).st_mode):
            raise ExportError(f"{target} is not an ordinary file, so it is not replaced.")
        # The old file stays until the new one is complete.
        file, temporary = tempfile.mkstemp(dir=folder, prefix=".tuxly-")
        try:
            _write(file, text)
            os.replace(temporary, target)
        except BaseException:
            os.unlink(temporary)
            raise
    except FileExistsError:
        raise FileExists(f"{target} exists already.") from None
    except FileNotFoundError:
        raise ExportError(f"The folder {folder} doesn't exist.") from None
    except OSError as error:
        raise ExportError(f"{target} can't be written: {error.strerror}.") from None


def export_to(choice: str) -> str:
    """Write the log to a new file in one of FOLDERS, and return its path.

    Tuxly makes up the name, and the folder stays open while the file is made. So nothing that is
    put in its place in the meantime can send the file somewhere else.
    """
    text = export_text(load())
    folder = os.path.join(os.path.realpath(os.path.expanduser("~")), FOLDERS[choice])
    target = os.path.join(folder, _new_name())
    try:
        opened = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise ExportError(f"The folder {folder} doesn't exist.") from None
    except NotADirectoryError:
        raise ExportError(
            f"{folder} is a link or a file. `tuxly activity export FILE` can write anywhere."
        ) from None
    except OSError as error:
        raise ExportError(f"{folder} can't be opened: {error.strerror}.") from None
    try:
        _create(os.path.basename(target), text, opened)
    except FileExistsError:
        raise FileExists(f"{target} exists already.") from None
    except OSError as error:
        raise ExportError(f"{target} can't be written: {error.strerror}.") from None
    finally:
        os.close(opened)
    return target


def _new_name() -> str:
    return f"tuxly-activity-{datetime.now():%Y-%m-%d-%H%M%S}.txt"


# For the window


def _as_json(action: Action) -> dict[str, Any]:
    entry = action.entry
    values = {name: value for name, value in vars(entry).items() if name not in NOT_SENT}
    kind = "plan" if action.steps else "reading" if entry.only_reads else "change"
    return {
        **values,
        "kind": kind,
        "state": action.state,
        "summary": describe_state(action),
        "undo": action.undo,
        "can_undo": entry.can_undo,
        "steps": list(map(_as_json, action.steps)),
    }


class ExportRequest(BaseModel):
    """A folder from a short list and no path, so a request can't choose what is written where."""

    folder: Literal["home", "documents", "downloads"]


def add_routes(app: FastAPI) -> None:
    @app.exception_handler(ActivityLogError)
    async def problem(request: Request, error: ActivityLogError) -> JSONResponse:
        return JSONResponse({"error": f"{error}."}, status_code=503)

    # Not async, so FastAPI runs them in a thread.
    @app.get("/activity")
    def recent() -> dict[str, Any]:
        return {"actions": list(map(_as_json, load(RECENT)))}

    @app.post("/activity/export")
    def export(request: ExportRequest) -> JSONResponse:
        try:
            return JSONResponse({"path": export_to(request.folder)})
        except ExportError as error:
            return JSONResponse({"error": str(error)}, status_code=400)


# For the terminal


def add_command(commands: Any) -> None:
    activity = commands.add_parser(
        "activity", help="see or export what Tuxly asked to change, and what came of it"
    )
    actions = activity.add_subparsers(dest="action", required=True)
    actions.add_parser("show", help="show the whole activity log")
    actions.add_parser("undo", help="choose a change to a config file, and undo it")
    export = actions.add_parser("export", help="write the activity log to a text file")
    export.add_argument("file", help="for example ~/tuxly-activity.txt")


def _confirmed(question: str) -> bool:
    try:
        return input(question).strip().lower() in ("y", "yes")
    except EOFError:
        return False


def _undo() -> int:
    approve = terminal_approval()
    if approve is None:
        print("error: undoing a change needs a terminal, to ask you about it", file=sys.stderr)
        return 1
    entries = [
        each.entry for action in load() for each in (action, *action.steps) if each.entry.can_undo
    ]
    if not entries:
        print("There is no change that Tuxly can undo by itself. `tuxly activity show` has more.")
        return 0
    for number, entry in enumerate(entries, start=1):
        print(f"{number}. {_time(entry.ended_at)}  {entry.command}")
    try:
        choice = input("\nWhich one? A number, or Enter for none: ").strip()
    except EOFError:
        choice = ""
    if choice not in map(str, range(1, len(entries) + 1)):
        print("Nothing was undone.")
        return 1 if choice else 0
    result = asyncio.run(undo(entries[int(choice) - 1].id, approve, show_progress))
    print(result.text)
    return 1 if result.is_error else 0


def run_command(args: argparse.Namespace) -> int:
    try:
        if args.action == "show":
            print(f"Stored in {log_path()}\n\n{as_text(load()) or 'Nothing yet.'}")
            return 0
        if args.action == "undo":
            return _undo()
        target = os.path.abspath(Path(args.file).expanduser())
        try:
            write_export(target)
        except FileExists as error:
            if not _confirmed(f"{error} Replace it? [y/N] "):
                print("Nothing was written.")
                return 1
            write_export(target, replace=True)
        print(f"Written to {target}")
    except (ActivityLogError, ExportError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0
