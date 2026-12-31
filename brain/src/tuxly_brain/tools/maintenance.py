"""Updates and cleanup as two tools: one that only looks, and one that changes something.

Two instead of ten, because every description takes room from the small offline model.
"""

from collections.abc import Callable
from typing import Any, NamedTuple

from .base import Change, ChangeTool, Effect, Label, Tool, ToolInputError
from .changing import REASON, check_reason
from .cleanup import (
    cache_cleaned,
    clean_package_cache,
    kernels_removed,
    list_cleanup,
    logs_shrunk,
    remove_old_kernels,
    remove_runtimes,
    runtimes_removed,
    shrink_logs,
)
from .trash import emptied, empty_trash
from .updates import (
    flatpaks_updated,
    list_updates,
    refresh_updates,
    refreshed,
    system_updated,
    update_flatpaks,
    update_system,
)


class Action(NamedTuple):
    plan: Callable[[str], Change]
    effect: Callable[[], Effect]
    checking: str
    done: str


ACTIONS = {
    "refresh_updates": Action(
        refresh_updates, refreshed, "the lists of packages", "downloaded the lists of packages"
    ),
    "update_system": Action(
        update_system, system_updated, "the updates of the system", "updated the system"
    ),
    "update_flatpaks": Action(
        update_flatpaks, flatpaks_updated, "the updates of Flatpaks", "updated the Flatpaks"
    ),
    "package_cache": Action(
        clean_package_cache, cache_cleaned, "the package cache", "emptied the package cache"
    ),
    "old_kernels": Action(
        remove_old_kernels, kernels_removed, "which kernels are old", "removed old kernels"
    ),
    "system_logs": Action(
        shrink_logs, logs_shrunk, "the old system logs", "deleted old system logs"
    ),
    "trash": Action(empty_trash, emptied, "the trash", "emptied the trash"),
    "flatpak_runtimes": Action(
        remove_runtimes, runtimes_removed, "unused runtimes", "removed unused Flatpak runtimes"
    ),
}
AREAS = {"updates": list_updates, "cleanup": list_cleanup}


def maintenance_check(area: str) -> str:
    if not isinstance(area, str) or area not in AREAS:
        raise ToolInputError(f"area must be one of: {', '.join(AREAS)}")
    return AREAS[area]()


def _action(name: str) -> Action:
    if isinstance(name, str) and name in AREAS:
        raise ToolInputError(
            f"{name} is an area of maintenance_check. action must be one of: {', '.join(ACTIONS)}"
        )
    if not isinstance(name, str) or name not in ACTIONS:
        raise ToolInputError(f"action must be one of: {', '.join(ACTIONS)}")
    return ACTIONS[name]


def maintenance(action: str, reason: str) -> Change:
    chosen = _action(action)
    return chosen.plan(check_reason(reason))


def _detail(arguments: dict[str, Any]) -> Label | None:
    chosen = ACTIONS.get(str(arguments.get("action")))
    return Label(f"checking {chosen.checking}", chosen.done) if chosen else None


CHECK = Tool(
    name="maintenance_check",
    description=(
        "List available updates and whether a restart is needed, or measure what could be cleaned "
        "up to free space. Changes nothing."
    ),
    progress="checking updates or space to free",
    finished="checked updates or space to free",
    input_schema={
        "type": "object",
        "properties": {"area": {"type": "string", "enum": list(AREAS)}},
        "required": ["area"],
        "additionalProperties": False,
    },
    func=maintenance_check,
)
TOOL = ChangeTool(
    name="maintenance",
    description=(
        "Install all updates, or free space, with one of the actions. The person sees everything "
        "that would be installed or removed, and it happens only if they say yes. Use trash only "
        "if they asked to empty it, because that can't be undone."
    ),
    progress="checking a maintenance action",
    finished="finished a maintenance action",
    detail=_detail,
    input_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "reason": REASON,
        },
        "required": ["action", "reason"],
        "additionalProperties": False,
    },
    plan=maintenance,
    effect=lambda action: _action(action).effect(),
)
