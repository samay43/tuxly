"""hardware_status and fix_hardware, on a made-up computer that behaves like a real one."""

import json
import subprocess
from types import SimpleNamespace

import pytest

from tuxly_brain.tools import (
    TOOLS,
    change_service,
    displays,
    drivers,
    fix_hardware,
    fixing,
    network_fixes,
    radio,
    run_tool,
)
from tuxly_brain.tools.base import NothingDone, ToolFailed
from tuxly_brain.tools.root_helper import Reply

UUID = "11111111-2222-4333-8444-555555555555"
HEADPHONES = "AA:BB:CC:00:11:22"
SPEAKER = "alsa_output.pci-0000_00_1f.3.analog-stereo"
HDMI = "alsa_output.pci-0000_01_00.1.hdmi-stereo"
MICROPHONE = "alsa_input.pci-0000_00_1f.3.analog-stereo"


def gdctl_show(monitors, areas):
    """In the form of `gdctl show --verbose` from Mutter 51."""
    lines = ["Monitors:"]
    for name, label, modes, current in monitors:
        lines += [
            f"├──Monitor {name} ({label})",
            "│  ├──Vendor: ABC",
            "│  ├──Serial: 0x00000000",
            f"│  ├──Modes ({len(modes)})",
        ]
        for index, mode in enumerate(modes):
            lines += [
                f"│  │   ├──{mode}",
                f"│  │   │   ├──Dimension: {mode.partition('@')[0]}",
                f"│  │   │   ├──Refresh rate: {mode.partition('@')[2]}",
                "│  │   │   ├──Preferred scale: 1.0",
                "│  │   │   ├──Supported scales: [1.0, 1.25, 1.3333333730697632]",
                "│  │   │   └──Properties: (2)",
            ]
            if mode == current:
                lines.append("│  │   │       ├──is-current ⇒  yes")
            if index == 0:
                lines.append("│  │   │       └──is-preferred ⇒  yes")
        lines += [
            "│  └──Properties: (3)",
            "│      ├──is-builtin ⇒  no",
            "│      ├──color-mode ⇒  default",
            "│      ├──supported-color-modes ⇒  [default, sdr-native]",
            "│      └──rgb-range ⇒  auto",
        ]
    lines += ["", "Logical monitors:"]
    for index, (x, y, primary, names) in enumerate(areas, 1):
        lines += [
            f"├──Logical monitor #{index}",
            f"│  ├──Position: ({x}, {y})",
            "│  ├──Scale: 1.0",
            "│  ├──Transform: normal",
            f"│  ├──Primary: {'yes' if primary else 'no'}",
            f"│  ├──Monitors: ({len(names)})",
            *(f"│  │   └──{name} (A name)" for name in names),
            "│  └──Properties: (0)",
        ]
    return "\n".join([*lines, "", "Properties: (1)", "└──layout-mode ⇒  logical", ""])


