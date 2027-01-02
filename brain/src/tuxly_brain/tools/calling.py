"""How every tool is called, by itself or as a step of a plan."""

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import asdict, replace
from typing import Any, TypeVar

from .activity_log import Recorded
from .base import (
    Approve,
    Change,
    ChangeEnded,
    ChangeTool,
    NotConfirmed,
    NothingDone,
    Plan,
    PlanStep,
    Report,
    Tool,
    ToolFailed,
    ToolInputError,
    ToolRefused,
    ToolResult,
)
from .redact import redact

T = TypeVar("T")
Asked = TypeVar("Asked", Change, Plan)
NOT_LOGGED = (
    "How this ended could not be saved in the activity log. That doesn't change what was done, so "
    "don't do it again because of this."
)
logger = logging.getLogger(__name__)
# asyncio itself doesn't keep tasks alive.
_reporting: set[asyncio.Task[None]] = set()


def problem_with(tool: Tool | ChangeTool, arguments: dict[str, Any]) -> str | None:
    # Not every backend checks what the model wrote.
    if not isinstance(arguments, dict):
        return "The arguments must be an object with a value for each name."
    unknown = sorted(set(arguments) - set(tool.input_schema["properties"]))
    if unknown:
        return f"Unknown arguments: {', '.join(unknown)}"
    missing = sorted(set(tool.input_schema.get("required", [])) - set(arguments))
    if missing:
        names = ", ".join(tool.input_schema["properties"])
        return f"Missing arguments: {', '.join(missing)}. This tool takes: {names}."
    return None


def explain(error: ToolInputError | ToolRefused | ToolFailed) -> str:
    if isinstance(error, ToolInputError):
        return f"Invalid input: {error}"
    if isinstance(error, ToolRefused):
        return f"Refused: {error}"
    # It can have the output of a command in it.
    return redact(str(error))


def call(function: Callable[..., T], *args: Any, **arguments: Any) -> T | ToolResult:
    """Run part of a tool. Expected problems come back as errors the model can act on."""
    try:
        return function(*args, **arguments)
    except (ToolInputError, ToolRefused, ToolFailed) as error:
        return ToolResult(explain(error), is_error=True)


async def tell(report: Report | None, event: ChangeEnded | PlanStep) -> None:
    """Report something. A change that is made stays made, so a problem here must not hide it."""
    if report is None:
        return
    try:
        await report(event)
    except Exception:
        logger.exception("Could not report how a change went")


def begin(recorded: Recorded) -> None:
    """Log that this starts now. Raises NothingDone if it must not."""
    nothing = "Nothing was read" if recorded.entry.only_reads else "Nothing was changed"
    if not recorded.begin():
        raise NothingDone(f"Stopped before it was started. {nothing}.")
    recording = recorded.recording
    if not recording.save() and recording.is_in_log:
        # Otherwise the log would go on saying that nobody has decided yet.
        problem = f"{nothing}, because this can't be logged. {recording.problem}."
        recorded.end("failed", problem, nothing_done=True)
        raise NothingDone(problem)


def save_soon(recorded: Recorded) -> None:
    """Save without waiting, so that stopping never takes longer. Tuxly finishes it at its end."""
    asyncio.get_running_loop().run_in_executor(None, recorded.recording.save)


def with_log_problem(result: ToolResult, recorded: Recorded) -> ToolResult:
    problem = recorded.recording.problem
    if not problem or problem in result.text:
        return result
    return replace(result, text=f"{result.text}\n\n{NOT_LOGGED} {problem}.")


async def ask_and_log(asked: Asked, recorded: Recorded, approve: Approve) -> tuple[Asked, bool]:
    """Ask about a change or a plan, and log that. Returns what the user saw, and their answer."""
    recording = recorded.recording
    try:
        await asyncio.to_thread(recording.save)
        if recording.problem and not recording.is_in_log:
            # No reason to refuse it: on a full disk, this can be the change that makes room.
            asked = replace(asked, not_logged=recording.problem)
        # Only a real True counts, so a mistake elsewhere can't turn into a yes.
        approved = await approve(asked) is True
        if not approved:
            recorded.decline()
            await asyncio.to_thread(recording.save)
    except BaseException:
        recorded.stop()
        save_soon(recorded)
        raise
    return asked, approved


def _how_to_undo(change: Change) -> dict[str, str]:
    """What the log keeps for that, after a change that did something."""
    old_version, saved_file = change.old_version(), change.saved_file()
    undo: str | ToolResult = change.undo
    if change.undo_now is not None:
        undo = call(change.undo_now, old_version)
        if isinstance(undo, ToolResult):
            # Tuxly can't look at what is different, so this is what was known before.
            undo = change.undo
    values = {
        "old_version": old_version or "",
        "saved_file": json.dumps(asdict(saved_file)) if saved_file else "",
    }
    # The entry of a step has one already, from the plan.
    return {**values, "undo": undo} if undo else values


def _make(change: Change, recorded: Recorded) -> str:
    """Make the change, and log its start and its end. In a thread, so a stop doesn't end this."""
    begin(recorded)
    try:
        result = change.make()
        recorded.end("done", result, **_how_to_undo(change))
    except NotConfirmed as error:
        # It was made without an error, but the tool saw afterwards that it didn't work.
        recorded.end("done", confirmed=False, found=explain(error), **_how_to_undo(change))
        raise
    except (ToolInputError, ToolRefused, ToolFailed) as error:
        # A refusal comes from a last look before the change.
        nothing_done = change.only_reads or isinstance(error, NothingDone | ToolRefused)
        undo = {} if nothing_done else _how_to_undo(change)
        recorded.end("failed", explain(error), nothing_done=nothing_done, **undo)
        raise
    except BaseException:
        recorded.end("unknown")
        raise
    finally:
        recorded.recording.save()
    return result


# The only tools whose requests may say that they change nothing. After them, the person reads that
# nothing was changed, whatever happened.
READING_TOOLS = frozenset({"disk_health"})


async def make_if_approved(
    change: Change, recorded: Recorded, approve: Approve, report: Report | None = None
) -> ToolResult | None:
    """Ask, make the change after a yes, and report how it ended. Returns None without a yes.

    This is the only place that makes a change, so it is also the one where each is logged.
    `recorded` is its entry in the log, with the name of the tool that wants it.
    """
    tool = recorded.entry.tool
    if change.only_reads and tool not in READING_TOOLS:
        # A mistake in Tuxly itself. The person would be told something untrue.
        raise RuntimeError(f"{tool} makes changes, so it can't say that it only reads.")
    recorded.ask(change)
    change, approved = await ask_and_log(change, recorded, approve)
    if not approved:
        return None
    try:
        result = await asyncio.to_thread(call, _make, change, recorded)
    except asyncio.CancelledError:
        # First, so that a change that has not begun yet never does.
        recorded.stop()
        save_soon(recorded)
        change.cancel()
        # Not waited for, so that stopping never takes longer because of this.
        task = asyncio.create_task(tell(report, ChangeEnded(change, None)))
        _reporting.add(task)
        task.add_done_callback(_reporting.discard)
        raise
    except Exception:
        await tell(report, ChangeEnded(change, None, recorded.recording.problem))
        raise
    if not isinstance(result, ToolResult):
        result = ToolResult(redact(result))
    await tell(report, ChangeEnded(change, result, recorded.recording.problem))
    return with_log_problem(result, recorded)
