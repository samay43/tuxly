"""Fixes for network, sound, displays and Bluetooth, after approval.

The model only chooses one of these fixes and names a device. Every command is written here, and
the names in it come from what the system reports at that moment.
"""

from collections.abc import Callable
from dataclasses import replace

from . import bluetooth, change_service, displays, network_fixes, sound
from .base import Change, ChangeTool, Effect, NothingDone, ToolFailed, ToolInputError
from .changing import REASON
from .fixing import Fix, as_change, as_effect, confirm

MAX_TARGET = 250

FIXES: dict[str, Callable[[str], Fix]] = {
    "wifi_on": network_fixes.wifi_on,
    "reconnect": network_fixes.reconnect,
    "restart_sound": sound.restart,
    "sound_device": sound.set_default,
    "unmute": sound.unmute,
    "bluetooth_on": bluetooth.turn_on,
    "bluetooth_connect": bluetooth.connect,
    "display_mode": displays.use_recommended,
}
# These need root, so they go the same way as every other change to a service.
SERVICES: dict[str, Callable[[], str]] = {
    "restart_network": network_fixes.service,
    "restart_bluetooth": lambda: "bluetooth.service",
}
ACTIONS = (*FIXES, *SERVICES)


def _check(action: str, target: str) -> None:
    if not isinstance(action, str) or action not in ACTIONS:
        raise ToolInputError(f"action must be one of: {', '.join(ACTIONS)}")
    if not isinstance(target, str) or len(target) > MAX_TARGET:
        raise ToolInputError(f"target must be a name of at most {MAX_TARGET} characters")
    if target and action in SERVICES:
        raise ToolInputError(f"{action} takes no target")


def _restarted(action: str, unit: str) -> Effect:
    effect = change_service.effect_of("restart", unit)
    if effect.problem:
        raise ToolFailed(effect.problem)
    if action != "restart_network" or not network_fixes.is_connected():
        return effect

    before = network_fixes.connected_interfaces()

    def check(result: str) -> None:
        effect.check(result)
        network_fixes.wait_until_back(before)

    return replace(
        effect, check=check, expected=f"{effect.expected}, and the network is connected again"
    )


def _restart(action: str, reason: str) -> Change:
    unit = SERVICES[action]()
    change = change_service.change_service("restart", unit, reason)
    # Stops here already if there is no such service.
    _restarted(action, unit)

    def make() -> str:
        if SERVICES[action]() != unit:
            raise NothingDone("Nothing was changed: another service is in use now.")
        effect = _restarted(action, unit)
        return confirm(effect, change.make())

    return replace(change, make=make)


def fix_hardware(action: str, reason: str, target: str = "") -> Change:
    _check(action, target)
    if action in SERVICES:
        return _restart(action, reason)
    return as_change(lambda: FIXES[action](target), reason)


def _effect(action: str, target: str = "") -> Effect:
    _check(action, target)
    if action in SERVICES:
        return _restarted(action, SERVICES[action]())
    return as_effect(FIXES[action](target))


TOOL = ChangeTool(
    name="fix_hardware",
    description=(
        "Fix network, sound, displays or Bluetooth. target is the device, as hardware_status or "
        "network_status names it. display_mode uses the monitor's recommended resolution."
    ),
    progress="preparing a hardware fix",
    finished="fixed hardware",
    input_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "target": {"type": "string"},
            "reason": REASON,
        },
        "required": ["action", "reason"],
        "additionalProperties": False,
    },
    plan=fix_hardware,
    effect=_effect,
)