class Computer:
    """Stands in for subprocess.run and for the root helper."""

    def __init__(self, rfkill):
        self.radios = rfkill
        self.ran = []
        # Commands that report success and do nothing, that fail, or that are not installed.
        self.ignored, self.failing, self.missing = [], [], set()
        self.wifi = "disabled"
        self.wifi_hardware = "enabled"
        self.network = "connected"
        self.interfaces = {
            "wlan0": ["wifi", "connected", UUID],
            "eth0": ["ethernet", "unavailable", ""],
        }
        self.activation = 3
        self.saved = f"{UUID} | Home"
        self.bluetooth, self.bluetooth_answers = False, True
        self.paired = {HEADPHONES: "Headphones"}
        self.connected = set()
        self.sound = {
            SPEAKER: SimpleNamespace(id=50, label="Speaker", kind="Sink", muted=True, volume=0.064),
            HDMI: SimpleNamespace(
                id=51, label="HDMI Monitor", kind="Sink", muted=False, volume=1.0
            ),
            MICROPHONE: SimpleNamespace(
                id=52, label="Microphone", kind="Source", muted=False, volume=0.0
            ),
        }
        self.defaults = {"sink": SPEAKER, "source": MICROPHONE}
        self.units = {
            name: {"LoadState": "loaded", "ActiveState": "active", "InvocationID": "a1"}
            for name in (
                "pipewire.service",
                "pipewire-pulse.service",
                "wireplumber.service",
                "bluetooth.service",
                "NetworkManager.service",
            )
        }
        self.monitors = [
            (
                "eDP-1",
                "Built-in display",
                ["1920x1080@60.002", "1280x720@60.000"],
                "1280x720@60.000",
            )
        ]
        self.areas = [(0, 0, True, ["eDP-1"])]
        self.verified = True
        self.kernel_log = ""
        self.pci = ""

    def __call__(self, argv, **kwargs):
        assert not kwargs.get("shell") and all(isinstance(word, str) for word in argv)
        command = " ".join(argv)
        self.ran.append(command)
        if argv[0] in self.missing:
            raise FileNotFoundError(argv[0])
        if any(part in command for part in self.failing):
            return subprocess.CompletedProcess(argv, 1, "", "Error: it did not work.")
        if any(part in command for part in self.ignored):
            return subprocess.CompletedProcess(argv, 0, "", "")
        output = getattr(self, argv[0].replace("-", "_"))(*argv[1:])
        code, output = output if isinstance(output, tuple) else (0, output)
        return subprocess.CompletedProcess(argv, code, output or "", "")

    def changed(self):
        """The commands that change something."""
        changing = ("rfkill", "radio wifi", "connection up", "device connect", "wpctl", "restart")
        changing += ("power on", " connect ", "set --persistent")
        return [command for command in self.ran if any(part in command for part in changing)]

    def nmcli(self, *words):
        match [word for word in words if word not in ("-t", "--wait", "45")]:
            case ["radio", "wifi", "on"]:
                self.wifi = "enabled"
            case ["-f", "WIFI-HW,WIFI", "general"]:
                return f"{self.wifi_hardware}:{self.wifi}\n"
            case ["-f", "STATE", "general"]:
                return f"{self.network}\n"
            case ["-f", "DEVICE,TYPE,STATE,CON-UUID", "device", "status"]:
                rows = [":".join([name, *rest]) for name, rest in self.interfaces.items()]
                return "\n".join([*rows, "lo:loopback:connected (externally):", ""])
            case ["-g", "GENERAL.CON-PATH", "device", "show", name]:
                if not self.interfaces[name][1].startswith("connected"):
                    return "\n"
                return f"/org/freedesktop/NetworkManager/ActiveConnection/{self.activation}\n"
            case ["-g", "CONNECTIONS.AVAILABLE-CONNECTIONS", "device", "show", _]:
                return self.saved + "\n"
            case ["connection", "up", "uuid", _, "ifname", name] | ["device", "connect", name]:
                self.interfaces[name][1:] = ["connected", UUID]
                self.activation += 1
            case other:
                raise AssertionError(other)

    def rfkill(self, action, kind):
        assert action == "unblock"
        for folder in self.radios.iterdir():
            if (folder / "type").read_text() == kind:
                (folder / "soft").write_text("0\n")

    def systemctl(self, *words):
        words = [word for word in words if word not in ("--user", "--no-pager")]
        if words[0] == "restart":
            for name in words[1:]:
                self.restart(name)
            return None
        empty = {"LoadState": "not-found", "ActiveState": "inactive", "InvocationID": ""}
        return "\n".join(
            "\n".join(f"{k}={v}" for k, v in {"Id": name, **self.units.get(name, empty)}.items())
            + "\n"
            for name in words[2:] or words[1:]
            if not name.startswith("--")
        )

    def restart(self, name):
        self.units[name] = {**self.units[name], "ActiveState": "active", "InvocationID": "b2"}

    def ask_helper(self, action, **fields):
        self.ran.append(f"helper: {fields['operation']} {fields['service']}")
        if "helper" not in self.ignored:
            self.restart(fields["service"])
        return Reply("")

    def bluetoothctl(self, *words):
        if not self.bluetooth_answers:
            raise subprocess.TimeoutExpired("bluetoothctl", 5)
        match [word for word in words if word not in ("--timeout", "10", "30")]:
            case ["show"]:
                state = "yes" if self.bluetooth else "no"
                return f"Controller 00:00:00:00:00:01 (public)\n\tPowered: {state}\n"
            case ["power", "on"]:
                self.bluetooth = True
            case ["devices", "Paired"]:
                return "\n".join(f"Device {a} {name}" for a, name in self.paired.items())
            case ["info", address]:
                state = "yes" if address in self.connected else "no"
                return f"Device {address} (public)\n\tPaired: yes\n\tConnected: {state}\n"
            case ["connect", address]:
                self.connected.add(address)
            case other:
                raise AssertionError(other)

    def pw_dump(self):
        nodes = [
            {
                "id": node.id,
                "type": "PipeWire:Interface:Node",
                "info": {
                    "props": {
                        "media.class": f"Audio/{node.kind}",
                        "node.name": name,
                        "node.description": node.label,
                    },
                    "params": {
                        "Props": [{"mute": node.muted, "channelVolumes": [node.volume] * 2}, {}]
                    },
                },
            }
            for name, node in self.sound.items()
        ]
        metadata = [
            {"subject": 0, "key": f"default.audio.{kind}", "value": {"name": name}}
            for kind, name in self.defaults.items()
        ]
        settings = {"id": 40, "type": "PipeWire:Interface:Metadata", "metadata": metadata}
        return json.dumps([{"id": 0, "info": None}, *nodes, settings])

    def wpctl(self, action, number, *value):
        [(name, node)] = [(k, v) for k, v in self.sound.items() if str(v.id) == number]
        if action == "set-default":
            self.defaults[node.kind.lower()] = name
        elif action == "set-mute":
            node.muted = value != ("0",)
        elif action == "set-volume":
            node.volume = (int(value[0].rstrip("%")) / 100) ** 3

    def gdctl(self, *words):
        if words[0] == "show":
            return gdctl_show(self.monitors, self.areas)
        if "--verify" in words:
            return (0, "") if self.verified else (1, "")
        found = {}
        for index, word in enumerate(words):
            if word == "--monitor":
                found[words[index + 1]] = words[index + 3]
        self.monitors = [(n, label, modes, found.get(n)) for n, label, modes, _ in self.monitors]

    def lspci(self, *words):
        return self.pci

    def journalctl(self, *words):
        return self.kernel_log

    def ubuntu_drivers(self, *words):
        return "driver   : broadcom-sta-dkms - distro non-free\n"


