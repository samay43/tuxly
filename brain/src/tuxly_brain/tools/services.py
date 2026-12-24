"""Failed and running system services."""

from .base import Tool, ToolInputError
from .runner import run_command, section


def _units(state: str) -> str:
    result = run_command(
        [
            "systemctl",
            "list-units",
            "--type=service",
            f"--state={state}",
            "--no-pager",
            "--plain",
            "--without-legend",
        ]
    )
    body = result.stdout
    if not body and not result.note:
        body = f"No {state} services."
    return section(f"{state.capitalize()} services", body, result.note)


def services(include_running: bool = False) -> str:
    if not isinstance(include_running, bool):
        raise ToolInputError("include_running must be true or false")
    report = _units("failed")
    if include_running:
        report += "\n\n" + _units("running")
    return report


TOOL = Tool(
    name="services",
    description=(
        "List system services that have failed, and optionally those that are running. "
        "Covers system services only, not the user's own session services."
    ),
    progress="checking services",
    finished="checked services",
    input_schema={
        "type": "object",
        "properties": {
            "include_running": {
                "type": "boolean",
                "description": "Also list running services.",
                "default": False,
            }
        },
        "additionalProperties": False,
    },
    func=services,
)
