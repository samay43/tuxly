"""Sound devices and services of the user, through PipeWire."""

import json
from dataclasses import dataclass
from typing import Any

from .base import ToolFailed, ToolInputError
from .fixing import Fix, need, plain
from .runner import run_command, section

KINDS = {"Audio/Sink": "output", "Audio/Source": "input"}
DEFAULTS = {"default.audio.sink": "output", "default.audio.source": "input"}
# PipeWire has three services, and older systems have PulseAudio instead.
PIPEWIRE = ("wireplumber.service", "pipewire.service", "pipewire-pulse.service")
PULSEAUDIO = "pulseaudio.service"
# Loud enough to notice, and not so loud that it hurts with headphones on.
AUDIBLE = "30%"


@dataclass(frozen=True)
class Device:
    """`name` stays the same after a restart. `number` doesn't, but wpctl needs it."""

    number: int
    name: str
    label: str
    kind: str
    is_default: bool
    muted: bool
    volume: int | None


def _value(entry: dict[str, Any]) -> Any:
    value = entry.get("value")
    return value.get("name") if isinstance(value, dict) else None


def devices() -> list[Device]:
    """What can play or record sound. pw-dump reports it as JSON, unlike wpctl."""
    result = run_command(["pw-dump"])
    if result.returncode != 0:
        raise ToolFailed(f"The sound server PipeWire gives no answer. {result.note}")
    try:
        objects = json.loads(result.stdout)
        defaults = {
            (DEFAULTS[entry["key"]], _value(entry))
            for item in objects
            for entry in item.get("metadata") or ()
            if entry.get("key") in DEFAULTS
        }
        return [
            _device(item, defaults)
            for item in objects
            if ((item.get("info") or {}).get("props") or {}).get("media.class") in KINDS
        ]
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ToolFailed("The answer of the sound server PipeWire can't be read.") from None


def _device(item: dict[str, Any], defaults: set[tuple[str, Any]]) -> Device:
    props = item["info"]["props"]
    # The first set has the volume. Others can follow with settings of the driver.
    levels = next(
        (p for p in item["info"].get("params", {}).get("Props", ()) if "channelVolumes" in p), {}
    )
    kind, name = KINDS[props["media.class"]], props["node.name"]
    volumes = levels.get("channelVolumes")
    return Device(
        number=int(item["id"]),
        name=name,
        label=plain(props.get("node.description") or name),
        kind=kind,
        is_default=(kind, name) in defaults,
        muted=bool(levels.get("mute")),
        # wpctl and the desktop show the cube root of what PipeWire stores.
        volume=round(max(volumes) ** (1 / 3) * 100) if volumes else None,
    )


def _shown(device: Device) -> str:
    states = [f"{device.volume}% volume" if device.volume is not None else "volume unknown"]
    if device.muted:
        states.insert(0, "MUTED")
    if device.is_default:
        states.insert(0, "in use")
    return f"- {device.kind}: {device.label} ({', '.join(states)}, number {device.number})"


def _services() -> dict[str, dict[str, str]]:
    """The state of each sound service that this computer has."""
    names = (*PIPEWIRE, PULSEAUDIO)
    columns = "Id,LoadState,ActiveState,InvocationID"
    result = run_command(
        ["systemctl", "--user", "--no-pager", "show", f"--property={columns}", *names]
    )
    states = [
        dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        for block in result.stdout.split("\n\n")
    ]
    if result.returncode != 0 or not all("Id" in state for state in states):
        raise ToolFailed(f"The sound services can't be checked. {result.note}".strip())
    return {state["Id"]: state for state in states if state.get("LoadState") == "loaded"}


def status() -> list[str]:
    try:
        found = devices()
        listed = "\n".join(map(_shown, found)) or "PipeWire has no sound output or input."
        parts = [section("Sound outputs and inputs", listed)]
    except ToolFailed as error:
        parts = [section("Sound outputs and inputs", "", str(error))]
    try:
        services = _services()
        listed = "\n".join(f"{name}: {state['ActiveState']}" for name, state in services.items())
        parts.append(section("Sound services of this user", listed or "None are installed."))
    except ToolFailed as error:
        parts.append(section("Sound services of this user", "", str(error)))
    return parts


def _find(target: str) -> Device:
    """The device that is meant. What is used later comes from the system, not from `target`."""
    found = devices()
    wanted = target.casefold()
    matches = [d for d in found if wanted in (d.label.casefold(), d.name.casefold(), str(d.number))]
    if len(matches) != 1:
        problem = "several devices match" if matches else "there is no such device"
        listed = "; ".join(f"{d.label} ({d.kind}, number {d.number})" for d in found)
        raise ToolInputError(f"{problem}. Use a name or number from this list: {listed or 'empty'}")
    return matches[0]


