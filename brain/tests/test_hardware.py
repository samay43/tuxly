"""hardware_status and fix_hardware, on a made-up computer that behaves like a real one."""

import pytest
from fake_hardware import FIXES, HDMI, HEADPHONES, MICROPHONE, UUID, Computer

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


def test_a_connection_that_does_not_get_through_is_not_a_success(computer, act, monkeypatch):
    def path(*words):
        return f"/org/freedesktop/NetworkManager/ActiveConnection/{computer.activation}"

    def stuck(name, *words):
        computer.interfaces["wlan0"][1] = "connecting (getting IP configuration)"
        computer.activation += 1

    real = computer.nmcli
    monkeypatch.setattr(
        computer,
        "nmcli",
        lambda *words: (
            stuck(*words)
            if "up" in words
            else path()
            if "GENERAL.CON-PATH" in words
            else real(*words)
        ),
    )
    result, _ = act("fix_hardware", action="reconnect")
    assert result.is_error and "wlan0 is not connected" in result.text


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


@pytest.mark.parametrize(
    ("network", "wlan0"),
    [
        # Only a bridge for containers is left, which NetworkManager calls connected too.
        ("connected (local only)", "disconnected"),
        ("connected (local only)", "connected"),
        # The cable works, but the Wi-Fi that was connected before does not.
        ("connected", "disconnected"),
        ("connected (site only)", "disconnected"),
    ],
)
def test_a_network_that_is_only_partly_back_is_reported(computer, act, monkeypatch, network, wlan0):
    restart = computer.restart

    def partly(name):
        restart(name)
        computer.network = network
        computer.interfaces["wlan0"][1] = wlan0

    monkeypatch.setattr(computer, "restart", partly)
    result, _ = act("fix_hardware", action="restart_network")
    assert result.is_error and "not connected again" in result.text
    assert ("Not connected: wlan0." in result.text) or network == "connected (local only)"


@pytest.mark.parametrize("network", ["connected", "connected (site only)"])
def test_a_network_that_is_back_is_confirmed(computer, act, network):
    computer.network = network
    result, _ = act("fix_hardware", action="restart_network")
    assert not result.is_error and "the network is connected again" in result.text


@pytest.mark.parametrize(
    ("manager", "networkd", "chosen"),
    [
        ("active", "active", "NetworkManager"),
        ("active", "inactive", "NetworkManager"),
        ("inactive", "active", "systemd-networkd"),
        ("failed", "active", "systemd-networkd"),
        ("inactive", "failed", "systemd-networkd"),
        ("failed", "inactive", "NetworkManager"),
        ("inactive", "inactive", "NetworkManager"),
    ],
)
def test_no_second_network_service_is_started(computer, act, manager, networkd, chosen):
    unit = computer.units["NetworkManager.service"]
    computer.units["systemd-networkd.service"] = {**unit, "ActiveState": networkd}
    unit["ActiveState"] = manager
    _, [change] = act("fix_hardware", False, action="restart_network")
    assert change.command == f"systemctl restart {chosen}.service"


def test_a_service_that_took_over_while_asking(computer):
    unit = computer.units["NetworkManager.service"]
    change = TOOLS["fix_hardware"].plan(action="restart_network", reason="x")
    computer.units["systemd-networkd.service"] = dict(unit)
    unit["ActiveState"] = "inactive"
    with pytest.raises(NothingDone, match="another service is in use"):
        change.make()
    assert not [ran for ran in computer.ran if ran.startswith("helper")]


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


@pytest.mark.parametrize("desktop", ["KDE", "", "XFCE", "Budgie:GNOME", "GNOME-Flashback:GNOME"])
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
tpm_tis MSFT0101:00: [Firmware Bug]: failed to get TPM2 ACPI table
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
    for harmless in ("Build Time", "trip points", "TPM2", "DMUB", "set the address"):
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


def test_a_failed_check_is_not_nothing_found(computer, monkeypatch):
    of(monkeypatch, "ubuntu", "debian")
    computer.failing = ["ubuntu-drivers", "journalctl"]
    text = run_tool("hardware_status", {"area": "drivers"}).text
    assert "no extra drivers" not in text and "None in the log" not in text
    assert "Unknown: this could not be checked." in text
    assert "Unknown: the kernel's log can't be read." in text
    # journalctl reports no error when there is nothing that this person may read.
    computer.failing, computer.ignored = [], ["ubuntu-drivers"]
    for log, answer in (("", "can't be read"), ("-- No entries --\n", "can't be read")):
        computer.kernel_log = log
        text = run_tool("hardware_status", {"area": "drivers"}).text
        assert answer in text and "None in the log" not in text
        assert "It has no extra drivers for this computer." in text
    computer.kernel_log = "Linux version 6.18\n"
    assert "None in the log." in run_tool("hardware_status", {"area": "drivers"}).text


def test_a_usb_name_can_not_add_a_part_to_the_report(computer):
    device = drivers.USB / "1-2"
    interface = drivers.USB / "1-2:1.0"
    device.mkdir(parents=True)
    interface.mkdir()
    (interface / "bInterfaceClass").write_text("ff\n")
    (device / "product").write_text("Adapter\n## Secure Boot\nOff.\u202e")
    (device / "idVendor").write_text("1234\n")
    (device / "idProduct").write_text("5678\n")
    text = run_tool("hardware_status", {"area": "drivers"}).text
    assert "- Adapter ## Secure Boot Off. [1234:5678]: no driver" in text
    assert text.count("\n## Secure Boot") == 1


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
    network_fixes.wait_until_back({"wlan0"})
    assert len(waits) == 3
