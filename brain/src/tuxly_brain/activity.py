"""Shows the activity log in the terminal and to the window, and exports it to a file."""

import argparse
import os
import stat
import sys
import tempfile
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, StrictBool
from starlette.requests import Request
from starlette.responses import JSONResponse

from .tools.activity_log import MAX_ACTIONS, Action, ActivityLogError, load, log_path
from .tools.redact import redact

# As many as the window shows. The rest is in an export.
RECENT = 30
# Left out for the window: what only Tuxly needs, and what can be long.
NOT_SENT = {"tool", "plan", "process", "status", "details", "lines_left_out"}


class ExportError(Exception):
    """The file can't be written. The message is written for the user."""


class FileExists(ExportError):
    """There is a file already, and the user hasn't said that it can be replaced."""


# As text


def describe_state(action: Action) -> str:
    """How it went, in words that claim no more than what is known."""
    entry = action.entry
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
    yield "Undo", entry.undo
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
        kind = f"Plan with {len(action.steps)} steps" if action.steps else "Change"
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
        "Tuxly's activity log: what it asked to change on this computer, newest first.\n"
        f"Exported on {datetime.now().astimezone():%Y-%m-%d %H:%M:%S %Z}. "
        f"Tuxly keeps the last {MAX_ACTIONS} changes and plans.\n"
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


def write_export(target: str, replace: bool = False) -> None:
    """Write the log to this file, which only the user can read. `target` is an absolute path."""
    text = export_text(load())
    folder = os.path.dirname(target)
    if os.path.isdir(target):
        raise ExportError(f"{target} is a folder. Add a name for the file.")
    try:
        if not replace:
            # Fails if anything is there, also a link, so nothing can be overwritten.
            file = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                _write(file, text)
            except BaseException:
                # Tuxly has just made it, and half a log could be taken for all of it.
                os.unlink(target)
                raise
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


# For the window


def _as_json(action: Action) -> dict[str, Any]:
    entry = action.entry
    values = {name: value for name, value in vars(entry).items() if name not in NOT_SENT}
    kind = "plan" if action.steps else "change"
    return {
        **values,
        "kind": kind,
        "state": action.state,
        "summary": describe_state(action),
        "steps": list(map(_as_json, action.steps)),
    }


class ExportRequest(BaseModel):
    path: str
    replace: StrictBool = False


def _in_home(path: str) -> str:
    """The real path of a file in the home folder. The window can't write anywhere else."""
    home = os.path.realpath(os.path.expanduser("~"))
    if path.startswith("~/"):
        path = os.path.join(home, path[2:])
    if not path.startswith("/") or not path.isprintable() or path.endswith("/"):
        raise ExportError("Write a path such as ~/Documents/tuxly-activity.txt.")
    # The folder's real path, but not that of the file, so that a link in its place is noticed.
    target = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
    if not target.startswith(home + os.sep):
        raise ExportError(
            "Choose a place in your home folder. `tuxly activity export` can write anywhere else."
        )
    return target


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
            target = _in_home(request.path)
            write_export(target, request.replace)
        except ExportError as error:
            exists = isinstance(error, FileExists)
            return JSONResponse(
                {"error": str(error), "exists": exists}, status_code=409 if exists else 400
            )
        return JSONResponse({"path": target})


# For the terminal


def add_command(commands: Any) -> None:
    activity = commands.add_parser(
        "activity", help="see or export what Tuxly asked to change, and what came of it"
    )
    actions = activity.add_subparsers(dest="action", required=True)
    actions.add_parser("show", help="show the whole activity log")
    export = actions.add_parser("export", help="write the activity log to a text file")
    export.add_argument("file", help="for example ~/tuxly-activity.txt")


def _confirmed(question: str) -> bool:
    try:
        return input(question).strip().lower() in ("y", "yes")
    except EOFError:
        return False


def run_command(args: argparse.Namespace) -> int:
    try:
        if args.action == "show":
            print(f"Stored in {log_path()}\n\n{as_text(load()) or 'Nothing yet.'}")
            return 0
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
