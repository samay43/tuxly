import re
import subprocess

import pytest
import yaml

from tuxly_brain.backends import tool_label
from tuxly_brain.tools import TOOLS, run_tool
from tuxly_brain.tools import run_readonly as module
from tuxly_brain.tools.allowlist import ALLOWLIST, parse_allowlist
from tuxly_brain.tools.redact import HIDDEN
from tuxly_brain.tools.runner import MAX_OUTPUT_CHARS, SEARCH_PATH


@pytest.fixture(autouse=True)
def not_root(monkeypatch):
    monkeypatch.setattr(module.os, "geteuid", lambda: 1000)


def run(line):
    command, *arguments = line.split()
    return run_tool("run_readonly", {"command": command, "arguments": arguments})


@pytest.mark.parametrize(
    ("line", "argv"),
    [
        ("lspci -nnk", "lspci -nnk"),
        ("lsblk -f /dev/nvme0n1", "lsblk -f /dev/nvme0n1"),
        ("wpctl status", "wpctl status"),
        ("pactl get-sink-mute @DEFAULT_SINK@", "pactl get-sink-mute @DEFAULT_SINK@"),
        ("bluetoothctl info CA:83:6E:49:8D:FC", "bluetoothctl info CA:83:6E:49:8D:FC"),
        ("rpm -qi gcc-c++", "rpm -qi gcc-c++"),
        ("dnf list --installed", "dnf -C list --installed"),
        ("dpkg -s libc6:amd64", "dpkg -s libc6:amd64"),
        ("flatpak info org.gimp.GIMP", "flatpak info org.gimp.GIMP"),
        ("flatpak list --app", "flatpak list --app"),
        ("systemctl status getty@tty1.service", "systemctl --no-pager status getty@tty1.service"),
        (
            "systemctl list-units --type=service --state=failed",
            "systemctl --no-pager list-units --type=service --state=failed",
        ),
        ("systemctl --user --failed list-units", "systemctl --no-pager --user --failed list-units"),
        ("journalctl", "journalctl --no-pager -n 100"),
        # The last -n counts, so the model can only ask for up to 200.
        (
            "journalctl -b -1 -u bluetooth -p err -n 200",
            "journalctl --no-pager -n 100 -b -1 -u bluetooth -p err -n 200",
        ),
        ("journalctl -k -b", "journalctl --no-pager -n 100 -k -b"),
        ("ip addr show wlp2s0", "ip addr show wlp2s0"),
        ("ss -tuln", "ss -tuln"),
        ("python3 --version", "python3 --version"),
        ("uptime", "uptime"),
        ("uname -r", "uname -r"),
    ],
)
def test_allowed_commands_build_the_right_arguments(commands, line, argv):
    commands.reply(stdout="output")
    result = run(line)
    assert not result.is_error
    assert result.text == f"## {line}\noutput"
    [(called, options)] = commands.calls
    assert called == argv.split()
    assert not options.get("shell")
    assert options["cwd"] == "/"


