"""Starts, stops, restarts, enables or disables a system service, after approval."""

import re
import time

from .base import Change, ChangeTool, Effect, ToolFailed, ToolInputError, ToolRefused
from .changing import REASON, check_reason
from .root_helper import ask_helper
from .runner import run_command

# The helper checks all of this again by itself, because it can't trust what it is sent.
SERVICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,127}")
ENDING = re.compile(r"\.(service|socket|timer)$")
# Other kinds of units. Starting poweroff.target, for example, would turn the computer off.
OTHER_ENDING = re.compile(r"\.(target|mount|automount|swap|path|slice|scope|device|snapshot)$")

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
    r"(NetworkManager|systemd-networkd|wpa_supplicant|iwd|firewalld|ufw|nftables)": (
        "This can cut off your network connection or change its protection. If you use this "
        "computer from another one, such as over SSH, your session can end, and someone may have "
        "to be at this computer to fix it."
    ),
    r"(sshd?)": "This can cut off remote access to this computer.",
}

BLUETOOTH = (
    "Connected Bluetooth devices are interrupted, also a keyboard or mouse, and may not come back "
    "by themselves."
)


def _unit(operation: str, service: str) -> str:
    if not isinstance(operation, str) or operation not in OPERATIONS:
        raise ToolInputError(f"operation must be one of: {', '.join(OPERATIONS)}")
    if not isinstance(service, str) or not SERVICE.fullmatch(service):
        raise ToolInputError("service must be a plain service name, such as bluetooth")
    if OTHER_ENDING.search(service):
        raise ToolRefused("only services, sockets and timers can be changed.")
    return service if ENDING.search(service) else f"{service}.service"


def change_service(operation: str, service: str, reason: str) -> Change:
    unit = _unit(operation, service)
    explanation, risk = OPERATIONS[operation]
    explanation = explanation.format(unit)
    for pattern, warning in WARNINGS.items():
        if re.fullmatch(pattern, ENDING.sub("", unit)):
            explanation, risk = f"{explanation} {warning}", "high"
    if unit == "bluetooth.service" and operation in ("restart", "stop"):
        explanation, risk = f"{explanation} {BLUETOOTH}", "medium"
    return Change(
        command=f"systemctl {operation} {unit}",
        explanation=explanation,
        risk=risk,
        needs_root=True,
        make=lambda: (
            ask_helper("change_service", operation=operation, service=unit).message
            or f"Done: systemctl {operation} {unit}"
        ),
        reason=check_reason(reason),
    )


PROPERTIES = "LoadState,ActiveState,UnitFileState,Type,Result,InvocationID"
# A service that crashes at once still counts as started for a moment.
SETTLE_SECONDS = 2


def state_of(unit: str) -> dict[str, str]:
    result = run_command(["systemctl", "--no-pager", "show", f"--property={PROPERTIES}", unit])
    state = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if result.returncode != 0 or "ActiveState" not in state:
        raise ToolFailed(f"The state of {unit} can't be read. {result.note}".strip())
    return state


def _runs(state: dict[str, str]) -> bool:
    return state["ActiveState"] in ("active", "reloading")


def _is_enabled(state: dict[str, str]) -> bool:
    return state.get("UnitFileState", "").startswith("enabled")


def effect_of(operation: str, service: str) -> Effect:
    unit = _unit(operation, service)
    before = state_of(unit)
    if before.get("LoadState") == "masked" and operation in ("start", "restart", "enable"):
        raise ToolRefused(f"{unit} is masked, which means that it was blocked on purpose.")
    problem = ""
    if before.get("LoadState") == "not-found":
        problem = f"There is no {unit} on this computer."
    # These do one job and end, so not running any more is normal, and stopping undoes nothing.
    one_job = before.get("Type") == "oneshot" and operation in ("start", "restart")

    def ran_again(state: dict[str, str]) -> bool:
        """systemd gives each run its own ID. It is empty if systemd remembers no run."""
        return state.get("InvocationID", "") not in ("", before.get("InvocationID"))

    def check(result: str) -> None:
        if operation in ("start", "restart", "stop"):
            time.sleep(SETTLE_SECONDS)
        state = state_of(unit)
        if operation in ("start", "restart"):
            ended_well = (
                state.get("Type") == "oneshot"
                and state["ActiveState"] == "inactive"
                and state.get("Result") == "success"
            )
            worked = _runs(state) or ended_well
            if ended_well and not ran_again(state):
                raise ToolFailed(
                    f"Tuxly can't confirm that {unit} ran. It shows no error, but no new run."
                )
            if operation == "restart" and _runs(before) and _runs(state) and not ran_again(state):
                raise ToolFailed(f"{unit} is running, but it was not restarted.")
        elif operation == "stop":
            worked = state["ActiveState"] in ("inactive", "failed")
        else:
            worked = _is_enabled(state) is (operation == "enable")
        if not worked:
            now = f"{state['ActiveState']}, {state.get('UnitFileState') or 'no startup setting'}"
            raise ToolFailed(f"{unit} is not as expected. It is now: {now}.")

    def undo_now(old_version: str | None) -> str:
        state = state_of(unit)
        if one_job:
            return undo if ran_again(state) else ""
        words = []
        if _runs(state) is not _runs(before):
            words.append("start" if _runs(before) else "stop")
        if _is_enabled(state) is not _is_enabled(before):
            words.append("enable" if _is_enabled(before) else "disable")
        commands = " and ".join(f"`sudo systemctl {word} {unit}`" for word in words)
        return f"run {commands}" if commands else ""

    opposite = {"start": "stop", "stop": "start", "enable": "disable", "disable": "enable"}
    same_already = (
        _runs(before) is (operation == "start")
        if operation in ("start", "stop")
        else _is_enabled(before) is (operation == "enable")
    )
    if one_job:
        undo = f"not possible by stopping it, because {unit} does one job and ends"
    elif operation == "restart":
        undo = "not needed, because a restart changes no settings"
    elif same_already:
        undo = "not needed, because it is like that already"
    else:
        undo = f"run `sudo systemctl {opposite[operation]} {unit}`"
    return Effect(
        action=f"{operation} {unit}",
        expected={
            "start": f"{unit} is running, or has done its one job without an error",
            "restart": f"{unit} was started again, and is running or has done its one job",
            "stop": f"{unit} is not running",
            "enable": f"{unit} is set to start by itself",
            "disable": f"{unit} is not set to start by itself",
        }[operation],
        undo=undo,
        check=check,
        undo_now=undo_now,
        problem=problem,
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
    finished="changed a service",
    input_schema={
        "type": "object",
        "properties": {
            "operation": {"type": "string", "enum": list(OPERATIONS)},
            "service": {"type": "string", "description": "For example bluetooth."},
            "reason": REASON,
        },
        "required": ["operation", "service", "reason"],
        "additionalProperties": False,
    },
    plan=change_service,
    effect=effect_of,
)
