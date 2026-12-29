"""The tool registry: the only place that lists what Tuxly can do to a system."""

import asyncio
import json
from collections.abc import Callable
from typing import Any, TypeVar

from . import (
    change_service,
    cleanup_candidates,
    config_files,
    developer_packages,
    disk_usage,
    disks_and_partitions,
    download,
    flathub,
    folders,
    git_clone,
    largest_files,
    largest_folders,
    machine_profile,
    memory,
    network_status,
    recent_logs,
    run_readonly,
    services,
    system_overview,
    system_packages,
    vendor_repositories,
)
from .allowlist import ALLOWLIST
from .base import (
    Approve,
    Change,
    ChangeTool,
    Label,
    Tool,
    ToolFailed,
    ToolInputError,
    ToolRefused,
    ToolResult,
)
from .redact import redact

__all__ = [
    "TOOLS",
    "Approve",
    "Change",
    "ChangeTool",
    "Label",
    "Tool",
    "ToolFailed",
    "ToolInputError",
    "ToolRefused",
    "ToolResult",
    "run_tool",
    "use_tool",
]

T = TypeVar("T")

TOOLS: dict[str, Tool | ChangeTool] = {
    tool.name: tool
    for tool in (
        network_status.TOOL,
        recent_logs.TOOL,
        services.TOOL,
        system_overview.TOOL,
        disk_usage.TOOL,
        largest_folders.TOOL,
        largest_files.TOOL,
        disks_and_partitions.TOOL,
        cleanup_candidates.TOOL,
        run_readonly.TOOL,
        machine_profile.TOOL,
        memory.RECALL,
        memory.ADD_NOTE,
        memory.SET_PREFERENCE,
        folders.LIST,
        config_files.READ,
        flathub.SEARCH,
        change_service.TOOL,
        system_packages.TOOL,
        flathub.TOOL,
        developer_packages.TOOL,
        vendor_repositories.TOOL,
        config_files.TOOL,
        git_clone.TOOL,
        folders.CREATE,
        download.TOOL,
    )
}


NO_ONE_TO_ASK = (
    "Nothing was changed: there is no one to approve it here. Changes can only be approved in "
    "Tuxly's window, or when `tuxly ask` or `tuxly chat` runs in a terminal. Say so, and show the "
    "command to run instead."
)
SAID_NO = (
    "Nothing was changed: the person said no, or didn't answer in time. Respect that: don't ask "
    "for the same thing again or try another way to do it. Finish your answer without it."
)


def _problem(tool: Tool | ChangeTool, arguments: dict[str, Any]) -> str | None:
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


def _no_such_tool(name: str) -> str:
    problem = f"There is no tool called {name!r}."
    # Small models often take a command from the description of run_readonly for a tool.
    words = str(name).split()
    if words and words[0] in ALLOWLIST:
        call = json.dumps({"command": words[0], "arguments": words[1:]})
        problem += f" It is a command: call run_readonly with {call}."
    return problem


def _call(function: Callable[..., T], **arguments: Any) -> T | ToolResult:
    """Run part of a tool. Expected problems come back as errors the model can act on."""
    try:
        return function(**arguments)
    except ToolInputError as error:
        return ToolResult(f"Invalid input: {error}", is_error=True)
    except ToolRefused as error:
        return ToolResult(f"Refused: {error}", is_error=True)
    except ToolFailed as error:
        # It can have the output of a command in it.
        return ToolResult(redact(str(error)), is_error=True)


def run_tool(name: str, arguments: dict[str, Any]) -> ToolResult:
    """Run a tool that changes nothing. A ChangeTool is refused, and needs `use_tool`."""
    tool = TOOLS.get(name)
    if tool is None:
        return ToolResult(_no_such_tool(name), is_error=True)
    if isinstance(tool, ChangeTool):
        return ToolResult(NO_ONE_TO_ASK, is_error=True)
    if problem := _problem(tool, arguments):
        return ToolResult(problem, is_error=True)
    result = _call(tool.func, **arguments)
    return result if isinstance(result, ToolResult) else ToolResult(result)


async def use_tool(
    name: str, arguments: dict[str, Any], approve: Approve | None = None
) -> ToolResult:
    """Run any tool for a model. Every backend goes through here.

    A change is made only if `approve` returns True for it. Without `approve`, none is.
    """
    tool = TOOLS.get(name)
    if not isinstance(tool, ChangeTool):
        # Tools wait on commands, so a thread keeps the event loop free.
        return await asyncio.to_thread(run_tool, name, arguments)
    if problem := _problem(tool, arguments):
        return ToolResult(problem, is_error=True)
    # Looking up what would change can take a while, for example with a package manager.
    change = await asyncio.to_thread(_call, tool.plan, **arguments)
    if isinstance(change, ToolResult):
        return change
    if approve is None:
        return ToolResult(NO_ONE_TO_ASK, is_error=True)
    # Only a real True counts, so a mistake elsewhere can't turn into a yes.
    if await approve(change) is not True:
        return ToolResult(SAID_NO, is_error=True)
    try:
        result = await asyncio.to_thread(_call, change.make)
    except asyncio.CancelledError:
        change.cancel()
        raise
    return result if isinstance(result, ToolResult) else ToolResult(redact(result))
