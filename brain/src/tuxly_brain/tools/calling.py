"""How every tool is called, by itself or as a step of a plan."""

import asyncio
import logging
from collections.abc import Callable
from typing import Any, TypeVar

from .base import (
    Approve,
    Change,
    ChangeEnded,
    ChangeTool,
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


# The only tools whose requests may say that they change nothing. After them, the person reads that
# nothing was changed, whatever happened.
READING_TOOLS = frozenset({"disk_health"})


async def make_if_approved(
    tool: str, change: Change, approve: Approve, report: Report | None = None
) -> ToolResult | None:
    """Ask, make the change after a yes, and report how it ended. Returns None without a yes.

    This is the only place that makes a change. `tool` is the name of the tool that wants it.
    """
    if change.only_reads and tool not in READING_TOOLS:
        # A mistake in Tuxly itself. The person would be told something untrue.
        raise RuntimeError(f"{tool} makes changes, so it can't say that it only reads.")
    # Only a real True counts, so a mistake elsewhere can't turn into a yes.
    if await approve(change) is not True:
        return None
    try:
        result = await asyncio.to_thread(call, change.make)
    except asyncio.CancelledError:
        change.cancel()
        # Not waited for, so that stopping never takes longer because of this.
        task = asyncio.create_task(tell(report, ChangeEnded(change, None)))
        _reporting.add(task)
        task.add_done_callback(_reporting.discard)
        raise
    except Exception:
        await tell(report, ChangeEnded(change, None))
        raise
    if not isinstance(result, ToolResult):
        result = ToolResult(redact(result))
    await tell(report, ChangeEnded(change, result))
    return result
