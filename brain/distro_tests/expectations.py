"""Which commands can't fully work in a container, and why. Any other failure is a real one.

Nothing is skipped because of this list. Each command still runs, and must fail in exactly the way
described here. A wrong option gives another message, so it is still noticed. An entry that is no
longer needed fails the last test, so that it can't hide something later.
"""

import re
from dataclasses import dataclass

NOT_INSTALLED = "it is not installed"
NO_SUCH_PACKAGE = "tuxly-no-such-package"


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
    """`command` must match the start of the command, and `output` everything it printed.

    `on` is where this happens. `always` is False if it depends on the computer below the container.
    """

    command: str
    code: int | None
    output: str
    reason: str
    on: tuple[str, ...] = ("fedora", "ubuntu")
    always: bool = True


# The package tools of the other family of distributions, which Tuxly offers everywhere.
OTHER_FAMILY = {"fedora": {"dpkg", "apt", "apt-cache"}, "ubuntu": {"rpm", "dnf"}}

NO_SYSTEMD = "systemd is not the first process in a container"
NO_SESSION = "no one is logged in to a desktop, so there is no sound server"
NO_DESKTOP = "no one is logged in to a desktop"
NO_HARDWARE = "a container can't see this hardware"
# What dnf prints before and after its answer.
_DNF_LOADING = (
    r"(?:Updating and loading repositories:\n"
    r"(?: .* \d+% \|.*\n|Last metadata expiration check: .*\n)*"
    r"Repositories loaded\.\n)?"
)
# Every line has to be a known one, so that a warning or a problem in between is noticed.
_DNF_PLAN = (
    r"Package +Arch +Version +Repository +Size\n"
    r"(?:(?:Installing|Upgrading|Downgrading|Reinstalling|Removing)[a-z ]*:\n"
    r"(?: +(?:replacing )?\S+ +\w+ +\d+:\S+ +\S+ +[\d.]+ +[KMG]?i?B\n)+)+"
    r"\nTransaction Summary:\n(?: [A-Z][a-z]+: +\d+ packages?\n)+\n+"
    + _DNF_LOADING
    + r"(?:Total size of inbound packages is .*\n)?(?:After this operation, .*\n)?"
    r"Operation aborted by the user\."
)
_APT_PROGRESS = r"(?:NOTE: .*\n(?: {6}.*\n)+)?(?:(?:Reading|Building) .*\.\.\.\n)*\n*"
_UNREADABLE = r"(?:du|find): .*: (?:Permission denied|No such file or directory)"