def _now(device: Device) -> Device:
    for now in devices():
        if (now.kind, now.name) == (device.kind, device.name):
            return now
    raise ToolFailed(f"{device.label} is not there any more.")


def set_default(target: str) -> Fix:
    if not target:
        raise ToolInputError("target must be the name of a sound output or input")
    need("wpctl")
    device = _find(target)
    if device.is_default:
        raise ToolFailed(f"Nothing was changed: {device.label} is already in use.")
    old = next((d for d in devices() if d.kind == device.kind and d.is_default), None)
    undo = (
        f'choose "{old.label}" as the sound {device.kind} in the settings'
        if old
        else f"choose another sound {device.kind} in the settings"
    )

    def check() -> None:
        if not _now(device).is_default:
            raise ToolFailed(f"{device.label} is not the {device.kind} in use.")

    return Fix(
        action=f'use "{device.label}" for sound {device.kind}',
        commands=[["wpctl", "set-default", str(device.number)]],
        explanation=f"Makes this device the one for sound {device.kind}, also after a restart.",
        expected=f"{device.label} is the sound {device.kind} in use",
        undo=undo,
        check=check,
        undo_now=lambda: undo if _now(device).is_default else "",
        subject=f"Device: {device.label}",
        unchecked="whether you can hear it" if device.kind == "output" else "whether it records",
        settle=1,
    )


def unmute(target: str) -> Fix:
    need("wpctl")
    if target:
        device = _find(target)
    else:
        device = next((d for d in devices() if d.kind == "output" and d.is_default), None)
        if device is None:
            raise ToolFailed("Nothing was changed: no sound output is in use.")
    commands, undo, does = [], [], []
    if device.muted:
        commands.append(["wpctl", "set-mute", str(device.number), "0"])
        undo.append("mute it again")
        does.append("Unmutes this device.")
    if device.volume == 0:
        commands.append(["wpctl", "set-volume", str(device.number), AUDIBLE])
        undo.append("set its volume to 0 again")
        does.append(f"Its volume is 0, so sets that to {AUDIBLE}.")
    if not commands:
        raise ToolFailed(
            f"Nothing was changed: {device.label} is not muted, and its volume is {device.volume}%."
        )

    def check() -> None:
        now = _now(device)
        if now.muted or now.volume == 0:
            raise ToolFailed(f"{device.label} is still muted, or its volume is 0.")

    def undo_now() -> str:
        now = _now(device)
        parts = ["mute it again"] if device.muted and not now.muted else []
        if device.volume == 0 and now.volume != 0:
            parts.append("set its volume to 0 again")
        return f"{' and '.join(parts)} in the sound settings" if parts else ""

    return Fix(
        action=f'unmute "{device.label}"',
        commands=commands,
        explanation=" ".join(does),
        expected=f"{device.label} is not muted, and its volume is not 0",
        undo=f"{' and '.join(undo)} in the sound settings",
        check=check,
        undo_now=undo_now,
        subject=f"Device: {device.label}",
        unchecked="whether you can hear it" if device.kind == "output" else "whether it records",
        settle=1,
    )


def restart(target: str) -> Fix:
    if target:
        raise ToolInputError("restart_sound takes no target")
    before = _services()
    # Without pipewire-pulse, PipeWire is only there for video, and PulseAudio has the sound.
    names = [name for name in PIPEWIRE if name in before]
    if PIPEWIRE[-1] not in before:
        names = [PULSEAUDIO] if PULSEAUDIO in before else []
    if not names:
        raise ToolFailed("Nothing was changed: there is no sound service that Tuxly knows.")

    def check() -> None:
        now = _services()
        for name in names:
            state = now.get(name, {})
            if state.get("ActiveState") != "active":
                raise ToolFailed(f"{name} is not running.")
            if state.get("InvocationID") in ("", None, before[name].get("InvocationID")):
                raise ToolFailed(f"{name} is running, but it was not restarted.")

    return Fix(
        action="restart the sound services",
        commands=[["systemctl", "--user", "restart", *names]],
        explanation="Stops the sound of all programs for a moment and starts it again. Calls and "
        "recordings are interrupted, and some programs have to be opened again.",
        expected="the sound services were started again and are running",
        undo="not needed, because a restart changes no settings",
        check=check,
        undo_now=lambda: "",
        unchecked="whether you can hear something",
        settle=2,
    )
