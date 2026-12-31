"""Turns Wi-Fi on and connects again, through NetworkManager."""

import re
import time
from dataclasses import dataclass

from . import change_service, radio
from .base import ToolFailed, ToolInputError
from .fixing import OFFLINE_WARNING, Fix, need
from .runner import run_command

INTERFACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}")
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# How long the network may take to come back after its service was started again.
BACK_WITHIN = 30


@dataclass(frozen=True)
class Interface:
    name: str
    state: str
    # The saved connection that is in use, if any.
    uuid: str

    @property
    def connected(self) -> bool:
        return self.state.startswith("connected")


def _ask(*words: str) -> str:
    result = run_command(["nmcli", *words])
    if result.returncode != 0:
        raise ToolFailed(f"NetworkManager gives no answer. {result.note}")
    return result.stdout


def _interfaces() -> list[Interface]:
    found = []
    for line in _ask("-t", "-f", "DEVICE,TYPE,STATE,CON-UUID", "device", "status").splitlines():
        name, kind, state, uuid = (*line.split(":"), "", "", "")[:4]
        if kind in ("wifi", "ethernet") and INTERFACE.fullmatch(name):
            found.append(Interface(name, state, uuid if UUID.fullmatch(uuid) else ""))
    return found


def _wifi() -> tuple[str, str]:
    """The switch of the hardware and the one of NetworkManager: enabled, disabled or missing."""
    hardware, _, software = _ask("-t", "-f", "WIFI-HW,WIFI", "general").strip().partition(":")
    return hardware, software


def wifi_on(target: str) -> Fix:
    if target:
        raise ToolInputError("wifi_on takes no target")
    need("nmcli")
    lift = radio.unblock("wlan")
    hardware, software = _wifi()
    if hardware == "missing":
        raise ToolFailed(
            "Nothing was changed: NetworkManager sees no Wi-Fi hardware. Check network_status for "
            "a device without a driver."
        )
    if software == "enabled" and not lift:
        raise ToolFailed("Nothing was changed: Wi-Fi is already on.")

    def undo_now() -> str:
        off, was_on = "nmcli radio wifi off", software == "enabled"
        return radio.undo_words("wlan", off, was_on, bool(lift), _wifi()[1] == "enabled")

    def is_on() -> bool:
        return _wifi()[1] == "enabled" and not radio.blocked("wlan")

    def check() -> None:
        if not is_on():
            raise ToolFailed("Wi-Fi is still off.")

    return Fix(
        action="turn Wi-Fi on",
        commands=[*lift, ["nmcli", "radio", "wifi", "on"]],
        explanation="Switches the Wi-Fi radio on. It then connects to a network that is already "
        "known, if one is near.",
        expected="Wi-Fi is on",
        undo="run `nmcli radio wifi off`" + (" and `rfkill block wlan`" if lift else ""),
        check=check,
        undo_now=undo_now,
        unchecked="whether it has connected to a network",
        settle=2,
    )


def _choose(target: str) -> Interface:
    found = [one for one in _interfaces() if one.state not in ("unmanaged", "unavailable")]
    matches = [one for one in found if target in ("", one.name)]
    if len(matches) != 1:
        listed = ", ".join(f"{one.name} ({one.state})" for one in found)
        raise ToolInputError(
            f"target must be one of the interfaces that can connect: {listed or 'none can now'}"
        )
    return matches[0]


def _activation(name: str) -> str:
    """NetworkManager numbers every time that it connects an interface."""
    return _ask("-g", "GENERAL.CON-PATH", "device", "show", name).strip()


def reconnect(target: str) -> Fix:
    need("nmcli")
    chosen = _choose(target)
    before = _activation(chosen.name)
    if chosen.uuid:
        command = ["connection", "up", "uuid", chosen.uuid, "ifname", chosen.name]
    else:
        # Without a saved connection, nmcli would make up a new one.
        saved = _ask("-g", "CONNECTIONS.AVAILABLE-CONNECTIONS", "device", "show", chosen.name)
        if not saved.strip():
            raise ToolFailed(
                f"Nothing was changed: {chosen.name} has no saved connection that can be used "
                "now. The person has to choose a network in the desktop's network menu."
            )
        command = ["device", "connect", chosen.name]

    def state() -> Interface:
        for now in _interfaces():
            if now.name == chosen.name:
                return now
        raise ToolFailed(f"{chosen.name} is not there any more.")

    def check() -> None:
        if not state().connected:
            raise ToolFailed(f"{chosen.name} is not connected.")
        if _activation(chosen.name) in ("", before):
            raise ToolFailed(f"{chosen.name} is connected, but it did not connect again.")

    if chosen.connected:
        undo = "not needed, because the same connection is used and no settings change"
    else:
        undo = f"run `nmcli device disconnect {chosen.name}`"

    def undo_now() -> str:
        if state().connected is chosen.connected:
            return ""
        if chosen.connected:
            return f"run `nmcli {' '.join(command)}`, or choose the network in the network menu"
        return undo

    return Fix(
        action=f"connect {chosen.name} to the network again",
        commands=[["nmcli", "--wait", "45", *command]],
        explanation=f"Connects {chosen.name} again with a connection that is already saved. "
        f"{OFFLINE_WARNING}",
        expected=f"{chosen.name} has connected again",
        undo=undo,
        check=check,
        undo_now=undo_now,
        risk="medium",
        unchecked="whether websites can be reached",
        settle=2,
    )


def service() -> str:
    """The service that manages the network here.

    Several can be installed. Starting one that isn't in use could cut the connection, so the
    running one comes first, then one that failed, and only then one that was never started.
    """
    states = {}
    for unit in ("NetworkManager.service", "systemd-networkd.service"):
        state = change_service.state_of(unit)
        if state.get("LoadState") == "loaded":
            states[unit] = state["ActiveState"]
    for unit, active in states.items():
        if active not in ("inactive", "failed"):
            return unit
    for unit, active in states.items():
        if active == "failed":
            return unit
    if "NetworkManager.service" in states:
        return "NetworkManager.service"
    raise ToolFailed("Nothing was changed: no network service that Tuxly knows is in use here.")


def is_connected() -> bool | None:
    """Whether there is a network, or None if NetworkManager doesn't say."""
    try:
        state = _ask("-t", "-f", "STATE", "general").strip()
    except ToolFailed:
        return None
    # "connected (local only)" is also said when only a bridge for containers is left.
    return state in ("connected", "connected (site only)")


def connected_interfaces() -> set[str]:
    return {one.name for one in _interfaces() if one.connected}


def wait_until_back(before: set[str]) -> None:
    """Wait until there is a network, and the interfaces that were connected before are again."""
    missing = before
    for _ in range(BACK_WITHIN // 2):
        # The service may not answer yet.
        if is_connected():
            missing = before - connected_interfaces()
            if not missing:
                return
        time.sleep(2)
    names = f" Not connected: {', '.join(sorted(missing))}." if missing else ""
    raise ToolFailed(f"The network was not connected again within {BACK_WITHIN} seconds.{names}")
