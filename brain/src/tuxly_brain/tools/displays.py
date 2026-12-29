"""Monitors, and their recommended resolution.

A wrong setting can leave a black screen. So Tuxly only uses the mode that the monitor itself
recommends, and only on GNOME: with --persistent, GNOME asks the person whether to keep the change,
and goes back by itself after 20 seconds without an answer. KDE's kscreen-doctor has nothing like
that, so there Tuxly only points to the settings.
"""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .base import ToolFailed, ToolInputError
from .drivers import DISPLAY, pci_section
from .fixing import Fix, need, plain
from .runner import run_command, section

# The desktops that run GNOME Shell, which is the part that asks. Others, such as Budgie and GNOME
# Flashback, call themselves GNOME too. Without GNOME Shell, a change can be kept without a question.
GNOME_SHELL = {"GNOME", "GNOME-Classic", "ubuntu"}
CONNECTORS = Path("/sys/class/drm")
CONNECTOR = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,31}")
MODE = re.compile(r"\d{3,5}x\d{3,5}@\d{1,4}\.\d{1,3}(?:\+vrr)?")
# GNOME waits 20 seconds for an answer before it goes back.
SETTLE_SECONDS = 25
OWN_SETTINGS = (
    "Nothing was changed: Tuxly can only do this safely on GNOME, which goes back by itself if the "
    "screen stays black. The person can use the display settings of their desktop, which usually "
    "ask before keeping a change."
)


@dataclass
class Mode:
    name: str
    current: bool = False
    preferred: bool = False
    scales: list[str] = field(default_factory=list)
    preferred_scale: str = "1.0"


@dataclass
class Monitor:
    connector: str
    label: str
    modes: list[Mode] = field(default_factory=list)
    color_mode: str = "default"
    rgb_range: str = "auto"

    @property
    def current(self) -> Mode | None:
        return next((mode for mode in self.modes if mode.current), None)

    @property
    def preferred(self) -> Mode | None:
        return next((mode for mode in self.modes if mode.preferred), None)


@dataclass
class Area:
    """A part of the desktop: one monitor, or several that show the same."""

    x: int = 0
    y: int = 0
    scale: str = "1.0"
    transform: str = "normal"
    primary: bool = False
    connectors: list[str] = field(default_factory=list)


def read_state(text: str) -> tuple[list[Monitor], list[Area]]:
    """Read what `gdctl show --verbose` prints."""
    monitors: list[Monitor] = []
    areas: list[Area] = []
    part = ""
    for line in text.splitlines():
        words = line.lstrip(" │├└─")
        level = len(line) - len(words)
        if level == 0:
            part = words
        elif part == "Monitors:":
            _read_monitor(words, monitors)
        elif part == "Logical monitors:":
            _read_area(words, areas)
    known = {monitor.connector for monitor in monitors}
    used = [connector for area in areas for connector in area.connectors]
    if not monitors or not areas or not all(a.connectors for a in areas) or not known >= set(used):
        raise ToolFailed("GNOME's display settings can't be read.")
    return monitors, areas


def _read_monitor(words: str, monitors: list[Monitor]) -> None:
    if found := re.fullmatch(rf"Monitor ({CONNECTOR.pattern})(?: \((.*)\))?", words):
        monitors.append(Monitor(found[1], plain(found[2] or found[1])))
        return
    if not monitors:
        return
    monitor = monitors[-1]
    if MODE.fullmatch(words):
        monitor.modes.append(Mode(words))
        return
    name, _, value = (part.strip() for part in words.partition("⇒"))
    if name == "color-mode":
        monitor.color_mode = value
    elif name == "rgb-range":
        monitor.rgb_range = value
    elif monitor.modes:
        mode = monitor.modes[-1]
        if name == "is-current":
            mode.current = value == "yes"
        elif name == "is-preferred":
            mode.preferred = value == "yes"
        elif found := re.fullmatch(r"Supported scales: \[([\d., ]+)\]", words):
            mode.scales = found[1].split(", ")
        elif found := re.fullmatch(r"Preferred scale: ([\d.]+)", words):
            mode.preferred_scale = found[1]


def _read_area(words: str, areas: list[Area]) -> None:
    if words.startswith("Logical monitor #"):
        areas.append(Area())
        return
    if not areas:
        return
    area = areas[-1]
    if found := re.fullmatch(r"Position: \((-?\d+), (-?\d+)\)", words):
        area.x, area.y = int(found[1]), int(found[2])
    elif found := re.fullmatch(r"Scale: ([\d.]+)", words):
        area.scale = found[1]
    elif found := re.fullmatch(r"Transform: ([a-z0-9-]+)", words):
        area.transform = found[1]
    elif words.startswith("Primary: "):
        area.primary = words == "Primary: yes"
    elif found := re.fullmatch(rf"({CONNECTOR.pattern})(?: \(.*\))?", words):
        area.connectors.append(found[1])


def _state() -> tuple[list[Monitor], list[Area]]:
    result = run_command(["gdctl", "show", "--verbose"])
    if result.returncode != 0:
        raise ToolFailed(f"GNOME's display settings can't be read. {result.note}")
    return read_state(result.stdout)


def _on_gnome() -> bool:
    desktops = set(os.environ.get("XDG_CURRENT_DESKTOP", "").split(":"))
    return "GNOME" in desktops and desktops <= GNOME_SHELL


