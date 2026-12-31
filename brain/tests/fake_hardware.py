"""Hardware that doesn't exist, for tests. It answers in the form of the real commands."""

import json
import subprocess
from types import SimpleNamespace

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


# An example of every fix: the device, and the commands that make it.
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
