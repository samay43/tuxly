"""The tool registry: the only place that lists what Tuxly can do to a system."""

import asyncio
import json
from dataclasses import replace
from typing import Any

from . import (
    change_service,
    config_files,
    developer_packages,
    disk_health,
    disk_usage,
    disks_and_partitions,
    download,
    find_alternative,
    fix_hardware,
    flathub,
    folders,
    git_clone,
    hardware_status,
    largest_files,
    largest_folders,
    machine_profile,
    maintenance,
    memory,
    network_status,
    plans,
    project_folder,
    recent_logs,
    run_readonly,
    services,
    software,
    system_overview,
    system_packages,
    vendor_repositories,
)
from .activity_log import record_change
from .allowlist import ALLOWLIST
from .base import (
    Approve,
    Change,
    ChangeEnded,
    ChangeTool,
    Label,
    NothingDone,
    Plan,
    PlannedStep,
    PlanPart,
    PlanStep,
    Report,
    Tool,
    ToolFailed,
    ToolInputError,
    ToolRefused,
    ToolResult,
)
from .calling import call, make_if_approved, problem_with

__all__ = [
    "TOOLS",
    "Approve",
    "Change",
    "ChangeEnded",
    "ChangeTool",
    "Label",
    "Plan",
    "PlanStep",
    "PlannedStep",
    "PlanPart",
    "Report",
    "Tool",
    "NothingDone",
    "ToolFailed",
    "ToolInputError",
    "ToolRefused",
    "ToolResult",
    "run_tool",
    "use_tool",
]

TOOLS: dict[str, Tool | ChangeTool] = {
    tool.name: tool
    for tool in (
        network_status.TOOL,
        hardware_status.TOOL,
        recent_logs.TOOL,
        services.TOOL,
        system_overview.TOOL,
        disk_usage.TOOL,
        largest_folders.TOOL,
        largest_files.TOOL,
        disks_and_partitions.TOOL,
        disk_health.TOOL,
        maintenance.CHECK,
        run_readonly.TOOL,
        machine_profile.TOOL,
        memory.RECALL,
        memory.ADD_NOTE,
        memory.SET_PREFERENCE,
        folders.LIST,
        project_folder.TOOL,
        config_files.READ,
        software.TOOL,
        find_alternative.TOOL,
        change_service.TOOL,
        fix_hardware.TOOL,
        system_packages.TOOL,
        maintenance.TOOL,
        flathub.TOOL,
        developer_packages.TOOL,
        vendor_repositories.TOOL,
        config_files.TOOL,
        git_clone.TOOL,
        folders.CREATE,
        download.TOOL,
    )
}
# What a plan can be made of. The tool that makes plans is added after this, so it isn't one.
STEP_TOOLS = {
    name: tool
    for name, tool in TOOLS.items()
    if isinstance(tool, ChangeTool) and tool.effect is not None
}
TOOLS[plans.NAME] = plans.tool(STEP_TOOLS)


NO_ONE_TO_ASK = (
    "Nothing was changed: there is no one to approve it here. Changes can only be approved in "
    "Tuxly's window, or when `tuxly ask` or `tuxly chat` runs in a terminal. Say so, and show the "
    "command to run instead."
)
SAID_NO = (
    "Nothing was changed: the person said no, or didn't answer in time. Respect that: don't ask "
    "for the same thing again or try another way to do it. Finish your answer without it."
)
SAID_NO_TO_READING = SAID_NO.replace("Nothing was changed", "Nothing was read")


def _no_such_tool(name: str) -> str:
    problem = f"There is no tool called {name!r}."
    # Small models often take a command from the description of run_readonly for a tool.
    words = str(name).split()
    if words and words[0] in ALLOWLIST:
        call = json.dumps({"command": words[0], "arguments": words[1:]})
        problem += f" It is a command: call run_readonly with {call}."
    return problem


def run_tool(name: str, arguments: dict[str, Any]) -> ToolResult:
    """Run a tool that changes nothing. A ChangeTool is refused, and needs `use_tool`."""
    tool = TOOLS.get(name)
    if tool is None:
        return ToolResult(_no_such_tool(name), is_error=True)
    if isinstance(tool, ChangeTool):
        return ToolResult(NO_ONE_TO_ASK, is_error=True)
    if problem := problem_with(tool, arguments):
        return ToolResult(problem, is_error=True)
    result = call(tool.func, **arguments)
    return result if isinstance(result, ToolResult) else ToolResult(result)


def _with_undo(tool: ChangeTool, change: Change, arguments: dict[str, Any]) -> Change:
    """The same change, which also says how to undo it, as far as the tool knows that."""
    if tool.effect is None:
        return change
    values = {name: value for name, value in arguments.items() if name != "reason"}
    effect = call(tool.effect, **values)
    if isinstance(effect, ToolResult):
        return change
    return replace(change, undo=effect.undo, undo_now=effect.undo_now)


async def use_tool(
    name: str,
    arguments: dict[str, Any],
    approve: Approve | None = None,
    report: Report | None = None,
) -> ToolResult:
    """Run any tool for a model. Every backend goes through here.

    A change is made only if `approve` returns True for it. Without `approve`, none is.
    `report` hears how each approved change ended, and how far a plan is.
    """
    tool = TOOLS.get(name)
    if not isinstance(tool, ChangeTool):
        # Tools wait on commands, so a thread keeps the event loop free.
        return await asyncio.to_thread(run_tool, name, arguments)
    if problem := problem_with(tool, arguments):
        return ToolResult(problem, is_error=True)
    # Looking up what would change can take a while, for example with a package manager.
    change = await asyncio.to_thread(call, tool.plan, **arguments)
    if isinstance(change, ToolResult):
        return change
    if approve is None:
        return ToolResult(NO_ONE_TO_ASK, is_error=True)
    if isinstance(change, Plan):
        return await plans.run(change, STEP_TOOLS, approve, report)
    change = await asyncio.to_thread(_with_undo, tool, change, arguments)
    result = await make_if_approved(change, record_change(name), approve, report)
    if result is None:
        return ToolResult(SAID_NO_TO_READING if change.only_reads else SAID_NO, is_error=True)
    return result