@pytest.mark.parametrize(
    "line",
    [
        # Not on the list at all
        "rm -rf /",
        "sudo systemctl status bluetooth",
        "pkexec uptime",
        "sh -c uptime",
        "env uptime",
        "cat /etc/shadow",
        "dmidecode",
        "/usr/bin/uptime",
        "../bin/uptime",
        # Listed commands that would change something
        "systemctl restart bluetooth",
        "systemctl stop bluetooth",
        "systemctl enable --now bluetooth",
        "systemctl edit bluetooth",
        "systemctl poweroff",
        "systemctl",
        "systemctl --root=/mnt status bluetooth",
        "systemctl -H root@example.com status bluetooth",
        "journalctl --vacuum-size=1M",
        "journalctl --rotate",
        "journalctl --flush",
        "dmesg -C",
        "dmesg -c",
        "dmesg --clear",
        "hostnamectl set-hostname evil",
        "hostnamectl hostname evil",
        "ip link set wlo1 down",
        "ip addr add 10.0.0.1/24 dev wlo1",
        "ip addr flush dev wlo1",
        "ip route del default",
        "ip netns exec x sh",
        "ip -batch /tmp/file",
        "nmcli radio wifi off",
        "nmcli connection delete home",
        "nmcli device disconnect wlo1",
        "resolvectl dns wlo1 10.0.0.1",
        "resolvectl flush-caches",
        "bluetoothctl power off",
        "bluetoothctl remove CA:83:6E:49:8D:FC",
        "pactl set-sink-mute @DEFAULT_SINK@ 1",
        "pactl load-module module-x",
        "pactl exit",
        "wpctl set-mute 50 1",
        "rpm -e bash",
        "rpm -i package.rpm",
        "rpm --eval %(id)",
        "rpm -qp https://example.com/x.rpm",
        "dnf install vlc",
        "dnf remove vlc",
        "dnf --installroot=/tmp list --installed",
        "dpkg -r bash",
        "dpkg -i package.deb",
        "apt install vlc",
        "apt -o Dir::Etc=/tmp list --installed",
        "apt-cache -c=/tmp/evil policy vlc",
        "flatpak run org.gimp.GIMP",
        # `info` doesn't know the options of `list`.
        "flatpak info --app org.gimp.GIMP",
        "flatpak uninstall org.gimp.GIMP",
        "python3 -c print(1)",
        "python3 script.py",
        "python3",
        "node -e 1",
        "npm install x",
        "git clone x",
        "git --exec-path=/tmp --version",
        "docker run x",
        "go run x",
        "java -jar x.jar",
        # Reads that could show secrets or other files
        "nmcli --show-secrets connection show home",
        "nmcli -s connection show home",
        "journalctl --file=/tmp/x",
        "journalctl -D /tmp",
        "lspci -i /etc/passwd",
        "lspci -F /etc/passwd",
        # Extra or malformed arguments
        "uptime --evil",
        # Only the version of the kernel, and not the name of the computer.
        "uname",
        "uname -a",
        "uname -n",
        "uname -r -n",
        "uname -rn",
        "ss -tulnK",
        "ss -K",
        "rpm -q bash --evil",
        "rpm -q --pipe=sh",
        "rpm -q -p",
        "journalctl -n 201",
        "journalctl -n 0",
        "journalctl -n all",
        "journalctl --lines=99999",
        "journalctl -n 10 -n 20",
        "journalctl -u",
        "journalctl -p loud",
        "systemctl status -bluetooth",
        "systemctl status a b",
        "bluetoothctl info everything",
        # Paths beyond what the entry allows
        "lsblk /etc/passwd",
        "lsblk /dev/../etc/passwd",
        "lsblk /dev/",
        "systemctl status /etc/passwd",
        "systemctl status ../../x",
    ],
)
def test_everything_else_is_refused(commands, line):
    result = run(line)
    assert result.is_error
    assert result.text.startswith("Refused: ")
    assert commands.calls == []


@pytest.mark.parametrize(
    "extra",
    [
        ["|", "sh"],
        [">", "/tmp/x"],
        [";", "reboot"],
        ["&&", "reboot"],
        ["&"],
        ["$(reboot)"],
        ["$HOME"],
        ["`reboot`"],
        ["blue*"],
        ["blue?"],
        ["{a,b}"],
        ["bluetooth;reboot"],
        ["bluetooth\n"],
        ["bluetooth reboot"],
        ["bluetooth\x00"],
        ["'bluetooth'"],
        [""],
        ["bluetooth", ""],
    ],
)
@pytest.mark.parametrize("start", [["status"], ["status", "bluetooth"]])
def test_shell_syntax_is_refused(commands, start, extra):
    result = run_tool("run_readonly", {"command": "systemctl", "arguments": [*start, *extra]})
    assert result.is_error
    assert commands.calls == []


@pytest.mark.parametrize(
    "arguments",
    [
        {"command": "systemctl", "arguments": "status bluetooth"},
        {"command": "systemctl", "arguments": ["status", 5]},
        {"command": "journalctl", "arguments": ["--user"] * 50},
        {"command": ["uptime"]},
        {"command": ""},
    ],
)
def test_malformed_requests_are_refused(commands, arguments):
    assert run_tool("run_readonly", arguments).is_error
    assert commands.calls == []


def test_refusals_say_what_is_allowed(commands):
    text = run("systemctl restart bluetooth").text
    assert "`systemctl restart bluetooth` is not on Tuxly's list" in text
    assert "systemctl status <unit>" in text
    assert "without a shell" in run("uptime | sh").text


def test_never_runs_as_root(commands, monkeypatch):
    monkeypatch.setattr(module.os, "geteuid", lambda: 0)
    result = run("uptime")
    assert result.is_error
    assert "as root" in result.text
    assert commands.calls == []


def test_output_is_capped_at_the_right_end(commands):
    commands.reply(stdout="START" + "x" * MAX_OUTPUT_CHARS * 2 + "END")
    packages, log = run("rpm -qa").text, run("journalctl").text
    assert len(packages) < MAX_OUTPUT_CHARS + 200
    assert "START" in packages and "END" not in packages
    assert "START" not in log and "END" in log


def test_timeouts(commands):
    commands.reply(error=subprocess.TimeoutExpired("any", 5))
    assert "no answer within 5 seconds" in run("bluetoothctl show").text
    assert commands.calls[0][1]["timeout"] == 5
    assert all(0 < command.timeout <= 30 for command in ALLOWLIST.values())