EXPECTED = (
    Expected(
        r"systemctl|hostnamectl",
        1,
        r"System has not been booted with systemd as init system.*\nFailed to connect to system .*",
        NO_SYSTEMD,
    ),
    Expected(
        r"systemctl .*--user",
        1,
        r"Failed to connect to user scope bus via local transport.*",
        NO_SYSTEMD,
    ),
    Expected(
        r"systemctl .*list-unit-files",
        1,
        r"UNIT FILE\s+STATE\s+PRESET\s+0 unit files listed\.",
        "it ends with an error code when no unit has that state",
    ),
    Expected(
        r"journalctl .*--list-boots --user",
        1,
        r"No journal files were found\.\nNo boot found\.",
        "no one is logged in, so there is no log of a user's own programs",
    ),
    Expected(
        r"resolvectl status",
        1,
        r"Failed to (?:connect to service|get global data|get link data).*",
        "systemd-resolved needs systemd, and " + NO_SYSTEMD,
    ),
    Expected(r"wpctl status", 2, r"(?:.* mod\.rt .*\n)*Could not connect to PipeWire", NO_SESSION),
    Expected(
        r"pactl",
        1,
        r"Connection failure: Connection refused\npa_context_connect\(\) failed: "
        r"Connection refused",
        NO_SESSION,
    ),
    Expected(r"pw-dump", 255, r"can't connect: Host is down", NO_SESSION),
    Expected(r"gdctl show", 1, r"(?:Failed to retrieve current state: .*)?", NO_DESKTOP),
    Expected(
        r"bluetoothctl",
        None,
        r"it was stopped after \d+ seconds",
        "it waits for the Bluetooth service, which can't run here",
    ),
    Expected(r"rfkill list", 1, r"rfkill: cannot open /dev/rfkill: .*", NO_HARDWARE),
    Expected(
        r"lsusb$",
        1,
        r"(?:unable to initialize usb spec)?",
        "the computers that run CI have no USB, which lsusb reports as an error",
        always=False,
    ),
    Expected(
        r"lsblk(?: -f)? /dev/vda",
        32,
        r"lsblk: /dev/vda: (?:No such file or directory|not a block device)",
        NO_HARDWARE,
    ),
    Expected(
        r"dmesg",
        1,
        r"dmesg: read kernel buffer failed: Operation not permitted",
        "only root may read the kernel's messages, also outside a container",
    ),
    Expected(
        r"findmnt --json --list --nofsroot -t btrfs",
        1,
        r"",
        "it prints nothing when there is no Btrfs filesystem, as in a container",
        always=False,
    ),
    Expected(
        r"btrfs filesystem usage /",
        1,
        r"ERROR: not a btrfs filesystem: /",
        "the root of a container is not Btrfs",
    ),
    Expected(
        r"dnf needs-restarting --json",
        1,
        r"\[\s*\{[^{}]*\"reboot_required\":\s*true[^{}]*\}\s*\]",
        "it ends with an error code when a restart is needed, as after the setup of the container",
        always=False,
        on=("fedora",),
    ),
    Expected(
        r"flatpak info (?:--user )?[A-Za-z]+(?:\.[A-Za-z]+){2}$",
        1,
        r"error: [A-Za-z.]+/\S* not installed",
        "no apps are installed",
    ),
    Expected(
        r"(?:du|find) ",
        1,
        # What was found, all in one line, and then one line for each folder that can't be read.
        rf"(?:(?!du: |find: )[^\n]+\n)?{_UNREADABLE}(?:\n{_UNREADABLE})*",
        "an ordinary user can't read every folder, and not every folder exists",
    ),
    Expected(
        r"dnf --assumeno (?:install|remove|upgrade)(?: |$)",
        1,
        _DNF_PLAN,
        "--assumeno answers no, which dnf reports as an error",
        on=("fedora",),
    ),
    Expected(
        r"dnf --assumeno remove bash$",
        1,
        r"Failed to resolve the transaction:\n"
        r"Problem(?: \d+)?: .* following protected packages: .*(?:\n(?:Problem \d+: |  - ).*)*",
        "dnf refuses to remove what it needs itself",
        on=("fedora",),
    ),
    Expected(
        rf"dnf --assumeno install (?:--refresh )?{NO_SUCH_PACKAGE}$",
        1,
        rf"{_DNF_LOADING}Failed to resolve the transaction:\n"
        rf"No match for argument: {NO_SUCH_PACKAGE}\n"
        r"You can try to add to command line:\n  --skip-unavailable .*",
        "there is no such package",
        on=("fedora",),
    ),
    Expected(
        rf"apt-get --simulate install {NO_SUCH_PACKAGE}$",
        100,
        rf"{_APT_PROGRESS}E: Unable to locate package {NO_SUCH_PACKAGE}",
        "there is no such package",
        on=("ubuntu",),
    ),
    Expected(
        r"apt-cache --no-all-versions show discord ",
        100,
        r"E: No packages found",
        "the distribution doesn't have these apps, which Tuxly has to read as that",
        on=("ubuntu",),
    ),
    Expected(
        rf"rpm -q -- {NO_SUCH_PACKAGE}$",
        1,
        rf"package {NO_SUCH_PACKAGE} is not installed",
        "there is no such package",
        on=("fedora",),
    ),
    Expected(
        rf"rpm -q (?:--whatprovides )?--queryformat \S+ -- (?:{NO_SUCH_PACKAGE}|config\(bash\))$",
        1,
        rf"package (?:{NO_SUCH_PACKAGE}|config\(bash\)) is not installed|"
        rf"no package provides {NO_SUCH_PACKAGE}",
        "there is no package with this name",
        on=("fedora",),
    ),
    Expected(
        rf"dpkg-query -W -- {NO_SUCH_PACKAGE}$",
        1,
        rf"dpkg-query: no packages found matching {NO_SUCH_PACKAGE}",
        "there is no such package",
        on=("ubuntu",),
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


# Commands that change something never run here. Instead, each of their words must be in the help of
# the command, except for the names and addresses that they are given.
CHANGE_HELP = {
    ("git", "clone"): [["git", "clone", "-h"]],
    ("npm", "install"): [["npm", "install", "--help"]],
    ("cargo", "install"): [["cargo", "install", "--help"]],
    ("flatpak", "install"): [["flatpak", "install", "--help"]],
    ("flatpak", "uninstall"): [["flatpak", "uninstall", "--help"]],
    ("flatpak", "remote-add"): [["flatpak", "remote-add", "--help"]],
    ("flatpak", "remote-info"): [["flatpak", "remote-info", "--help"]],
    ("flatpak", "info"): [["flatpak", "info", "--help"]],
    ("flatpak", "update"): [["flatpak", "update", "--help"]],
    ("python3", "-m", "venv"): [["python3", "--help"], ["python3", "-m", "venv", "--help"]],
    ("python3", "-m", "pip"): [["python3", "--help"], ["python3", "-m", "pip", "--help"]]
    + [["python3", "-m", "pip", "install", "--help"]],
    ("dnf",): [["dnf", "--help"]],
    ("apt-get",): [["apt-get", "--help"]],
    ("systemctl",): [["systemctl", "--help"]],
    ("nmcli", "radio"): [["nmcli", "radio", "help"]],
    ("nmcli", "--wait"): [
        ["nmcli", "--help"],
        ["nmcli", "connection", "help"],
        ["nmcli", "device", "help"],
    ],
    ("rfkill",): [["rfkill", "--help"]],
    ("bluetoothctl",): [["bluetoothctl", "--help"]],
    ("wpctl",): [["wpctl", "--help"]],
    ("gdctl", "set"): [["gdctl", "--help"], ["gdctl", "set", "--help"]],
    ("update-grub",): [["update-grub", "--help"]],
    ("grub2-mkconfig",): [["grub2-mkconfig", "--help"]],
    ("smartctl",): [["smartctl", "--help"]],
}
# Words that the help leaves out, and how they are checked.
NOT_IN_HELP = {
    ("npm", "--prefix"): "test_npm_uses_the_folder_it_is_given",
    ("apt-get", "-y"): "test_apt_has_an_option_to_say_yes",
    # `man apt-get` has the second one, and real_changes.py runs both, also without internet.
    ("apt-get", "-o"): "real_changes.py",
    ("apt-get", "APT::Update::Error-Mode=any"): "real_changes.py",
    ("dnf", "--setopt=cacheonly=metadata"): "test_dnf_knows_where_its_lists_come_from",
    # The help has only the option without its value.
    ("smartctl", "--json=c"): "test_smartctl_knows_all_options",
    ("smartctl", "--quietmode=noserial"): "test_smartctl_knows_all_options",
    ("smartctl", "--nocheck=standby,3"): "test_smartctl_knows_all_options",
    ("smartctl", "--log=error"): "test_smartctl_knows_all_options",
    ("smartctl", "--log=selftest"): "test_smartctl_knows_all_options",
    ("npm", "--"): "not at all. By convention, no options come after it",
    ("rfkill", "wlan"): "test_rfkill_knows_the_kinds_of_radios",
    ("rfkill", "bluetooth"): "test_rfkill_knows_the_kinds_of_radios",
    ("bluetoothctl", "on"): "not at all. Its help only says that power sets the power",
    ("cargo", "--"): "not at all. By convention, no options come after it",
}


def expectation(ran: Ran, distribution: str) -> Expected | None:
    """The entry that explains this failure, if there is one."""
    for expected in EXPECTED:
        if (
            distribution in expected.on
            and ran.code == expected.code
            and re.match(expected.command, str(ran))
            and re.fullmatch(expected.output, ran.output)
        ):
            return expected
    return None


def why_expected(ran: Ran, distribution: str) -> str | None:
    """Why it is fine that this command failed, or None if it is not."""
    if ran.code is None and ran.output == NOT_INSTALLED:
        other = ran.argv[0] in OTHER_FAMILY[distribution]
        return "it belongs to the other family of distributions" if other else None
    expected = expectation(ran, distribution)
    return expected.reason if expected else None


def problem(ran: Ran, distribution: str) -> str | None:
    """Say what is wrong with how a command went, or return None if it is fine."""
    if ran.code == 0 or why_expected(ran, distribution):
        return None
    if ran.code is None and ran.output == NOT_INSTALLED:
        return f"`{ran}`: {NOT_INSTALLED}. Add its package to scripts/distro-tests.sh."
    how = "failed" if ran.code is None else f"exited with code {ran.code}"
    return f"`{ran}` {how}:\n{ran.output[-1500:]}"