def _connected() -> str:
    """What the graphics drivers report. This works without a desktop."""
    lines = []
    for connector in sorted(CONNECTORS.glob("card*-*")):
        try:
            if (connector / "status").read_text().strip() != "connected":
                continue
            used = (connector / "enabled").read_text().strip() == "enabled"
            modes = (connector / "modes").read_text().split()
        except OSError:
            continue
        name = connector.name.partition("-")[2]
        best = f", offers {modes[0]}" if modes else ", offers NO resolution"
        lines.append(f"- {name}: {'in use' if used else 'NOT in use'}{best}")
    return "\n".join(lines) or "The kernel sees no connected monitor."


def status() -> list[str]:
    parts = [section("Connected monitors", _connected())]
    if _on_gnome():
        try:
            monitors, _ = _state()
            lines = [
                f"- {monitor.connector} ({monitor.label}): "
                f"{f'uses {monitor.current.name}' if monitor.current else 'is OFF'}, "
                f"recommends {monitor.preferred.name if monitor.preferred else 'nothing'}"
                for monitor in monitors
            ]
            parts.append(section("Display settings of GNOME", "\n".join(lines)))
        except ToolFailed as error:
            parts.append(section("Display settings of GNOME", "", str(error)))
    else:
        parts.append(section("Display settings", "Tuxly can only change them on GNOME."))
    parts.append(pci_section("Graphics hardware and drivers", DISPLAY))
    return parts


def _settings(monitors: list[Monitor], areas: list[Area], target: Monitor) -> list[str]:
    """All of the settings again, because gdctl turns off whatever isn't named."""
    by_name = {monitor.connector: monitor for monitor in monitors}
    areas = sorted(areas, key=lambda area: area.x)
    if target.current is None:
        areas = [*areas, Area(connectors=[target.connector])]
        areas[-1].y = areas[-2].y
        areas[-1].x = areas[-2].x + 1
        areas[-1].scale = target.preferred.preferred_scale
    # Side by side is given as such, because the width of a monitor changes with its resolution.
    in_a_row = len({area.y for area in areas}) == 1
    words = []
    for index, area in enumerate(areas):
        words.append("--logical-monitor")
        if area.primary:
            words.append("--primary")
        for connector in area.connectors:
            monitor = by_name[connector]
            mode = target.preferred if monitor is target else monitor.current
            if mode is None:
                raise ToolFailed("GNOME's display settings can't be read.")
            words += ["--monitor", connector, "--mode", mode.name]
            if monitor.color_mode != "default":
                words += ["--color-mode", monitor.color_mode]
            if monitor.rgb_range != "auto":
                words += ["--rgb-range", monitor.rgb_range]
            if monitor is target and area.scale not in mode.scales:
                area.scale = mode.preferred_scale
        words += ["--scale", area.scale, "--transform", area.transform]
        if not in_a_row:
            words += ["--x", str(area.x), "--y", str(area.y)]
        elif index:
            words += ["--right-of", areas[index - 1].connectors[0]]
    return words


def use_recommended(target: str) -> Fix:
    if not _on_gnome():
        raise ToolFailed(OWN_SETTINGS)
    need("gdctl")
    monitors, areas = _state()
    matches = [monitor for monitor in monitors if monitor.connector.casefold() == target.casefold()]
    if not matches:
        listed = ", ".join(f"{monitor.connector} ({monitor.label})" for monitor in monitors)
        raise ToolInputError(f"target must be one of these monitors: {listed}")
    monitor = matches[0]
    old, new = monitor.current, monitor.preferred
    if new is None:
        raise ToolFailed(f"Nothing was changed: {monitor.connector} recommends no resolution.")
    if old == new:
        raise ToolFailed(
            f"Nothing was changed: {monitor.connector} is on and already uses the resolution it "
            f"recommends, {new.name}."
        )
    if any(monitor.connector in area.connectors and len(area.connectors) > 1 for area in areas):
        raise ToolFailed(
            f"Nothing was changed: {monitor.connector} shows the same as another monitor, so both "
            "need the same resolution. The person can change that in the display settings."
        )
    settings = _settings(monitors, areas, monitor)
    # This only asks GNOME whether it would accept them.
    tried = run_command(["gdctl", "set", "--verify", *settings])
    if tried.returncode != 0:
        raise ToolFailed(
            f"Nothing was changed: GNOME doesn't accept this arrangement. {tried.note} The person "
            "can try it in the display settings."
        )
    undo = (
        f"choose {old.name.replace('@', ' at ')} Hz for {monitor.connector} in the display settings"
        if old
        else f"turn {monitor.connector} off in the display settings"
    )

    def is_used() -> bool:
        return any(
            now.connector == monitor.connector and now.current and now.current.name == new.name
            for now in _state()[0]
        )

    def check() -> None:
        if not is_used():
            raise ToolFailed(
                f"{monitor.connector} doesn't use {new.name}. GNOME goes back to the old settings "
                "if the person doesn't choose to keep the new ones in time."
            )

    return Fix(
        action=f"use the recommended resolution {new.name} on {monitor.connector}",
        commands=[["gdctl", "set", "--persistent", *settings]],
        explanation=f"{'Changes' if old else 'Turns on'} this monitor, with the resolution that it "
        "recommends itself. The screen can be black for a moment. GNOME then asks whether to keep "
        "the change. Without an answer it goes back by itself after 20 seconds, so just wait if "
        "you see nothing.",
        expected=f"{monitor.connector} uses {new.name}, and that was kept",
        undo=undo,
        check=check,
        undo_now=lambda: undo if is_used() else "",
        risk="medium",
        subject=f"Monitor: {monitor.connector} ({monitor.label}), now "
        f"{old.name if old else 'off'}, then {new.name}",
        settle=SETTLE_SECONDS,
    )
