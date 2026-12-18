"""Warnings and errors from the system journal."""

import re

from .base import Tool, ToolInputError
from .runner import run_command, section

DEFAULT_LINES = 50
MAX_LINES = 200

# Starting with a letter or digit means a name can never be read as an option, and leaving out
# * ? [ ] means it can never match more than one service.
SERVICE_PATTERN = r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,127}"


def recent_logs(lines: int = DEFAULT_LINES, service: str | None = None) -> str:
    # bool is a subclass of int, so it needs its own check.
    if isinstance(lines, bool) or not isinstance(lines, int) or not 1 <= lines <= MAX_LINES:
        raise ToolInputError(f"lines must be a whole number from 1 to {MAX_LINES}")
    if service is not None and (
        not isinstance(service, str) or not re.fullmatch(SERVICE_PATTERN, service)
    ):
        raise ToolInputError(
            "service must be a plain service name, such as NetworkManager or ssh.service"
        )

    argv = ["journalctl", "-b", "-p", "warning", "--no-pager", "-o", "short-iso", "-n", str(lines)]
    title = "Warnings and errors since boot"
    if service is not None:
        argv.append(f"--unit={service}")
        title += f" from {service}"

    result = run_command(argv)
    return section(title, result.stdout, result.note, keep_end=True)


TOOL = Tool(
    name="recent_logs",
    description=(
        "Show the most recent warnings and errors from the system log since the last boot, "
        "oldest first. Optionally limit them to one service. Many logged warnings are harmless. "
        "Without membership of a group such as wheel or adm, only the user's own messages are "
        "visible, and a note says so. Service names can differ: for example the SSH server is "
        "sshd on Fedora and ssh on Ubuntu and Debian."
    ),
    progress="reading recent logs",
    input_schema={
        "type": "object",
        "properties": {
            "lines": {
                "type": "integer",
                "description": "How many log lines to return.",
                "minimum": 1,
                "maximum": MAX_LINES,
                "default": DEFAULT_LINES,
            },
            "service": {
                "type": "string",
                "description": "Only show messages from this service, e.g. NetworkManager.",
                "pattern": f"^{SERVICE_PATTERN}$",
            },
        },
        "additionalProperties": False,
    },
    func=recent_logs,
)
