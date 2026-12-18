"""The tool registry: the only place that lists what Tuxly can do to a system."""

from typing import Any

from . import network_status, recent_logs, services, system_overview
from .base import Tool, ToolInputError, ToolResult

__all__ = ["TOOLS", "Tool", "ToolInputError", "ToolResult", "run_tool"]

TOOLS: dict[str, Tool] = {
    tool.name: tool
    for tool in (
        network_status.TOOL,
        recent_logs.TOOL,
        services.TOOL,
        system_overview.TOOL,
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
    try:
        return ToolResult(tool.func(**arguments))
    except ToolInputError as error:
        return ToolResult(f"Invalid input: {error}", is_error=True)
