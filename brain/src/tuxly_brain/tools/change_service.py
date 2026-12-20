"""Starts, stops, restarts, enables or disables a system service, after approval."""

import re
from typing import Any

from .base import Change, ChangeTool, ToolInputError, ToolRefused
from .root_helper import ask_helper

# The helper checks all of this again by itself, because it can't trust what it is sent.
SERVICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,127}")
ENDING = re.compile(r"\.(service|socket|timer)$")
# Other kinds of units. Starting poweroff.target, for example, would turn the computer off.
OTHER_ENDING = re.compile(r"\.(target|mount|automount|swap|path|slice|scope|device|snapshot)$")
MAX_REASON = 200

OPERATIONS = {
    "start": ("Starts {0} now. It does not change what happens at the next startup.", "low"),
    "restart": ("Stops {0} and starts it again. It is unavailable for a moment.", "low"),
    "stop": ("Stops {0} now. Whatever needs it stops working until it is started.", "medium"),
    "enable": ("Makes {0} start by itself from the next startup. Does not start it now.", "medium"),
    "disable": ("Stops {0} from starting by itself. Does not stop it now.", "medium"),
}
WARNINGS = {
    r"(gdm|gdm3|sddm|lightdm|plasmalogin|display-manager)": (
        "This is the login screen: your session can end and unsaved work can be lost."
    ),
    r"(dbus|dbus-broker|systemd-.*|polkit|user@.*)": (
        "The system depends on this service, and may need a restart if it goes wrong."
    ),
    r"(NetworkManager|wpa_supplicant|iwd|firewalld|ufw|nftables)": (
        "This can cut off your network connection or change its protection."
    ),
    r"(sshd?)": "This can cut off remote access to this computer.",
}


def _reason(value: Any) -> str:
    if not isinstance(value, str) or len(value) > MAX_REASON or not value.isprintable():
        raise ToolInputError(f"reason must be one line of at most {MAX_REASON} characters")
    return value.strip()


def change_service(operation: str, service: str, reason: str) -> Change:
    if not isinstance(operation, str) or operation not in OPERATIONS:
        raise ToolInputError(f"operation must be one of: {', '.join(OPERATIONS)}")
    if not isinstance(service, str) or not SERVICE.fullmatch(service):
        raise ToolInputError("service must be a plain service name, such as bluetooth")
    if OTHER_ENDING.search(service):
        raise ToolRefused("only services, sockets and timers can be changed.")
    unit = service if ENDING.search(service) else f"{service}.service"
    explanation, risk = OPERATIONS[operation]
    explanation = explanation.format(unit)
    for pattern, warning in WARNINGS.items():
        if re.fullmatch(pattern, ENDING.sub("", unit)):
            explanation, risk = f"{explanation} {warning}", "high"
    return Change(
        command=f"systemctl {operation} {unit}",
        explanation=explanation,
        risk=risk,
        needs_root=True,
        make=lambda: (
            ask_helper("change_service", operation=operation, service=unit)
            or f"Done: systemctl {operation} {unit}"
        ),
        reason=_reason(reason),
    )


TOOL = ChangeTool(
    name="change_service",
    description=(
        "Start, stop, restart, enable or disable one system service. The person sees the exact "
        "command, what it does and its risk, and it runs only if they say yes. The system may "
        "then ask for their password. Check with other tools first that this is the right fix, "
        "and check again afterwards that it worked."
    ),
    progress="preparing a change to a service",
    input_schema={
        "type": "object",
        "properties": {
            "operation": {"type": "string", "enum": list(OPERATIONS)},
            "service": {"type": "string", "description": "For example bluetooth."},
            "reason": {
                "type": "string",
                "description": "Why this should help, in one plain sentence for the person.",
                "maxLength": MAX_REASON,
            },
        },
        "required": ["operation", "service", "reason"],
        "additionalProperties": False,
    },
    plan=change_service,
)
