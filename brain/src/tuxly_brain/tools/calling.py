"""How every tool is called, by itself or as a step of a plan."""

import asyncio
from collections.abc import Callable
from typing import Any, TypeVar

from .base import (
    Approve,
    Change,
    ChangeTool,
    Tool,
    ToolFailed,
    ToolInputError,
    ToolRefused,
    ToolResult,
)
from .redact import redact

T = TypeVar("T")


def problem_with(tool: Tool | ChangeTool, arguments: dict[str, Any]) -> str | None:
    unknown = sorted(set(arguments) - set(tool.input_schema["properties"]))
    if unknown:
        return f"Unknown arguments: {', '.join(unknown)}"
    missing = sorted(set(tool.input_schema.get("required", [])) - set(arguments))
    if missing:
        return f"Missing arguments: {', '.join(missing)}"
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


async def make_if_approved(change: Change, approve: Approve) -> ToolResult | None:
    """Ask, and make the change after a yes. Returns None if there was none.

    This is the only place that makes a change.
    """
    # Only a real True counts, so a mistake elsewhere can't turn into a yes.
    if await approve(change) is not True:
        return None
    try:
        result = await asyncio.to_thread(call, change.make)
    except asyncio.CancelledError:
        change.cancel()
        raise
    return result if isinstance(result, ToolResult) else ToolResult(redact(result))