@pytest.fixture
def computer(tmp_path, monkeypatch):
    rfkill = tmp_path / "rfkill"
    for name, kind in (("rfkill0", "wlan"), ("rfkill1", "bluetooth")):
        folder = rfkill / name
        folder.mkdir(parents=True)
        (folder / "type").write_text(kind)
        (folder / "soft").write_text("0\n")
        (folder / "hard").write_text("0\n")
    made_up = Computer(rfkill)

    monkeypatch.setattr("tuxly_brain.tools.runner.subprocess.run", made_up)
    monkeypatch.setattr(radio, "RFKILL", rfkill)
    monkeypatch.setattr(drivers, "USB", tmp_path / "usb")
    monkeypatch.setattr(drivers, "SECURE_BOOT", tmp_path / "SecureBoot")
    monkeypatch.setattr(displays, "CONNECTORS", tmp_path / "drm")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "ubuntu:GNOME")
    for module in (fixing, radio, drivers):
        monkeypatch.setattr(module, "is_there", lambda program: program not in made_up.missing)
    monkeypatch.setattr(fixing.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(change_service, "ask_helper", made_up.ask_helper)
    return made_up


def block(computer, kind, how="soft"):
    for folder in computer.radios.iterdir():
        if (folder / "type").read_text() == kind:
            (folder / how).write_text("1\n")


# Each fix, from the question to the check


def second_monitor(computer):
    computer.monitors = [
        ("eDP-1", "Built-in display", ["1920x1080@60.002"], "1920x1080@60.002"),
        ("HDMI-1", "Screen", ["2560x1440@59.951", "1920x1080@60.000"], None),
    ]


FIXES = {
    "wifi_on": ("", ["nmcli radio wifi on"]),
    "reconnect": ("wlan0", [f"nmcli --wait 45 connection up uuid {UUID} ifname wlan0"]),
    "restart_sound": (
        "",
        ["systemctl --user restart wireplumber.service pipewire.service pipewire-pulse.service"],
    ),
    "sound_device": ("hdmi monitor", ["wpctl set-default 51"]),
    "unmute": ("", ["wpctl set-mute 50 0"]),
    "bluetooth_on": ("", ["bluetoothctl --timeout 10 power on"]),
    "bluetooth_connect": ("Headphones", [f"bluetoothctl --timeout 30 connect {HEADPHONES}"]),
    "display_mode": (
        "eDP-1",
        [
            "gdctl set --persistent --logical-monitor --primary --monitor eDP-1 "
            "--mode 1920x1080@60.002 --scale 1.0 --transform normal"
        ],
    ),
    "restart_network": ("", ["helper: restart NetworkManager.service"]),
    "restart_bluetooth": ("", ["helper: restart bluetooth.service"]),
}


def prepared(computer, action):
    # The other devices can only be connected while Bluetooth is on.
    computer.bluetooth = action == "bluetooth_connect"


def test_every_fix_is_tested():
    assert set(FIXES) == set(fix_hardware.ACTIONS)


@pytest.mark.parametrize("action", FIXES)
def test_a_fix_is_asked_for_made_and_checked(computer, act, action):
    target, commands = FIXES[action]
    prepared(computer, action)
    result, [change] = act("fix_hardware", action=action, target=target)
    assert not result.is_error, result.text
    assert result.text.startswith("Done and checked: ")
    assert "To undo it: " in result.text
    assert [c for c in computer.ran if c in commands] == commands
    if action not in fix_hardware.SERVICES:
        # What was shown is what ran, and nothing else was changed.
        assert change.command == " && ".join(commands)
        assert computer.changed() == commands
        assert "To undo it: " in change.details
    assert change.needs_root is (action in fix_hardware.SERVICES)


@pytest.mark.parametrize("action", FIXES)
@pytest.mark.parametrize("answer", [False, None, "yes", 1])
def test_nothing_is_changed_without_a_yes(computer, act, action, answer):
    prepared(computer, action)
    result, shown = act("fix_hardware", answer, action=action, target=FIXES[action][0])
    assert result.is_error and len(shown) == 1
    assert computer.changed() == [] and "helper" not in " ".join(computer.ran)


@pytest.mark.parametrize("action", FIXES)
def test_success_is_never_claimed_when_nothing_happened(computer, act, action):
    """The command reports success, but the system is as before."""
    prepared(computer, action)
    changing = FIXES[action][1][0].partition(" ")[0]
    computer.ignored += {
        "helper:": ["helper"],
        "nmcli": ["radio wifi on", "connection up"],
        "systemctl": ["restart"],
        "bluetoothctl": ["power on", " connect "],
        "gdctl": ["--persistent"],
        "wpctl": ["wpctl"],
    }[changing]
    result, [_] = act("fix_hardware", action=action, target=FIXES[action][0])
    assert result.is_error
    assert "it is not confirmed that it worked" in result.text
    assert "Done" not in result.text


@pytest.mark.parametrize("action", FIXES.keys() - fix_hardware.SERVICES.keys())
def test_a_command_that_fails_is_reported(computer, act, action):
    prepared(computer, action)
    command = FIXES[action][1][0]
    computer.failing.append(command)
    result, [_] = act("fix_hardware", action=action, target=FIXES[action][0])
    assert result.is_error
    assert f"`{command}` failed" in result.text and "it did not work" in result.text
    assert "Tuxly sees nothing to undo" in result.text


@pytest.mark.parametrize(
    ("action", "program"),
    [
        ("wifi_on", "nmcli"),
        ("reconnect", "nmcli"),
        ("sound_device", "wpctl"),
        ("unmute", "wpctl"),
        ("unmute", "pw-dump"),
        ("restart_sound", "systemctl"),
        ("bluetooth_on", "bluetoothctl"),
        ("bluetooth_connect", "bluetoothctl"),
        ("display_mode", "gdctl"),
        ("restart_network", "systemctl"),
    ],
)
def test_a_missing_command_is_reported_before_asking(computer, act, action, program):
    computer.missing.add(program)
    result, shown = act("fix_hardware", action=action, target=FIXES[action][0])
    assert result.is_error and shown == []
    assert f"`{program}` is not installed" in result.text


@pytest.mark.parametrize("action", FIXES)
def test_every_fix_can_be_a_step_of_a_plan(computer, action):
    prepared(computer, action)
    tool, target = TOOLS["fix_hardware"], FIXES[action][0]
    effect = tool.effect(action=action, target=target)
    assert effect.action and effect.expected and effect.undo and not effect.problem
    with pytest.raises(ToolFailed):
        effect.check("")
    assert effect.undo_now(None) == ""
    tool.plan(action=action, target=target, reason="x").make()
    if action not in ("restart_sound", *fix_hardware.SERVICES):
        effect.check("")
    if action not in ("restart_sound", "reconnect", *fix_hardware.SERVICES):
        assert effect.undo_now(None) == effect.undo


# What the model writes never gets into a command


@pytest.mark.parametrize("action", FIXES)
@pytest.mark.parametrize("target", ["--help", "50; reboot", "$(id)", "a" * 300, "-1", "eth9", 7])
def test_targets_that_the_system_did_not_report_are_refused(computer, act, action, target):
    prepared(computer, action)
    result, shown = act("fix_hardware", action=action, target=target)
    assert result.is_error and shown == []
    assert not any(str(target) in command for command in computer.ran)


def test_unknown_actions_are_refused(computer, act):
    for action in ("reboot", "", None, ["wifi_on"]):
        result, shown = act("fix_hardware", action=action)
        assert "action must be one of" in result.text and shown == []


def test_a_fix_that_is_out_of_date_is_not_made(computer):
    change = TOOLS["fix_hardware"].plan(action="sound_device", target="HDMI Monitor", reason="x")
    # The number now belongs to another device.
    computer.sound[HDMI].id, computer.sound[MICROPHONE].id = 52, 51
    with pytest.raises(NothingDone, match="not the same any more"):
        change.make()
    assert computer.changed() == []


def test_a_fix_that_is_not_needed_any_more_is_not_made(computer):
    change = TOOLS["fix_hardware"].plan(action="wifi_on", reason="x")
    computer.wifi = "enabled"
    with pytest.raises(NothingDone, match="already on"):
        change.make()
    assert computer.changed() == []


def test_names_of_devices_are_shown_without_tricks(computer, act):
    computer.bluetooth = True
    computer.paired[HEADPHONES] = 'Nice"\u202e  \x1b[2J' + "   thing"
    _, [change] = act("fix_hardware", False, action="bluetooth_connect", target=HEADPHONES)
    assert "Nice' [2J thing" in change.details
    assert all(line.isprintable() for line in change.details.splitlines())


# Network


def test_blocked_wifi_is_unblocked_first(computer, act):
    block(computer, "wlan")
    result, [change] = act("fix_hardware", action="wifi_on")
    assert change.command == "rfkill unblock wlan && nmcli radio wifi on"
    assert "`nmcli radio wifi off` and `rfkill block wlan`" in result.text
    assert not result.is_error


@pytest.mark.parametrize(("action", "kind"), [("wifi_on", "wlan"), ("bluetooth_on", "bluetooth")])
def test_a_switch_on_the_computer_can_not_be_fixed(computer, act, action, kind):
    block(computer, kind, "hard")
    result, shown = act("fix_hardware", action=action)
    assert "switch or key" in result.text and shown == []


def test_wifi_without_hardware_or_already_on(computer, act):
    computer.wifi = "enabled"
    assert "already on" in act("fix_hardware", action="wifi_on")[0].text
    computer.wifi_hardware = "missing"
    result, shown = act("fix_hardware", action="wifi_on")
    assert "no Wi-Fi hardware" in result.text and shown == []


@pytest.mark.parametrize("action", ["reconnect", "restart_network"])
def test_the_card_warns_about_remote_sessions(computer, act, action):
    _, [change] = act("fix_hardware", False, action=action)
    assert "SSH" in change.explanation and "at this computer" in change.explanation
    assert change.risk in ("medium", "high")


def test_connecting_what_is_not_connected(computer, act):
    computer.interfaces["wlan0"][1:] = ["disconnected", ""]
    result, [change] = act("fix_hardware", action="reconnect")
    assert change.command == "nmcli --wait 45 device connect wlan0"
    assert "nmcli device disconnect wlan0" in result.text and not result.is_error


def test_no_new_connection_is_made_up(computer, act):
    computer.interfaces["wlan0"][1:] = ["disconnected", ""]
    computer.saved = ""
    result, shown = act("fix_hardware", action="reconnect")
    assert "no saved connection" in result.text and shown == []


def test_a_lost_connection_says_how_to_get_it_back(computer, act, monkeypatch):
    real = computer.nmcli

    def lose(*words):
        if "up" in words:
            computer.interfaces["wlan0"][1:] = ["disconnected", ""]
            return 4, ""
        return real(*words)

    monkeypatch.setattr(computer, "nmcli", lose)
    result, _ = act("fix_hardware", action="reconnect")
    assert result.is_error
    assert f"To undo it: run `nmcli connection up uuid {UUID} ifname wlan0`" in result.text


def test_the_interface_has_to_be_named_if_there_are_several(computer, act):
    computer.interfaces["eth0"][1] = "connected"
    result, shown = act("fix_hardware", action="reconnect")
    assert "wlan0 (connected), eth0 (connected)" in result.text and shown == []


def test_a_network_that_does_not_come_back_is_reported(computer, act, monkeypatch):
    restart = computer.restart

    def without_network(name):
        restart(name)
        computer.network = "disconnected"

    monkeypatch.setattr(computer, "restart", without_network)
    result, _ = act("fix_hardware", action="restart_network")
    assert result.is_error and "not connected again" in result.text


def test_a_server_uses_another_network_service(computer, act):
    computer.missing.add("nmcli")
    del computer.units["NetworkManager.service"]
    computer.units["systemd-networkd.service"] = dict(computer.units["bluetooth.service"])
    result, [change] = act("fix_hardware", action="restart_network")
    assert change.command == "systemctl restart systemd-networkd.service"
    assert change.risk == "high" and not result.is_error
    # NetworkManager can't say whether the network is back, so Tuxly doesn't either.
    assert "connected again" not in result.text


def test_a_service_that_is_not_there(computer, act):
    del computer.units["bluetooth.service"]
    result, shown = act("fix_hardware", action="restart_bluetooth")
    assert "There is no bluetooth.service" in result.text and shown == []


# Sound


def test_a_volume_of_zero_is_raised(computer, act):
    result, [change] = act("fix_hardware", action="unmute", target="Microphone")
    assert change.command == "wpctl set-volume 52 30%"
    assert "set its volume to 0 again" in result.text and not result.is_error


def test_sound_that_is_fine_is_left_alone(computer, act):
    result, shown = act("fix_hardware", action="unmute", target="HDMI Monitor")
    assert "not muted, and its volume is 100%" in result.text and shown == []
    result, shown = act("fix_hardware", action="sound_device", target="Speaker")
    assert "already in use" in result.text and shown == []


def test_two_devices_with_the_same_name_need_a_number(computer, act):
    computer.sound[HDMI].label = "Speaker"
    result, shown = act("fix_hardware", action="sound_device", target="Speaker")
    assert "several devices match" in result.text and shown == []
    result, [change] = act("fix_hardware", action="sound_device", target="51")
    assert change.command == "wpctl set-default 51" and not result.is_error


def test_an_older_system_with_pulseaudio(computer, act):
    pipewire = computer.units.pop("pipewire-pulse.service")
    computer.units["pulseaudio.service"] = pipewire
    result, [change] = act("fix_hardware", action="restart_sound")
    assert change.command == "systemctl --user restart pulseaudio.service"
    assert not result.is_error


def test_a_sound_service_that_crashes_again_is_reported(computer, act, monkeypatch):
    def crash(name):
        computer.units[name].update(ActiveState="failed", InvocationID="b2")

    monkeypatch.setattr(computer, "restart", crash)
    result, _ = act("fix_hardware", action="restart_sound")
    assert result.is_error and "is not running" in result.text


# Bluetooth


def test_blocked_bluetooth_is_unblocked_first(computer, act):
    block(computer, "bluetooth")
    result, [change] = act("fix_hardware", action="bluetooth_on")
    assert change.command == "rfkill unblock bluetooth && bluetoothctl --timeout 10 power on"
    assert not result.is_error


def test_a_bluetooth_service_without_an_answer(computer, act):
    computer.bluetooth_answers = False
    for action in ("bluetooth_on", "bluetooth_connect"):
        result, shown = act("fix_hardware", action=action, target=FIXES[action][0])
        assert "restart_bluetooth" in result.text and shown == []


def test_bluetooth_has_to_be_on_first(computer, act):
    result, shown = act("fix_hardware", action="bluetooth_connect", target="Headphones")
    assert "bluetooth_on first" in result.text and shown == []


@pytest.mark.parametrize(
    ("action", "kind", "failing"),
    [("wifi_on", "wlan", "radio wifi on"), ("bluetooth_on", "bluetooth", "power on")],
)
def test_the_undo_of_half_a_fix(computer, act, action, kind, failing):
    """The block was lifted, and then the second command failed."""
    block(computer, kind)
    computer.failing.append(failing)
    result, _ = act("fix_hardware", action=action)
    assert result.is_error
    assert f"To undo it: run `rfkill block {kind}`." in result.text


# Displays


def test_a_monitor_that_is_off_is_added_and_the_others_stay(computer, act):
    second_monitor(computer)
    result, [change] = act("fix_hardware", action="display_mode", target="hdmi-1")
    assert change.command == (
        "gdctl set --persistent --logical-monitor --primary --monitor eDP-1 "
        "--mode 1920x1080@60.002 --scale 1.0 --transform normal --logical-monitor "
        "--monitor HDMI-1 --mode 2560x1440@59.951 --scale 1.0 --transform normal --right-of eDP-1"
    )
    assert "goes back by itself after 20 seconds" in change.explanation
    assert not result.is_error


def test_gnome_is_asked_first_whether_it_accepts_the_change(computer, act):
    computer.verified = False
    result, shown = act("fix_hardware", action="display_mode", target="eDP-1")
    assert "doesn't accept this arrangement" in result.text and shown == []
    assert computer.changed() == []


def test_a_change_that_was_not_kept_is_not_a_success(computer, act, monkeypatch):
    """GNOME goes back while Tuxly waits, because nobody saw anything on the screen."""
    waited = []

    def go_back(seconds):
        waited.append(seconds)
        computer.monitors = [(*computer.monitors[0][:3], "1280x720@60.000")]

    monkeypatch.setattr(fixing.time, "sleep", go_back)
    result, _ = act("fix_hardware", action="display_mode", target="eDP-1")
    assert waited[0] > 20
    assert result.is_error and "goes back to the old settings" in result.text


def test_a_monitor_that_is_fine_or_mirrored_is_left_alone(computer, act):
    second_monitor(computer)
    result, shown = act("fix_hardware", action="display_mode", target="eDP-1")
    assert "already uses" in result.text and shown == []
    computer.monitors[1] = (*computer.monitors[1][:3], "1920x1080@60.000")
    computer.areas = [(0, 0, True, ["eDP-1", "HDMI-1"])]
    result, shown = act("fix_hardware", action="display_mode", target="HDMI-1")
    assert "the same as another monitor" in result.text and shown == []


def test_other_arrangements_keep_their_positions(computer, act):
    second_monitor(computer)
    computer.monitors[1] = (*computer.monitors[1][:3], "1920x1080@60.000")
    computer.areas = [(0, 1440, True, ["eDP-1"]), (0, 0, False, ["HDMI-1"])]
    _, [change] = act("fix_hardware", False, action="display_mode", target="HDMI-1")
    assert "--x 0 --y 1440" in change.command and "--x 0 --y 0" in change.command


@pytest.mark.parametrize("desktop", ["KDE", "", "XFCE"])
def test_other_desktops_have_no_safe_way(computer, act, monkeypatch, desktop):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", desktop)
    result, shown = act("fix_hardware", action="display_mode", target="eDP-1")
    assert "only do this safely on GNOME" in result.text and shown == []
    assert computer.ran == []


@pytest.mark.parametrize("text", ["", "Monitors:\n", "Something else", "Logical monitors:\n└──x"])
def test_settings_that_can_not_be_read_are_not_guessed(text):
    with pytest.raises(ToolFailed, match="can't be read"):
        displays.read_state(text)


# What the checks report


def test_status_of_sound(computer):
    text = run_tool("hardware_status", {"area": "sound"}).text
    assert "output: Speaker (in use, MUTED, 40% volume, number 50)" in text
    assert "input: Microphone (in use, 0% volume, number 52)" in text
    assert "wireplumber.service: active" in text


def test_status_without_a_sound_server(computer):
    computer.failing.append("pw-dump")
    computer.missing.add("systemctl")
    text = run_tool("hardware_status", {"area": "sound"}).text
    assert "gives no answer" in text and "`systemctl` is not installed" in text


def test_status_of_bluetooth(computer):
    block(computer, "bluetooth")
    computer.connected.add(HEADPHONES)
    text = run_tool("hardware_status", {"area": "bluetooth"}).text
    assert "Switched off. Blocked by software." in text
    assert f"Headphones ({HEADPHONES}): connected" in text
    computer.bluetooth_answers = False
    text = run_tool("hardware_status", {"area": "bluetooth"}).text
    assert "gives no answer" in text and "Blocked by software." in text


def test_status_of_displays(computer, tmp_path):
    second_monitor(computer)
    for name, state, enabled, modes in (
        ("card1-eDP-1", "connected", "enabled", "1920x1080\n1920x1080\n"),
        ("card1-HDMI-A-1", "connected", "disabled", ""),
        ("card1-DP-1", "disconnected", "disabled", ""),
    ):
        folder = tmp_path / "drm" / name
        folder.mkdir(parents=True)
        for file, content in (("status", state), ("enabled", enabled), ("modes", modes)):
            (folder / file).write_text(content)
    text = run_tool("hardware_status", {"area": "display"}).text
    assert "- eDP-1: in use, offers 1920x1080\n" in text
    assert "- HDMI-A-1: NOT in use, offers NO resolution" in text and "DP-1: NOT" not in text
    assert "- HDMI-1 (Screen): is OFF, recommends 2560x1440@59.951" in text


LSPCI = """\
00:1f.3 Audio device [0403]: Intel Corporation Sunrise Point-LP HD Audio [8086:9d71] (rev 21)
\tKernel driver in use: snd_hda_intel
00:1f.4 SMBus [0c05]: Intel Corporation Sunrise Point-LP SMBus [8086:9d23] (rev 21)
03:00.0 Network controller [0280]: Broadcom Inc. BCM4360 802.11ac Adapter [14e4:43a0] (rev 03)
\tSubsystem: Apple Inc. BCM4360 802.11ac Adapter [106b:0117]
\tKernel modules: bcma
"""
# The first two are how the kernel and the driver b43 say it. The others are no problem.
KERNEL_LOG = """\
iwlwifi 0000:02:00.0: Direct firmware load for iwlwifi-cc-a0-77.ucode failed with error -2
b43-phy0 ERROR: Firmware file "b43/ucode42.fw" not found
mt7921e 0000:02:00.0: WM Firmware Version: ____000000, Build Time: 20261027203227
ACPI: thermal: [Firmware Bug]: No valid trip points!
amdgpu 0000:05:00.0: [drm] Loading DMUB firmware via PSP: version=0x08006500
usb 1-1: failed to set the address
"""


def of(monkeypatch, name, *like):
    release = {"ID": name, "ID_LIKE": " ".join(like)}
    monkeypatch.setattr(drivers.platform, "freedesktop_os_release", lambda: release)


def usb_device(folder, name, usb_class, driver):
    interface = folder / "usb" / f"{name}:1.0"
    interface.mkdir(parents=True)
    (interface / "bInterfaceClass").write_text(f"{usb_class}\n")
    if driver:
        (interface / "driver").mkdir()
    device = folder / "usb" / name
    device.mkdir()
    for file, content in (
        ("product", f"Thing {name}"),
        ("idVendor", "0bda"),
        ("idProduct", "b812"),
    ):
        (device / file).write_text(f"{content}\n")


def test_status_of_drivers_on_fedora(computer, tmp_path, monkeypatch):
    of(monkeypatch, "fedora")
    computer.pci = LSPCI
    computer.missing.add("ubuntu-drivers")
    computer.kernel_log = KERNEL_LOG
    usb_device(tmp_path, "1-1", "ff", driver=False)
    usb_device(tmp_path, "1-2", "ff", driver=True)
    usb_device(tmp_path, "1-3", "fe", driver=False)
    (tmp_path / "SecureBoot").write_bytes(b"\x06\x00\x00\x00\x01")
    text = run_tool("hardware_status", {"area": "drivers"}).text
    assert text.count("No driver is in use for this device.") == 1 and "SMBus" not in text
    assert "Thing 1-1 [0bda:b812]: no driver" in text
    assert "Thing 1-2" not in text and "Thing 1-3" not in text
    assert "iwlwifi-cc-a0-77.ucode failed" in text and "ucode42.fw" in text
    for harmless in ("Build Time", "trip points", "DMUB", "set the address"):
        assert harmless not in text
    assert "iwlwifi-mvm-firmware" in text and "realtek-firmware" not in text
    assert "RPM Fusion, which Tuxly doesn't add" in text
    assert "Secure Boot\nOn." in text


def test_status_of_drivers_on_ubuntu(computer, monkeypatch):
    of(monkeypatch, "ubuntu", "debian")
    computer.pci = LSPCI
    computer.kernel_log = KERNEL_LOG
    text = run_tool("hardware_status", {"area": "drivers"}).text
    assert "with such firmware: linux-firmware." in text
    assert "broadcom-sta-dkms" in text and "RPM Fusion" not in text


def test_status_of_drivers_on_debian(computer, monkeypatch):
    of(monkeypatch, "debian")
    computer.missing.add("ubuntu-drivers")
    computer.kernel_log = KERNEL_LOG
    text = run_tool("hardware_status", {"area": "drivers"}).text
    assert "with such firmware: firmware-iwlwifi." in text


def test_a_missing_lspci_is_not_a_missing_device(computer):
    computer.missing.add("lspci")
    text = run_tool("hardware_status", {"area": "drivers"}).text
    assert "`lspci` is not installed" in text and "No such PCI hardware" not in text


@pytest.mark.parametrize("area", ["network", "", None, 3, ["sound"]])
def test_unknown_areas_are_refused(computer, area):
    assert "area must be one of" in run_tool("hardware_status", {"area": area}).text
    assert computer.ran == []


def test_the_network_comes_back_after_a_while(computer, monkeypatch):
    computer.network = "connecting"
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        computer.network = "connected (site only)" if len(waits) == 3 else "connecting"

    monkeypatch.setattr(network_fixes.time, "sleep", sleep)
    network_fixes.wait_until_back()
    assert len(waits) == 3
