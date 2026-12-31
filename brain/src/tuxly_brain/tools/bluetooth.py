"""The Bluetooth adapter and the devices that are paired with it, through BlueZ."""

import re
from dataclasses import dataclass

from . import radio
from .base import ToolFailed, ToolInputError
from .fixing import Fix, need, plain
from .runner import command_section, run_command, section

# bluetoothctl waits forever if the Bluetooth service isn't running.
ANSWER_TIMEOUT = 5
DEVICE = re.compile(r"^Device ((?:[0-9A-F]{2}:){5}[0-9A-F]{2}) (.*)$", re.M)
NO_ANSWER = "The Bluetooth service gives no answer. Restarting it with restart_bluetooth may help."


@dataclass(frozen=True)
class Device:
    address: str
    name: str


def _ask(*words: str) -> str:
    result = run_command(["bluetoothctl", *words], ANSWER_TIMEOUT)
    if result.returncode is None and "not installed" not in result.note:
        raise ToolFailed(NO_ANSWER)
    if result.returncode != 0:
        raise ToolFailed(f"Bluetooth can't be checked. {result.stdout} {result.note}".strip())
    return result.stdout


def is_on() -> bool:
    state = re.search(r"^\s*Powered: (yes|no)$", _ask("show"), re.M)
    if state is None:
        raise ToolFailed(
            "No Bluetooth adapter was found. Check hardware_status with the area drivers."
        )
    return state[1] == "yes"


def paired() -> list[Device]:
    return [
        Device(found[1], plain(found[2])) for found in DEVICE.finditer(_ask("devices", "Paired"))
    ]


def _is_connected(device: Device) -> bool:
    return re.search(r"^\s*Connected: yes$", _ask("info", device.address), re.M) is not None


def status() -> list[str]:
    parts = [
        command_section(
            "Bluetooth service",
            [
                "systemctl",
                "--no-pager",
                "show",
                "--property=LoadState,ActiveState,UnitFileState",
                "bluetooth.service",
            ],
        )
    ]
    how = {"hard": "Blocked by a switch, key or firmware setting.", "soft": "Blocked by software."}
    try:
        state = "Switched on." if is_on() else "Switched off."
        parts.append(
            section("Adapter", f"{state} {how.get(radio.blocked('bluetooth'), '')}".strip())
        )
        listed = [
            f"- {device.name} ({device.address}): "
            f"{'connected' if _is_connected(device) else 'not connected'}"
            for device in paired()
        ]
        parts.append(section("Paired devices", "\n".join(listed) or "None."))
    except ToolFailed as error:
        parts.append(section("Adapter", how.get(radio.blocked("bluetooth"), ""), str(error)))
    return parts


def turn_on(target: str) -> Fix:
    if target:
        raise ToolInputError("bluetooth_on takes no target")
    need("bluetoothctl")
    lift = radio.unblock("bluetooth")
    was_on = is_on()
    if was_on and not lift:
        raise ToolFailed("Nothing was changed: Bluetooth is already on.")

    def undo_now() -> str:
        off = "bluetoothctl power off"
        return radio.undo_words("bluetooth", off, was_on, bool(lift), is_on())

    def check() -> None:
        if not is_on():
            raise ToolFailed("Bluetooth is still off.")

    return Fix(
        action="turn Bluetooth on",
        # The adapter can need a moment after a block is lifted, so it is asked with a time limit.
        commands=[*lift, ["bluetoothctl", "--timeout", "10", "power", "on"]],
        explanation="Switches the Bluetooth adapter on. Paired devices may connect by themselves.",
        expected="Bluetooth is on",
        undo="run `bluetoothctl power off`" + (" and `rfkill block bluetooth`" if lift else ""),
        check=check,
        undo_now=undo_now,
        settle=2,
    )


def connect(target: str) -> Fix:
    need("bluetoothctl")
    if not is_on():
        raise ToolFailed("Nothing was changed: Bluetooth is off. Use bluetooth_on first.")
    known = paired()
    wanted = target.casefold()
    matches = [d for d in known if wanted in (d.name.casefold(), d.address.casefold())]
    if len(matches) != 1:
        problem = "several devices match" if matches else "there is no such paired device"
        listed = "; ".join(f"{d.name} ({d.address})" for d in known)
        raise ToolInputError(
            f"{problem}. Use a name or address from this list: {listed or 'empty'}. "
            "New devices are paired in the desktop's Bluetooth settings"
        )
    device = matches[0]
    if _is_connected(device):
        raise ToolFailed(f"Nothing was changed: {device.name} is already connected.")
    undo = f"run `bluetoothctl disconnect {device.address}`"

    def check() -> None:
        if not _is_connected(device):
            raise ToolFailed(f"{device.name} is not connected. It may be off or too far away.")

    return Fix(
        action=f'connect "{device.name}" ({device.address}) over Bluetooth',
        commands=[["bluetoothctl", "--timeout", "30", "connect", device.address]],
        explanation="Connects this paired device. It has to be switched on and near. If it plays "
        "or records sound, the sound can move to it.",
        expected=f"{device.name} is connected",
        undo=undo,
        check=check,
        undo_now=lambda: undo if _is_connected(device) else "",
        subject=f"Device, by its own name: {device.name} ({device.address})",
        settle=2,
    )
