import pytest

from tuxly_brain.tools import run_tool

FEDORA_LSPCI = """\
00:00.0 Host bridge [0600]: Advanced Micro Devices, Inc. [AMD] Phoenix Root Complex [1022:14e8]
02:00.0 Network controller [0280]: MEDIATEK Corp. MT7922 802.11ax Adapter [14c3:0616] (rev 02)
\tSubsystem: MEDIATEK Corp. Device [14c3:223c]
\tKernel driver in use: mt7921e
\tKernel modules: mt7921e
03:00.0 VGA compatible controller [0300]: NVIDIA Corporation AD107M [10de:28a0] (rev a1)
\tKernel driver in use: nvidia
"""

# A Broadcom chip with no driver loaded, which is the case Tuxly was started for.
UBUNTU_LSPCI = """\
00:1f.3 Audio device [0403]: Intel Corporation Sunrise Point-LP HD Audio [8086:9d71] (rev 21)
\tKernel driver in use: snd_hda_intel
03:00.0 Network controller [0280]: Broadcom Inc. BCM4360 802.11ac Adapter [14e4:43a0] (rev 03)
\tSubsystem: Apple Inc. BCM4360 802.11ac Adapter [106b:0117]
\tKernel modules: bcma
"""


def test_network_status_fedora_with_wifi_off(commands):
    commands.reply(
        "nmcli",
        "-f",
        "WIFI-HW,WIFI,STATE,CONNECTIVITY",
        stdout="WIFI-HW  WIFI      STATE\nenabled  disabled  disconnected\n",
    )
    commands.reply(
        "nmcli", "-f", "DEVICE,TYPE,STATE", stdout="DEVICE TYPE STATE\nwlo1 wifi unavailable\n"
    )
    commands.reply("ip", stdout="lo UNKNOWN 127.0.0.1/8\nwlo1 DOWN\n")
    commands.reply("rfkill", stdout="0: phy0: Wireless LAN\n\tSoft blocked: yes\n")
    commands.reply("lspci", stdout=FEDORA_LSPCI)
    commands.reply("lsusb", stdout="Bus 001 Device 001: ID 1d6b:0002 Linux Foundation root hub\n")

    text = run_tool("network_status", {}).text
    assert "enabled  disabled  disconnected" in text
    assert "Soft blocked: yes" in text
    assert "wlo1 DOWN" in text
    assert "Kernel driver in use: mt7921e" in text
    assert "No driver is in use" not in text
    assert "Host bridge" not in text
    assert "NVIDIA" not in text and "nvidia" not in text


def test_network_status_ubuntu_server_with_no_wifi_driver(commands):
    """Ubuntu Server has no NetworkManager, and this chip has no driver loaded."""
    commands.reply("ip", stdout="lo UNKNOWN 127.0.0.1/8\nenp2s0 UP 10.0.0.5/24\n")
    commands.reply("lspci", stdout=UBUNTU_LSPCI)

    text = run_tool("network_status", {}).text
    assert "`nmcli` is not installed" in text
    assert "enp2s0 UP" in text
    assert "BCM4360" in text
    # Said in words, because a model overlooks a line that is missing.
    assert text.count("No driver is in use for this device.") == 1
    assert "Kernel driver in use" not in text


def test_network_status_when_networkmanager_is_stopped(commands):
    commands.reply("nmcli", stderr="Error: NetworkManager is not running.\n", code=8)
    assert "NetworkManager is not running" in run_tool("network_status", {}).text


def test_network_status_without_pci_network_hardware(commands):
    commands.reply("lspci", stdout=FEDORA_LSPCI.splitlines()[0])
    assert "No such PCI hardware found" in run_tool("network_status", {}).text


def test_recent_logs_fedora(commands):
    line = "2026-12-18T13:08:24+05:30 fedora NetworkManager[1200]: <warn> device (wlo1): failed"
    commands.reply("journalctl", stdout=line + "\n")

    result = run_tool("recent_logs", {"lines": 20, "service": "NetworkManager"})
    assert line in result.text
    argv = commands.calls[0][0]
    assert argv[argv.index("-n") + 1] == "20"
    assert "--unit=NetworkManager" in argv


