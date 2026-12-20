"""The tool registry: the only place that lists what Tuxly can do to a system."""

from typing import Any

from . import (
    cleanup_candidates,
    disk_usage,
    disks_and_partitions,
    largest_files,
    largest_folders,
    machine_profile,
    memory,
    network_status,
    recent_logs,
    run_readonly,
    services,
    system_overview,
)
from .base import Tool, ToolFailed, ToolInputError, ToolRefused, ToolResult

__all__ = ["TOOLS", "Tool", "ToolFailed", "ToolInputError", "ToolRefused", "ToolResult", "run_tool"]

TOOLS: dict[str, Tool] = {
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
    )
}


def run_tool(name: str, arguments: dict[str, Any]) -> ToolResult:
    """Run a tool for a model. Bad requests come back as errors the model can correct."""
    tool = TOOLS.get(name)
    if tool is None:
        return ToolResult(f"There is no tool called {name!r}.", is_error=True)
    unknown = sorted(set(arguments) - set(tool.input_schema["properties"]))
    if unknown:
        return ToolResult(f"Unknown arguments: {', '.join(unknown)}", is_error=True)
    missing = sorted(set(tool.input_schema.get("required", [])) - set(arguments))
    if missing:
        return ToolResult(f"Missing arguments: {', '.join(missing)}", is_error=True)
    try:
        return ToolResult(tool.func(**arguments))
    except ToolInputError as error:
        return ToolResult(f"Invalid input: {error}", is_error=True)
    except ToolRefused as error:
        return ToolResult(f"Refused: {error}", is_error=True)
    except ToolFailed as error:
        return ToolResult(str(error), is_error=True)
