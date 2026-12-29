"""The fixes for hardware. A container has none, so this makes up what is possible.

- The words of every command are looked up in the help, like in test_changes.py.
- A sound server and a desktop without a screen are started for one test each. They belong to that
  test and end with it, so the fixes can really be made there.
"""

import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_changes import _unknown_words

from tuxly_brain.tools import TOOLS, ToolFailed, displays, drivers, fix_hardware, sound
from tuxly_brain.tools.runner import run_command

# The ordinary tests check that Tuxly makes exactly these commands.
sys.path.append(str(Path(__file__).parent.parent / "tests"))
from fake_hardware import FIXES, HEADPHONES, UUID  # noqa: E402

COMMANDS = [
    *(command for _, commands in FIXES.values() for command in commands if "helper" not in command),
    "rfkill unblock wlan",
    "rfkill unblock bluetooth",
    "wpctl set-volume 52 30%",
    "nmcli --wait 45 device connect wlan0",
    "gdctl set --verify --logical-monitor --monitor eDP-1 --mode 1920x1080@60.002 --color-mode "
    "bt2100 --rgb-range full --scale 1.0 --transform normal --x 0 --y 0 --right-of eDP-1",
]
# Names and numbers that are given to these commands. Every other word is looked up.
GIVEN = {UUID, HEADPHONES, "wlan0", "eDP-1", "1920x1080@60.002", "1.0", "0", "10", "30", "30%"}
GIVEN |= {"45", "50", "51", "52"}


def test_the_words_of_every_fix_are_known(recorder):
    assert FIXES.keys() == set(fix_hardware.ACTIONS)
    for command in COMMANDS:
        unknown = [word for word in _unknown_words(shlex.split(command)) if word not in GIVEN]
        unknown = [word for word in unknown if not re.fullmatch(r"\S+\.service", word)]
        assert unknown == [], command


def test_the_firmware_packages_exist(recorder, distribution):
    if distribution == "ubuntu":
        assert "Candidate: 2" in run_command(["apt-cache", "policy", "linux-firmware"]).stdout
        return
    names = {name for entry in drivers.FIRMWARE for name in entry[1].split()}
    names.add("kernel-modules-extra")
    found = run_command(["dnf", "repoquery", "--qf", "%{name}\\n", *sorted(names)], 120).stdout
    assert set(found.split()) == names


@pytest.fixture
def session(tmp_path, monkeypatch):
    """A place for programs of a desktop, with a message bus of their own."""
    folder = tmp_path / "run"
    folder.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(folder))
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={folder}/bus")
    started = []

    def start(*argv: str) -> Path:
        log = tmp_path / f"{argv[0]}.log"
        with log.open("w") as file:
            process = subprocess.Popen(argv, stdout=file, stderr=file, env=dict(os.environ))
        started.append(process)
        return log

    start("dbus-daemon", "--session", "--nofork", f"--address=unix:path={folder}/bus")
    _wait_for(lambda: (folder / "bus").exists())
    yield start
    for process in reversed(started):
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _wait_for(condition, log: Path | None = None) -> None:
    for _ in range(100):
        try:
            if condition():
                return
        except ToolFailed:
            pass
        time.sleep(0.2)
    pytest.fail(log.read_text()[-3000:] if log else "It did not start.")


def _fix(**arguments) -> str:
    return TOOLS["fix_hardware"].plan(**arguments, reason="A test.").make()


def test_sound_is_fixed_for_real(session):
    session("pipewire")
    log = session("wireplumber")
    for name in ("one", "two"):
        properties = (
            f'{{ factory.name=support.null-audio-sink node.name={name} node.description="Sink '
            f'{name}" media.class=Audio/Sink object.linger=true audio.position=[FL FR] }}'
        )
        create = ["pw-cli", "create-node", "adapter", properties]
        _wait_for(lambda create=create: run_command(create).returncode == 0, log)

    def outputs() -> dict[str, sound.Device]:
        return {device.label: device for device in sound.devices() if device.kind == "output"}

    _wait_for(lambda: {"Sink one", "Sink two"} <= outputs().keys(), log)
    _wait_for(lambda: any(device.is_default for device in outputs().values()), log)
    other = next(label for label, device in outputs().items() if not device.is_default)
    assert "Done and checked" in _fix(action="sound_device", target=other)
    assert outputs()[other].is_default

    with pytest.raises(ToolFailed, match="is not muted"):
        _fix(action="unmute")
    number = str(outputs()[other].number)
    assert run_command(["wpctl", "set-mute", number, "1"]).returncode == 0
    assert run_command(["wpctl", "set-volume", number, "0"]).returncode == 0
    _wait_for(lambda: outputs()[other].muted and outputs()[other].volume == 0)
    assert "Done and checked" in _fix(action="unmute")
    assert not outputs()[other].muted and outputs()[other].volume == 30


def test_a_monitor_is_turned_on_for_real(session, monkeypatch):
    """Mutter is the part of GNOME that manages the displays.

    GNOME Shell is the part that asks whether to keep a change. It isn't here, and Mutter alone
    keeps every change. So this can't show that GNOME goes back without an answer.
    """
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    monkeypatch.setenv("GSETTINGS_BACKEND", "memory")
    monitors = ("--virtual-monitor", "1920x1080", "--virtual-monitor", "1280x720")
    log = session("mutter", "--headless", "--no-x11", *monitors)
    _wait_for(lambda: len(displays._state()[0]) == 2, log)
    text = run_command(["gdctl", "show", "--verbose"]).stdout
    first, second = displays._state()[0]
    assert first.current and first.current == first.preferred, text
    only = ["gdctl", "set", "--logical-monitor", "--primary", "--monitor", first.connector]
    done = run_command(only)
    assert done.returncode == 0, done.note
    _wait_for(lambda: displays._state()[0][1].current is None, log)

    fix = displays.use_recommended(second.connector)
    done = run_command(fix.commands[0])
    assert done.returncode == 0, done.note
    _wait_for(lambda: displays._state()[0][1].current is not None, log)
    fix.check()
    assert fix.undo_now() == fix.undo
    # As if GNOME had gone back.
    assert run_command(only).returncode == 0
    _wait_for(lambda: displays._state()[0][1].current is None, log)
    with pytest.raises(ToolFailed, match="goes back"):
        fix.check()