def test_recent_logs_ubuntu_user_outside_the_adm_group(commands):
    commands.reply(
        "journalctl",
        stdout="-- No entries --\n",
        stderr="Hint: You are currently not seeing messages from other users and the system.\n",
    )
    result = run_tool("recent_logs", {})
    assert not result.is_error
    assert "not seeing messages from other users" in result.text
    assert not any(part.startswith("--unit") for part in commands.calls[0][0])


@pytest.mark.parametrize("lines", [0, -5, 201, 10**9, "50", 5.5, True, None])
def test_recent_logs_rejects_bad_line_counts(commands, lines):
    result = run_tool("recent_logs", {"lines": lines})
    assert result.is_error
    assert "lines must be" in result.text
    assert commands.calls == []


@pytest.mark.parametrize(
    "service",
    ["", "-f", "--since=today", "ssh; reboot", "$(id)", "a b", "ssh\n", "*", "../x", "a" * 129, 7],
)
def test_recent_logs_rejects_bad_service_names(commands, service):
    result = run_tool("recent_logs", {"service": service})
    assert result.is_error
    assert "service must be" in result.text
    assert commands.calls == []


@pytest.mark.parametrize("service", ["sshd", "ssh.service", "user@1000.service", "dbus-broker"])
def test_recent_logs_accepts_real_service_names(commands, service):
    commands.reply("journalctl", stdout="ok")
    assert not run_tool("recent_logs", {"service": service}).is_error


def test_services_fedora_none_failed(commands):
    commands.reply("systemctl", stdout="")
    assert "No failed services." in run_tool("services", {}).text
    assert len(commands.calls) == 1


def test_services_ubuntu_failed_and_running(commands):
    def units(state, line):
        commands.reply(
            "systemctl", "list-units", "--type=service", f"--state={state}", stdout=line + "\n"
        )

    units("failed", "apache2.service loaded failed failed The Apache HTTP Server")
    units("running", "ssh.service loaded active running OpenBSD Secure Shell server")

    text = run_tool("services", {"include_running": True}).text
    assert "apache2.service loaded failed" in text
    assert "ssh.service loaded active running" in text


def test_services_does_not_claim_success_when_the_check_failed(commands):
    commands.reply("systemctl", stderr="System has not been booted with systemd\n", code=1)
    text = run_tool("services", {}).text
    assert "No failed services" not in text
    assert "not been booted with systemd" in text


def test_services_rejects_non_boolean(commands):
    assert run_tool("services", {"include_running": "yes"}).is_error
    assert commands.calls == []


@pytest.mark.parametrize("distro", ["Fedora Linux 45 (Workstation Edition)", "Ubuntu 24.04.3 LTS"])
def test_system_overview(commands, monkeypatch, distro):
    monkeypatch.setattr(
        "platform.freedesktop_os_release", lambda: {"NAME": "x", "PRETTY_NAME": distro}
    )
    monkeypatch.setattr("platform.release", lambda: "6.8.0-generic")
    memory = "               total        used\nMem:            14Gi       4.8Gi"
    commands.reply("lscpu", stdout="Model name:  AMD Ryzen 7\nFlags:  fpu vme\nCPU(s):  16\n")
    commands.reply("free", stdout=memory + "\n")

    text = run_tool("system_overview", {}).text
    for expected in (distro, "6.8.0-generic", "AMD Ryzen 7", "CPU(s):  16", memory):
        assert expected in text
    assert "Flags" not in text
    assert "df" not in [argv[0] for argv, _ in commands.calls]


def test_system_overview_without_os_release(commands, monkeypatch):
    def missing():
        raise OSError

    monkeypatch.setattr("platform.freedesktop_os_release", missing)
    assert "could not be read" in run_tool("system_overview", {}).text