def test_secrets_are_hidden_even_at_the_cut(commands):
    secret = "ghp_" + "a1B2" * 9
    commands.reply(stdout=f"login with {secret}", stderr=f"password={secret}")
    text = run("journalctl").text
    assert "ghp_" not in text and "a1B2" not in text
    assert text.count(HIDDEN) == 2
    # The cut would fall in the middle of the secret.
    commands.reply(stdout=secret + "x " * (MAX_OUTPUT_CHARS // 2 - 10))
    assert "a1B2" not in run("journalctl").text


def test_only_developer_tools_use_the_users_path(commands, monkeypatch):
    monkeypatch.setenv("PATH", "/home/sam/node/bin:relative:.::/usr/bin")
    run("node --version")
    run("uptime")
    node, uptime = (options["env"]["PATH"] for _, options in commands.calls)
    assert node == f"/home/sam/node/bin:/usr/bin:{SEARCH_PATH}"
    assert uptime == SEARCH_PATH
    own = {name for name, command in ALLOWLIST.items() if command.user_path}
    # This one only prints a path, and runs nothing from the home folder.
    assert set(ALLOWLIST["which"].forms) == {"<program>"}
    for name in own - {"which"}:
        assert set(ALLOWLIST[name].forms) <= {"--version", "version"}
        assert not ALLOWLIST[name].options


@pytest.mark.parametrize("command", ALLOWLIST.values(), ids=lambda command: command.name)
def test_every_entry_is_described_and_strict(command):
    assert command.description.strip()
    assert command.forms
    assert command.usage() in TOOLS["run_readonly"].description
    for form in command.forms:
        # A value that fits every placeholder is not needed: these must fail on their own.
        assert not command.allows([*form.split(), "--evil"])
        assert not command.allows([*form.split(), ";"])


def test_no_value_can_be_an_option_or_shell_syntax():
    values = next(iter(ALLOWLIST.values())).values
    for name, pattern in values.items():
        for bad in ["", "-x", "--evil", "a b", "a;b", "a|b", "$(a)", "a*", "../x", "/etc/x", "a\n"]:
            assert not re.fullmatch(pattern, bad), (name, bad)


@pytest.mark.parametrize(
    "entry",
    [
        {"forms": [""]},
        {"description": "x"},
        {"description": "x", "forms": []},
        {"description": "x", "forms": ["<nothing>"]},
        {"description": "x", "forms": [""], "optoins": ["-v"]},
        {"description": "x", "forms": [""], "options": [""]},
    ],
)
def test_broken_entries_fail_when_loading(entry):
    with pytest.raises((KeyError, ValueError)):
        parse_allowlist(yaml.safe_dump({"values": {}, "commands": {"x": entry}}))


def test_the_user_sees_the_exact_command():
    def label(command, arguments):
        return tool_label("run_readonly", {"command": command, "arguments": arguments}).running

    assert label("systemctl", ["status", "bluetooth"]) == "running systemctl status bluetooth"
    uptime = tool_label("run_readonly", {"command": "uptime"})
    assert (uptime.running, uptime.finished) == ("running uptime", "ran uptime")
    refused = TOOLS["run_readonly"].progress
    # Nothing that was made up is shown, so it can't play tricks on the terminal.
    for command, arguments in [("rm", ["-rf"]), ("uptime", ["\x1b[2J"]), (["x"], 5), ("ip", None)]:
        assert label(command, arguments) == refused
    assert tool_label("run_readonly", {}).running == refused
    assert tool_label("services", {}).running == TOOLS["services"].progress


@pytest.mark.parametrize(
    "request_",
    [
        {"command": "rpm -q firefox"},
        {"command": "rpm", "arguments": ["-q", "firefox"]},
        {"command": "rpm -q", "arguments": ["firefox"]},
        {"command": "rpm -q firefox", "arguments": ["-q", "firefox"]},
        {"command": '["rpm", "-q", "firefox"]'},
    ],
)
def test_a_whole_command_as_the_name_is_the_same_command(commands, request_):
    commands.reply("rpm", stdout="firefox-146.0")
    assert "firefox-146.0" in run_tool("run_readonly", request_).text
    assert commands.calls[0][0] == ["rpm", "-q", "firefox"]
    assert TOOLS["run_readonly"].detail(request_).running == "running rpm -q firefox"


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /",
        "rpm -e firefox",
        "rpm -q firefox; reboot",
        "rpm -q firefox && reboot",
        "lspci | sh",
        "sudo lspci",
        "systemctl restart cups",
        "journalctl --vacuum-size=1",
        "rpm -q $(reboot)",
        "/bin/lspci",
        " ",
        '["rm", "-rf", "/"]',
        '["rpm", "-q", "firefox; reboot"]',
        '["rpm", ["-q"]]',
        '["rpm"',
        "[]",
        "[1]",
        pytest.param("[" * 60_000, id="nested"),
    ],
)
def test_a_whole_command_is_checked_like_any_other(commands, command):
    for arguments in ([], ["-nnk"]):
        request = {"command": command, "arguments": arguments}
        assert run_tool("run_readonly", request).is_error
        assert TOOLS["run_readonly"].detail(request) is None
    assert commands.calls == []
