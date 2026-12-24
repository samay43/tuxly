"""Which commands can't fully work in a container, and why. Any other failure is a real one.

Nothing is skipped because of this list. Each command still runs, and must fail in exactly the way
described here. A wrong option gives another message, so it is still noticed.
"""

import re
from dataclasses import dataclass

NOT_INSTALLED = "it is not installed"


@dataclass(frozen=True)
class Ran:
    """How one command went. `code` is None if it could not start, or was stopped."""

    argv: tuple[str, ...]
    code: int | None
    output: str

    def __str__(self) -> str:
        return " ".join(self.argv)


@dataclass(frozen=True)
class Expected:
    """`command` must match the start of the command, and `output` everything it printed."""

    command: str
    output: str
    reason: str


# The package tools of the other family of distributions, which Tuxly offers everywhere.
OTHER_FAMILY = {"fedora": {"dpkg", "apt", "apt-cache"}, "ubuntu": {"rpm", "dnf"}}

NO_SYSTEMD = "systemd is not the first process in a container"
NO_SESSION = "no one is logged in to a desktop, so there is no sound server"
NO_HARDWARE = "a container can't see this hardware"
EXPECTED = (
    Expected(
        r"systemctl|hostnamectl",
        r"System has not been booted with systemd as init system.*\nFailed to connect to system .*",
        NO_SYSTEMD,
    ),
    Expected(
        r"systemctl .*--user",
        r"Failed to connect to user scope bus via local transport.*",
        NO_SYSTEMD,
    ),
    Expected(
        r"systemctl .*list-unit-files",
        r"UNIT FILE\s+STATE\s+PRESET\s+0 unit files listed\.",
        "it ends with an error code when no unit has that state",
    ),
    Expected(
        r"journalctl .*--list-boots --user",
        r"No journal files were found\.\nNo boot found\.",
        "no one is logged in, so there is no log of a user's own programs",
    ),
    Expected(
        r"resolvectl status",
        r"Failed to (?:connect to service|get global data|get link data).*",
        "systemd-resolved needs systemd, and " + NO_SYSTEMD,
    ),
    Expected(r"wpctl status", r"(?:.* mod\.rt .*\n)*Could not connect to PipeWire", NO_SESSION),
    Expected(
        r"pactl",
        r"Connection failure: Connection refused\npa_context_connect\(\) failed: "
        r"Connection refused",
        NO_SESSION,
    ),
    Expected(
        r"bluetoothctl",
        r"it was stopped after \d+ seconds",
        "it waits for the Bluetooth service, which can't run here",
    ),
    Expected(r"rfkill list", r"rfkill: cannot open /dev/rfkill: .*", NO_HARDWARE),
    Expected(
        r"lsusb$",
        r"(?:unable to initialize usb spec)?",
        "the computers that run CI have no USB, which lsusb reports as an error",
    ),
    Expected(
        r"lsblk(?: -f)? /dev/vda",
        r"lsblk: /dev/vda: (?:No such file or directory|not a block device)",
        NO_HARDWARE,
    ),
    Expected(
        r"dmesg",
        r"dmesg: read kernel buffer failed: Operation not permitted",
        "only root may read the kernel's messages, also outside a container",
    ),
    Expected(
        r"findmnt --json --list --nofsroot -t btrfs",
        r"",
        "it prints nothing when there is no Btrfs filesystem, as in a container",
    ),
    Expected(
        r"btrfs filesystem usage /",
        r"ERROR: not a btrfs filesystem: /",
        "the root of a container is not Btrfs",
    ),
    Expected(
        r"rpm -q --qf .* kernel-core",
        r"(?:package kernel[a-z-]* is not installed\n?)+",
        "a container uses the kernel of its host",
    ),
    Expected(
        r"dpkg-query -W -f .* linux-image-\*",
        r"(?:dpkg-query: no packages found matching linux-\S+\n?)+",
        "a container uses the kernel of its host",
    ),
    Expected(
        r"flatpak info (?:--user )?org\.example\.App",
        r"error: org\.example\.App/\S* not installed",
        "no apps are installed",
    ),
    Expected(
        r"(?:du|find) ",
        # What was found, and then one line for each folder that can't be read.
        r"[^\n]*(?:\n(?:du|find): .*: (?:Permission denied|No such file or directory))+|"
        r"(?:(?:du|find): .*: (?:Permission denied|No such file or directory)\n?)+",
        "an ordinary user can't read every folder, and not every folder exists",
    ),
    Expected(
        r"dnf --assumeno (?:install|remove) ",
        r"(?:.*\n)*Transaction Summary:\n(?:.*\n)*Operation aborted by the user\.",
        "--assumeno answers no, which dnf reports as an error",
    ),
    Expected(
        r"dnf --assumeno remove bash",
        r"Failed to resolve the transaction:\n(?:.*\n)*.*protected packages(?:.*\n?)*",
        "dnf refuses to remove what it needs itself",
    ),
    Expected(
        r"dnf --assumeno install tuxly-no-such-package",
        r"(?:.*\n)*No match for argument: tuxly-no-such-package(?:.*\n?)*",
        "there is no such package",
    ),
    Expected(
        r"apt-get --simulate install tuxly-no-such-package",
        r"(?:.*\n)*E: Unable to locate package tuxly-no-such-package",
        "there is no such package",
    ),
    Expected(
        r"rpm -q -- tuxly-no-such-package|dpkg-query -W -- tuxly-no-such-package",
        r"package tuxly-no-such-package is not installed|"
        r"dpkg-query: no packages found matching tuxly-no-such-package",
        "there is no such package",
    ),
)

# These connect to a service before they look at their arguments, and here there is none. So a
# wrong word would go unnoticed. Instead, the word must be in their help.
HELP = {
    "bluetoothctl": ["bluetoothctl", "--help"],
    "hostnamectl": ["hostnamectl", "--help"],
    "pactl": ["pactl", "--help"],
}
# Not in the help either, so nothing here can check these. Keep this list as short as possible.
UNCHECKED = {
    ("bluetoothctl", "Paired"),
    ("bluetoothctl", "Connected"),
}


def why_expected(ran: Ran, distribution: str) -> str | None:
    """Why it is fine that this command failed, or None if it is not."""
    if ran.output == NOT_INSTALLED:
        other = ran.argv[0] in OTHER_FAMILY[distribution]
        return "it belongs to the other family of distributions" if other else None
    for expected in EXPECTED:
        if re.match(expected.command, str(ran)) and re.fullmatch(expected.output, ran.output):
            return expected.reason
    return None


def problem(ran: Ran, distribution: str) -> str | None:
    """Say what is wrong with how a command went, or return None if it is fine."""
    if ran.code == 0 or why_expected(ran, distribution):
        return None
    if ran.output == NOT_INSTALLED:
        return f"`{ran}`: {NOT_INSTALLED}. Add its package to scripts/distro-tests.sh."
    how = "failed" if ran.code is None else f"exited with code {ran.code}"
    return f"`{ran}` {how}:\n{ran.output[-1500:]}"
