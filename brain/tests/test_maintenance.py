"""Updates and cleanup. No test runs a real command, and the trash is a temporary folder."""

import json
import os
import re
from pathlib import Path

import pytest
from kernel_cases import DNF_FILES, F44, F45, FEDORA_REST, NEW, U1, U2, U3, fedora, ubuntu
from test_helper_packages import (
    APT_UPGRADE,
    DNF_ROTATES,
    DNF_UPGRADE,
    KEEP_ALL,
    REMOVED,
    UPGRADE,
    table,
)

from tuxly_brain.tools import (
    ToolFailed,
    ToolRefused,
    activity_log,
    cleanup,
    kernels,
    maintenance,
    power,
    run_tool,
    space,
    system_packages,
    trash,
    updates,
)
from tuxly_brain.tools.base import NotConfirmed, NothingDone

WHY = "You asked for it."
GIB = 1024**3


class Computer:
    """What the made-up computer answers. `installed` is replaced once something was changed."""

    def __init__(self, commands, monkeypatch, tmp_path):
        self.commands, self.monkeypatch = commands, monkeypatch
        self.var = tmp_path / "var"
        self.running = F45
        self.use("dnf")
        monkeypatch.setattr(cleanup, "SYSTEM", self.var)
        for module in (cleanup, kernels, updates):
            monkeypatch.setattr(module, "running_kernel", lambda: self.running)
            monkeypatch.setattr(module, "boot_files", lambda release: DNF_FILES)
        self.new_kernels = []
        for module in (kernels, updates):
            monkeypatch.setattr(
                module, "check_boot_room", lambda count, running: self.new_kernels.append(count)
            )
        monkeypatch.setattr(power, "SUPPLIES", tmp_path / "power")
        monkeypatch.setattr(space, "WAITS", 1)
        monkeypatch.setattr(space.time, "sleep", lambda seconds: None)
        monkeypatch.setattr(updates, "REBOOT_FILE", tmp_path / "reboot-required")
        monkeypatch.setattr(updates, "REBOOT_WRITER", tmp_path / "notify-reboot-required")
        monkeypatch.setattr(updates, "APT_LISTS", tmp_path)

    def use(self, manager):
        for module in (cleanup, updates, system_packages):
            self.monkeypatch.setattr(module, "package_manager", lambda: manager)
        restart = [{"reboot_required": False, "packages": [], "documentation": ""}]
        self.commands.reply("dnf", "needs-restarting", stdout=json.dumps(restart))
        self.commands.reply("flatpak", stdout="")
        self.kernels(fedora(F44, F45) if manager == "dnf" else ubuntu(U1, U2, U3), manager)

    def kernels(self, output, manager="dnf"):
        query = kernels.KERNEL_QUERIES[manager]
        self.commands.reply(*query, stdout=output + (FEDORA_REST if manager == "dnf" else ""))

    def installed(self, packages):
        """The list before the change, and each one after that. The last one stays."""
        states = [packages] if isinstance(packages, dict) else [*packages]

        def look():
            state = states.pop(0) if len(states) > 1 else states[0]
            if isinstance(state, Exception):
                raise state
            return {name: set(versions) for name, versions in state.items()}

        for module in (cleanup, updates, system_packages):
            self.monkeypatch.setattr(module, "installed_packages", look)

    def helper_fails(self, error):
        def ask_helper(action, **fields):
            raise error

        for module in (cleanup, updates):
            self.monkeypatch.setattr(module, "ask_helper", ask_helper)

    def asked(self, *start):
        return [argv for argv, _ in self.commands.calls if tuple(argv[: len(start)]) == start]


@pytest.fixture
def computer(commands, monkeypatch, tmp_path, home):
    return Computer(commands, monkeypatch, tmp_path)


def plan(action):
    return maintenance.maintenance(action, WHY)


def versions(changes, sign):
    """What is installed if exactly the ones with this sign are there."""
    found = {}
    for change in changes:
        mark, name, version = change.split(" ")
        if mark == sign:
            found.setdefault(name, set()).add(version)
    return found


# Updates of the system

BEFORE, AFTER = versions(UPGRADE, "-"), versions(UPGRADE, "+")


def test_the_card_of_an_update_says_what_matters(computer, helper_requests):
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout=DNF_UPGRADE, code=1)
    computer.installed([BEFORE, AFTER])
    change = plan("update_system")
    assert change.command == f"dnf -y {KEEP_ALL} upgrade"
    # With the newest lists, as the helper does. It would refuse a plan from older ones.
    assert computer.asked("dnf", "--assumeno")[0] == [
        "dnf",
        "--assumeno",
        "upgrade",
        KEEP_ALL,
        "--refresh",
    ]
    assert change.needs_root and change.risk == "medium"
    # The whole plan, not a part of it.
    assert "ImageMagick" in change.details and "oldnet" in change.details
    for text in (
        f"a new kernel, {NEW}, which needs a restart",
        "The kernels that are installed now all stay",
        "oldnet is replaced by newnet.",
        "Closing Tuxly doesn't stop it",
    ):
        assert text in change.explanation
    assert "CHARGER" not in change.explanation
    assert helper_requests == []
    assert set(computer.new_kernels) == {1}
    result = change.make()
    [request] = helper_requests
    assert request["action"] == "upgrade_packages" and sorted(request["changes"]) == UPGRADE
    # The window cuts the start of a long result, and dnf prints a lot.
    end = "Checked: all 4 packages have the planned version. No restart is needed."
    assert result.endswith(end)


def test_an_update_without_removals_is_a_medium_risk(computer):
    computer.use("apt-get")
    simulated = APT_UPGRADE.partition("Remv")[0]
    computer.commands.reply("apt-get", "--simulate", stdout=simulated)
    computer.commands.reply("apt-cache", code=100)
    change = plan("update_system")
    assert computer.asked("apt-get") == [["apt-get", "--simulate", "upgrade", "--with-new-pkgs"]]
    assert change.command == "apt-get -y upgrade --with-new-pkgs"
    assert change.risk == "medium"
    assert "Config files that you have changed stay as they are" in change.explanation


def test_an_update_that_takes_a_needed_kernel_is_never_shown(computer):
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout=DNF_ROTATES, code=1)
    with pytest.raises(ToolRefused, match=f"would remove the kernel {F44}"):
        plan("update_system")


def _no_room(computer):
    def check_boot_room(count, running):
        if count:
            raise kernels.NoRoom("/boot has only 1 MiB free. Tuxly has the action old_kernels.")

    for module in (kernels, updates):
        computer.monkeypatch.setattr(module, "check_boot_room", check_boot_room)


def test_a_full_boot_does_not_end_all_updates(computer, helper_requests):
    _no_room(computer)
    without = "".join(line for line in DNF_UPGRADE.splitlines(True) if "7.3.10-300" not in line)
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout=DNF_UPGRADE, code=1)
    computer.commands.reply(
        "dnf", "--assumeno", "upgrade", KEEP_ALL, "--exclude=kernel*", stdout=without, code=1
    )
    change = plan("update_system")
    assert f"The new kernel {NEW} is LEFT OUT, because /boot has no room" in change.explanation
    assert "kernel-core" not in change.details
    assert change.command == f"dnf -y {KEEP_ALL} '--exclude=kernel*' upgrade"
    assert "is LEFT OUT" in run_tool("maintenance_check", {"area": "updates"}).text
    computer.installed([{}, versions([each for each in UPGRADE if NEW not in each], "+")])
    change.make()
    [request] = helper_requests
    assert request["without_kernel"] is True and NEW not in str(request["changes"])
    # Nothing else is left.
    computer.commands.reply(
        "dnf", "--assumeno", "upgrade", KEEP_ALL, "--exclude=kernel*", stdout="Nothing to do.\n"
    )
    with pytest.raises(ToolFailed, match="only update is the new kernel.*no room"):
        plan("update_system")
    # With an old one that can go, that is the better way.
    computer.running = NEW
    computer.kernels(fedora(F44, F45, NEW))
    with pytest.raises(ToolRefused, match="old_kernels"):
        plan("update_system")


def test_no_restart_is_suggested_with_an_incomplete_kernel(computer, monkeypatch):
    computer.kernels(fedora(F44, F45, NEW))
    assert "A restart is needed before the new kernel is used" in updates.restart_note()
    for module in (kernels, updates):
        monkeypatch.setattr(
            module, "boot_files", lambda release: set() if release == NEW else DNF_FILES
        )
    _dnf_says(computer, True, ["glibc"])
    note = updates.restart_note()
    assert note.startswith(f"DON'T RESTART YET. The new kernel {NEW} is incomplete")
    assert "RESTART IS NEEDED" not in note


def test_a_failure_in_the_middle_says_what_was_done(computer):
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout=DNF_UPGRADE, code=1)
    half = {**BEFORE, "ImageMagick": AFTER["ImageMagick"]}
    computer.installed([BEFORE, half])
    computer.helper_fails(ToolFailed("dnf ended with code 1."))
    with pytest.raises(ToolFailed) as error:
        plan("update_system").make()
    text = str(error.value)
    assert "dnf ended with code 1." in text
    assert "Of 4 planned packages, 1 are there now" in text
    assert "3 are NOT: kernel, kernel-core, newnet" in text
    assert "not removed yet: oldnet" in text and "only partly updated" in text
    # Nothing at all was done.
    computer.installed(BEFORE)
    with pytest.raises(ToolFailed, match="the same as before"):
        plan("update_system").make()
    # It can't be looked at.
    computer.installed([BEFORE, ToolFailed("the database is locked.")])
    with pytest.raises(ToolFailed, match="NOT KNOWN how much.*locked"):
        plan("update_system").make()


def test_no_error_is_not_enough(computer, helper_requests):
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout=DNF_UPGRADE, code=1)
    computer.installed(BEFORE)
    with pytest.raises(NotConfirmed, match="dnf reported no error, but"):
        plan("update_system").make()
    effect = maintenance.TOOL.effect(action="update_system")
    with pytest.raises(NotConfirmed):
        effect.check("")
    assert effect.undo_now(None) == ""


def test_nothing_to_update(computer):
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout="Nothing to do.\n", code=0)
    with pytest.raises(ToolFailed, match="no updates"):
        plan("update_system")
    # Not the same as an answer that failed.
    computer.commands.reply("dnf", "--assumeno", "upgrade", stderr="No network", code=1)
    with pytest.raises(ToolFailed, match="No network"):
        plan("update_system")
    assert "Not known." in run_tool("maintenance_check", {"area": "updates"}).text


# As apt-get prints them on Ubuntu. A long list goes on in the next line.
APT_WAITS = """\
Calculating upgrade...
The following upgrades have been deferred due to phasing:
  gnome-shell gnome-shell-common
  mutter
The following packages have been kept back:
  libssl3t64 openssl
"""
# As dnf5 prints them on Fedora 45, with glibc-common left out on purpose.
DNF_SKIPS = """\
Package Arch   Version     Repository      Size
Skipping packages with broken dependencies:
 glibc  x86_64 0:2.44-3.fc45 updates    6.6 MiB

Nothing to do.
"""
# A source that may be missing, and doesn't answer. dnf ends without an error then.
DNF_NO_ANSWER = """\
Updating and loading repositories:
 Fedora 45 - x86_64                     100% | 120.0 KiB/s |  30.0 KiB |  00m00s
 RPM Fusion for Fedora 45 - Free        ???% |   0.0   B/s |  -1.0   B |  ?     \n
>>> Curl error (7): Could not connect to server for https://mirrors.rpmfusion.org/metalink
Repositories loaded.
"""


@pytest.mark.parametrize(
    ("manager", "out", "err", "texts"),
    [
        (
            "apt-get",
            f"{APT_WAITS}0 upgraded, 0 newly installed, 0 to remove and 5 not upgraded.\n",
            "",
            [
                "3 waiting: gnome-shell, gnome-shell-common, mutter (the distribution gives them",
                "2 waiting: libssl3t64, openssl (apt keeps them back",
                "That is normal",
            ],
        ),
        ("dnf", DNF_SKIPS, "", ["1 waiting: glibc (dnf skips them", "That is normal"]),
        (
            "dnf",
            "Nothing to do.\n",
            DNF_NO_ANSWER,
            ["NOT KNOWN whether there are more: no answer from RPM Fusion for Fedora 45 - Free."],
        ),
    ],
)
def test_no_updates_is_only_said_if_none_wait(computer, manager, out, err, texts):
    computer.use(manager)
    computer.commands.reply(manager, stdout=out, stderr=err)
    with pytest.raises(ToolFailed, match="no updates .* that can be installed now") as error:
        plan("update_system")
    listed = run_tool("maintenance_check", {"area": "updates"}).text
    for text in texts:
        assert text in str(error.value) and text in listed


def test_the_card_says_which_updates_wait(computer):
    computer.use("apt-get")
    simulated = APT_UPGRADE.partition("Remv")[0].partition("\n")[2]
    warning = "W: Something that Tuxly doesn't know.\n"
    computer.commands.reply("apt-get", "--simulate", stdout=APT_WAITS + warning + simulated)
    computer.commands.reply("apt-cache", code=100)
    change = plan("update_system")
    assert "3 waiting: gnome-shell" in change.explanation
    assert "size of the download NOT KNOWN" in change.explanation
    lines = change.details.splitlines()
    assert "  mutter" in lines and "  openssl" in lines and f"  {warning.strip()}" in lines
    assert "  libc6 2.43-2ubuntu1 -> 2.43-2ubuntu1.1" in "\n".join(lines)
    assert "2 waiting: libssl3t64" in run_tool("maintenance_check", {"area": "updates"}).text


# From a real plan of dnf5 on Fedora 45, but shorter.
DNF_RENAMED = """\
Package                Arch   Version             Repository     Size
Upgrading:
 7zip                  x86_64 0:26.07-1.fc45      updates     3.3 MiB
   replacing 7zip      x86_64 0:26.06-1.fc45      updates     3.3 MiB
 mesa-libGL            i686   0:26.2-1.fc45       rpmfusion-free-updates 1 MiB
   replacing mesa-libGL i686  0:26.1-1.fc45       updates       1 MiB
Installing dependencies:
 thrift0.25            x86_64 0:0.25.0-3.fc45     updates     5.6 MiB
   replacing thrift    x86_64 0:0.24.0-1.fc45     fedora      5.5 MiB

Transaction Summary:
 Installing:         1 package
"""
SIZES = "Total size of inbound packages is 675 MiB. Need to download 675 MiB.\n"


def test_a_package_with_a_new_name_is_not_a_removal(computer, monkeypatch):
    monkeypatch.setattr(system_packages, "_release", lambda: {"ID": "fedora", "NAME": "Fedora"})
    computer.commands.reply(
        "dnf", "--assumeno", "upgrade", stdout=DNF_RENAMED, stderr=SIZES, code=1
    )
    change = plan("update_system")
    assert change.risk == "medium" and "REMOVES" not in change.explanation
    assert "thrift is replaced by thrift0.25." in change.explanation
    # At the start, before anything long.
    assert change.explanation.startswith(
        "Installs updates for the system: 3 packages, 675 MiB to download."
    )
    assert change.details.splitlines() == [
        "Replaced by another package:",
        "  thrift 0.24.0-1.fc45 -> thrift0.25",
        "New packages:",
        "  thrift0.25 0.25.0-3.fc45",
        "Updates:",
        "  7zip 26.06-1.fc45 -> 26.07-1.fc45",
        '  mesa-libGL 26.1-1.fc45.i686 -> 26.2-1.fc45.i686, from "rpmfusion-free-updates"',
    ]
    # Really gone, without anything in its place.
    gone = DNF_RENAMED.replace(
        "\nTransaction", "Removing:\n player x86_64 0:1-1.fc45 fedora 1 MiB\n\nTransaction"
    )
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout=gone, code=1)
    change = plan("update_system")
    assert change.risk == "high" and "REMOVES something else: player." in change.explanation
    assert change.details.splitlines()[:2] == ["REMOVED:", "  player 1-1.fc45"]
    # Something that the system needs is a different matter, whatever takes its place.
    needed = DNF_RENAMED.replace("replacing thrift ", "replacing sudo ")
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout=needed, code=1)
    change = plan("update_system")
    assert change.risk == "high" and "REMOVES something else: sudo" in change.explanation


def test_no_internet_is_one_sentence(computer):
    """dnf repeats the same line for each try, which would fill all that the model may read."""
    curl = "Curl error (7): Could not connect to server for https://mirrors.fedoraproject.org/x"
    last = f'Failed to download metadata (metalink: "x") for repository "updates": {curl}'
    errors = f">>> {curl}\n" * 60 + last
    computer.commands.reply("dnf", "--assumeno", "upgrade", stderr=errors, code=1)
    computer.commands.reply("dnf", "needs-restarting", stderr=errors, code=1)
    with pytest.raises(ToolFailed) as error:
        plan("update_system")
    for text in (str(error.value), updates.restart_note()):
        assert "can't be downloaded. Is there an internet connection? Failed to" in text
        assert len(text) < 500
    _flatpak(computer)
    offline = (
        "error: Unable to load summary from remote flathub: While fetching "
        "https://dl.flathub.org/repo/summary.idx: [7] Could not connect to server"
    )
    computer.commands.reply("flatpak", "remote-ls", stderr=offline, code=1)
    with pytest.raises(ToolFailed, match="Is there an internet connection"):
        plan("update_flatpaks")


def test_an_update_whose_kernels_are_not_known_was_still_made(computer):
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout=DNF_UPGRADE, code=1)
    computer.installed([BEFORE, AFTER])
    computer.helper_fails(ToolFailed("NOT KNOWN whether the kernels are complete."))
    with pytest.raises(ToolFailed) as error:
        plan("update_system").make()
    assert not isinstance(error.value, NothingDone)
    text = str(error.value)
    assert text.startswith("NOT KNOWN") and "All 4 planned packages are there now" in text
    # Nor does the list of updates advise it then.
    _dnf_says(computer, True, ["glibc"])
    computer.commands.reply("rpm", "-qa", stderr="error: database is locked", code=1)
    note = updates.restart_note()
    assert "NOT KNOWN whether the installed kernels are complete" in note and "NEEDED" not in note


def test_the_charger(computer, tmp_path):
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout=DNF_UPGRADE, code=1)

    def supply(name, **files):
        (tmp_path / "power" / name).mkdir(parents=True, exist_ok=True)
        for file, text in files.items():
            (tmp_path / "power" / name / file).write_text(f"{text}\n")

    supply("mouse", type="Battery", scope="Device", status="Discharging", capacity=3)
    assert "CHARGER" not in plan("update_system").explanation
    supply("AC", type="Mains", online=0)
    supply("BAT0", type="Battery", status="Discharging", capacity=41)
    assert plan("update_system").explanation.startswith("THE CHARGER IS NOT CONNECTED (41%)")
    supply("AC", type="Mains", online=1)
    assert "CHARGER" not in plan("update_system").explanation


def test_only_apt_needs_new_lists(computer, helper_requests):
    with pytest.raises(ToolRefused, match="only apt"):
        plan("refresh_updates")
    computer.use("apt-get")
    change = plan("refresh_updates")
    assert (change.command, change.risk, change.needs_root) == ("apt-get update", "low", True)
    change.make()
    assert helper_requests == [{"action": "refresh_packages"}]


# Restart


def _dnf_says(computer, needed, packages=()):
    answer = [{"reboot_required": needed, "packages": [*packages], "documentation": "https://x"}]
    computer.commands.reply(
        "dnf", "needs-restarting", stdout=json.dumps(answer), code=int(needed is True)
    )


def test_a_restart_is_what_the_distribution_says(computer, tmp_path):
    assert updates.restart_note() == "No restart is needed."
    _dnf_says(computer, True, ["glibc", "systemd", "x; rm -rf"])
    note = updates.restart_note()
    assert note.startswith("A RESTART IS NEEDED") and "because of glibc, systemd." in note
    assert "The person decides when" in note and "rm" not in note
    for answer in ("", "[]", "{}", '[{"reboot_required": "no"}]', "[1]"):
        computer.commands.reply("dnf", "needs-restarting", stdout=answer, stderr="broken", code=1)
        assert "NOT KNOWN" in updates.restart_note()


def test_a_restart_with_apt(computer, tmp_path):
    computer.use("apt-get")
    computer.running = U3
    # Debian has nothing that keeps track of it, so no file doesn't mean no.
    assert "NOT KNOWN" in updates.restart_note()
    updates.REBOOT_WRITER.touch()
    assert updates.restart_note() == "No restart is needed."
    updates.REBOOT_FILE.touch()
    Path(f"{updates.REBOOT_FILE}.pkgs").write_text("linux-base\nlibc6\nlibc6\n")
    assert "because of libc6, linux-base." in updates.restart_note()


def test_a_newer_kernel_needs_a_restart_whatever_apt_says(computer):
    computer.use("apt-get")
    updates.REBOOT_WRITER.touch()
    computer.running = U1
    note = updates.restart_note()
    assert "A restart is needed" in note and U3 in note and U1 in note


def test_the_list_of_updates_is_short_and_starts_with_the_restart(computer):
    rows = "".join(f" p{n} x86_64 0:2-1.fc45 updates 1 MiB\n" for n in range(300))
    output = f"Upgrading:\n{rows}\nTransaction Summary:\n"
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout=output, code=1)
    _dnf_says(computer, True, ["glibc"])
    text = run_tool("maintenance_check", {"area": "updates"}).text
    assert text.index("A RESTART IS NEEDED") < text.index("300 packages: p0, p1,")
    assert "and 240 more" in text and "p299" not in text
    assert "new release of the distribution is not something" in text


# Flatpak. The output is from Fedora 45, where the sizes have a no-break space, and an empty last
# column is missing. Only `remote-ls` puts the kind in front.

RAIDER = "com.github.ADBeveridge.Raider/x86_64/stable"
PLATFORM = "org.gnome.Platform/x86_64/50"
OLD, FRESH = "b262ff5fff4b", "c" * 64
METADATA = f"""\
[Application]
name=com.github.ADBeveridge.Raider
runtime={PLATFORM}
command=raider

[Context]
shared=ipc;
sockets=x11;wayland;fallback-x11;

[Extension com.github.ADBeveridge.Raider.Locale]
directory=share/runtime/locale
"""


def _flatpak(computer, active=OLD, new=METADATA, end=""):
    reply = computer.commands.reply
    reply("flatpak", stdout="")
    reply(
        "flatpak", "list", "--system", "--columns=ref,active",
        stdout=f"{RAIDER}\t{active}\n{PLATFORM}\t{OLD}\n",
    )  # fmt: skip
    reply("flatpak", "list", "--system", "--app", stdout=f"{RAIDER}\n")
    rows = "" if active != OLD else f"app/{RAIDER}\tflathub\t{FRESH}\t247.8\xa0kB{end}\n"
    # A new one, which isn't an update. Its text has line breaks, as that of a real one.
    rows += (
        f"app/org.example.New/x86_64/stable\tflathub\t{FRESH}\t1.0\xa0GB\teol=It ends.\n\nBye.\n"
    )
    reply("flatpak", "remote-ls", "--system", "--updates", stdout=rows)
    reply("flatpak", "info", "--system", "--show-metadata", RAIDER, stdout=METADATA)
    reply("flatpak", "remote-info", "--system", "--show-metadata", "flathub", RAIDER, stdout=new)


def test_only_installed_flatpaks_are_updated(computer):
    _flatpak(computer)
    change = plan("update_flatpaks")
    assert change.command == f"flatpak update --system --noninteractive {RAIDER}"
    assert change.risk == "low" and change.needs_root
    assert "SOMETHING NEW" not in change.explanation
    assert "for all users" in change.explanation
    assert change.details == f"{RAIDER}  for all users, from flathub, up to 247.8 kB"
    # Flatpak reports no error, but nothing was updated.
    with pytest.raises(NotConfirmed, match="0 of 1 were updated. NOT updated"):
        change.make()
    assert computer.asked("flatpak", "update") == [
        ["flatpak", "update", "--system", "--noninteractive", RAIDER]
    ]


def test_an_update_of_a_flatpak_is_checked(computer, monkeypatch):
    _flatpak(computer)
    change = plan("update_flatpaks")
    real = updates.run_command

    def run(argv, *rest, **options):
        if argv[1] == "update":
            _flatpak(computer, active=FRESH[:12])
        return real(argv, *rest, **options)

    monkeypatch.setattr(updates, "run_command", run)
    assert change.make() == "Checked: all 1 have the new version."
    # The log keeps the names, because this can't be undone.
    assert change.log_details and RAIDER in change.details
    # It isn't the package manager, which nothing stops.
    assert "closing it can end this halfway" in change.explanation
    assert "stopped after 1 hour" in change.explanation


# As Flathub has it for org.gnome.Manuals. The text itself can have commas.
RENAMED = "\teol=Renamed, sorry.,eol-rebase=app/org.example.Raider/x86_64/stable"


def test_an_app_that_would_be_replaced_is_left_out(computer):
    _flatpak(computer, end=RENAMED)
    by_hand = f"By hand: flatpak update --system {RAIDER}"
    with pytest.raises(ToolFailed, match="install org.example.Raider/x86_64/stable") as error:
        plan("update_flatpaks")
    assert by_hand in str(error.value)
    assert by_hand in run_tool("maintenance_check", {"area": "updates"}).text
    # Also with another one, whose update is fine.
    more = f"runtime/{PLATFORM}\tflathub\t{FRESH}\t1\xa0MB\n"
    computer.commands.reply(
        "flatpak", "remote-ls", "--system", "--updates",
        stdout=f"app/{RAIDER}\tflathub\t{FRESH}\t1\xa0MB{RENAMED}\n{more}",
    )  # fmt: skip
    change = plan("update_flatpaks")
    assert change.command == f"flatpak update --system --noninteractive {PLATFORM}"
    assert "LEFT OUT: 1, for example because another app" in change.explanation
    assert by_hand in change.details
    # Without the option, Flatpak doesn't show the end at all.
    assert computer.asked("flatpak", "remote-ls")[0][2:5] == ["--system", "--updates", "--all"]


@pytest.mark.parametrize(
    "end",
    [
        "\teol-rebase=app/$(id)",
        "\teol-rebase=",
        "\teol=It ends.",
        "\teol=A tab\tin it.",
        # The text looks like another entry, so that the replacement isn't seen with this one.
        f"\teol=x\nruntime/x.y.z/x86_64/1\tflathub\t{FRESH}\t1\teol-rebase=app/a.b.c/x86_64/1",
    ],
)
def test_an_unclear_replacement_is_left_out_too(computer, end):
    _flatpak(computer, end=end)
    with pytest.raises(ToolFailed, match="NOT updated here") as error:
        plan("update_flatpaks")
    assert "$(id)" not in str(error.value) and "isn't certain" in str(error.value)


# A real one of Flathub, with more parts than Tuxly expects in a name.
LONG = "org.gnome.gitlab.somas.Apostrophe.Plugin.TexLive.Sources/x86_64/stable"


def test_one_name_that_can_not_be_read_does_not_block_the_others(computer):
    _flatpak(computer)
    installed = f"{RAIDER}\t{OLD}\n{PLATFORM}\t{OLD}\n{LONG}\t{OLD}\n"
    rows = f"runtime/{LONG}\tflathub\t{FRESH}\t6\xa0GB\napp/{RAIDER}\tflathub\t{FRESH}\t1\xa0kB\n"
    reply = computer.commands.reply
    reply("flatpak", "list", "--system", "--columns=ref,active", stdout=installed)
    reply("flatpak", "remote-ls", "--system", "--updates", stdout=rows)
    change = plan("update_flatpaks")
    assert change.command == f"flatpak update --system --noninteractive {RAIDER}"
    assert f"NOT updated here: {LONG}. Tuxly can't read its name." in change.details
    # Nor does it keep the unused runtimes from being removed.
    _runtimes(computer, (LONG, "", "6.3\xa0GB"))
    assert plan("flatpak_runtimes").command.split()[-2:] == [UNUSED, SDK]


def test_an_app_that_was_replaced_after_all_is_noticed(computer, monkeypatch):
    _flatpak(computer)
    change = plan("update_flatpaks")
    real = updates.run_command

    def run(argv, *rest, **options):
        if argv[1] == "update":
            _flatpak(computer, active=FRESH[:12])
            computer.commands.reply(
                "flatpak", "list", "--system", "--app", stdout="org.example.Raider/x86_64/stable\n"
            )
        return real(argv, *rest, **options)

    monkeypatch.setattr(updates, "run_command", run)
    with pytest.raises(NotConfirmed) as error:
        change.make()
    assert f"NOT ON THE CARD: these apps are gone now: {RAIDER}." in str(error.value)
    assert "these apps are new: org.example.Raider/x86_64/stable." in str(error.value)


@pytest.mark.parametrize(
    ("before", "after", "shown"),
    [
        # Kinds of permissions that came later.
        ("", "\n[USB Devices]\nenumerable-devices=all\n", "USB Devices: enumerable-devices=all"),
        ("", "\n[Policy Tuxly]\nx=y;\n", "Policy Tuxly: x=y"),
        # A limit that ends.
        (
            "\n[Context]\nfilesystems=host;!~/.ssh;\n",
            "\n[Context]\nfilesystems=host;\n",
            "=!~/.ssh",
        ),
        ("\n[System Bus Policy]\na.b.c=none\n", "", "System Bus Policy: a.b.c=none"),
        # Not one of them.
        ("", "\n[Context]\nfilesystems=!~/.ssh;\n", None),
        ("", "\n[Extension a.b.c]\ndirectory=x\n\n[Build]\nbuilt-extensions=x\n", None),
    ],
)
def test_every_kind_of_permission_counts(computer, before, after, shown):
    _flatpak(computer, new=METADATA + after)
    computer.commands.reply(
        "flatpak", "info", "--system", "--show-metadata", RAIDER, stdout=METADATA + before
    )
    details = plan("update_flatpaks").details
    if shown is None:
        assert "NEW" not in details
    else:
        assert "NEW PERMISSIONS" in details.splitlines()[0] and shown in details.splitlines()[0]


def test_what_a_flatpak_newly_wants_is_on_the_card(computer):
    wants = METADATA.replace("shared=ipc;", "shared=ipc;network;\nfilesystems=home;")
    _flatpak(computer, new=wants.replace("Platform/x86_64/50", "Platform/x86_64/51"))
    change = plan("update_flatpaks")
    assert change.risk == "medium" and "SOMETHING NEW" in change.explanation
    first, second, *_ = change.details.splitlines()
    assert first.endswith("NEW PERMISSIONS: Context: filesystems=home; Context: shared=network")
    assert second.endswith("NEW RUNTIME, which is installed too: org.gnome.Platform/x86_64/51")
    _flatpak(computer, new="")
    assert "NOT KNOWN whether it wants new permissions" in plan("update_flatpaks").details
    # An app that can't be read is not a runtime, which can't ask for anything.
    _flatpak(computer)
    computer.commands.reply("flatpak", "info", stderr="error: broken", code=1)
    assert "NOT KNOWN whether it wants new permissions" in plan("update_flatpaks").details


def test_other_updates_than_shown_are_not_installed(computer):
    _flatpak(computer)
    change = plan("update_flatpaks")
    computer.commands.reply(
        "flatpak", "remote-ls", "--system", "--updates",
        stdout=f"app/{RAIDER}\tflathub\t{'d' * 64}\t247.8\xa0kB\n",
    )  # fmt: skip
    with pytest.raises(NothingDone, match="not the same as shown"):
        change.make()
    assert computer.asked("flatpak", "update") == []


@pytest.mark.parametrize(
    "row",
    [
        "app/a.b.c/x/y\tflathub\t$(id)\t1",
        "app/a.b.c/x/y",
        "a.b.c/x/y\tflathub\tabcdef12\t1",
    ],
)
def test_an_unclear_answer_of_flatpak_updates_nothing(computer, row):
    _flatpak(computer)
    computer.commands.reply("flatpak", "remote-ls", "--system", "--updates", stdout=f"{row}\n")
    with pytest.raises(ToolFailed, match="not clear"):
        plan("update_flatpaks")


SDK = "org.gnome.Sdk/x86_64/50"
UNUSED = "org.gnome.Platform/x86_64/47"


def _runtimes(computer, *more, pins="", gone=()):
    rows = [
        (RAIDER, PLATFORM, "247.8\xa0kB"),
        (PLATFORM, "", "1.1\xa0GB"),
        (UNUSED, "", "1.0\xa0GB"),
        (SDK, "", "2.0\xa0GB"),
        ("org.gnome.Platform.Locale/x86_64/47", "", "300\xa0MB"),
        ("org.freedesktop.Platform.GL.nvidia-620-85-02/x86_64/1.4", "", "1.0\xa0GB"),
        *more,
    ]
    rows = [row for row in rows if row[0] not in gone]
    listed = "".join("\t".join(row) + "\n" for row in rows)
    reply = computer.commands.reply
    reply("flatpak", "list", "--system", "--columns=ref,runtime,size", stdout=listed)
    active = "".join(f"{row[0]}\t{OLD}\n" for row in rows)
    reply("flatpak", "list", "--system", "--columns=ref,active", stdout=active)
    reply("flatpak", "pin", "--system", stdout=pins)


def test_only_unused_runtimes_are_removed_by_their_exact_name(computer):
    # Runtimes that someone installed on purpose are pinned.
    _runtimes(computer, pins="runtime/org.gnome.Sdk/x86_64/50\n")
    change = plan("flatpak_runtimes")
    command = ["flatpak", "uninstall", "--system", "--noninteractive", "--runtime", UNUSED]
    assert change.command == " ".join(command)
    assert change.details.strip() == f"1.0 GB  {UNUSED}, for all users"
    # Nobody can see the apps that others have in their home folder.
    assert "none of the apps for all users or for you uses" in change.explanation
    with pytest.raises(NotConfirmed, match="0 of 1 were removed. STILL THERE"):
        change.make()
    assert computer.asked("flatpak", "uninstall") == [command]


def test_runtimes_that_are_needed_now_are_not_removed(computer):
    _runtimes(computer)
    change = plan("flatpak_runtimes")
    assert UNUSED in change.details and SDK in change.details
    # An app of the user started to need it while they were deciding.
    computer.commands.reply(
        "flatpak", "list", "--user", "--columns=ref,runtime,size",
        stdout=f"org.example.App/x86_64/stable\t{UNUSED}\t1\xa0MB\n",
    )  # fmt: skip
    with pytest.raises(NothingDone, match="Other runtimes are unused"):
        change.make()
    assert computer.asked("flatpak", "uninstall") == []


def test_runtimes_are_not_called_unused_without_a_full_list(computer):
    _runtimes(computer)
    computer.commands.reply("flatpak", "list", "--user", stderr="error: broken", code=1)
    with pytest.raises(ToolFailed, match="can't be listed"):
        plan("flatpak_runtimes")
    computer.commands.reply("flatpak", "list", "--user", stdout="")
    computer.commands.reply("flatpak", "pin", "--system", stderr="error: broken", code=1)
    with pytest.raises(ToolFailed, match="can't be listed"):
        plan("flatpak_runtimes")


@pytest.mark.parametrize(
    ("pattern", "pinned"),
    [
        ("runtime/org.gnome.Sdk/x86_64/50", True), ("org.gnome.Sdk", True),
        ("org.gnome.Sdk//50", True), ("runtime/org.gnome.*", True), ("org.gnome.Sdk//49", False),
        ("org.gnome.Sdk/aarch64", False), ("org.gnome.Platform", False),
    ],
)  # fmt: skip
def test_patterns_of_pinned_runtimes(pattern, pinned):
    """The examples in `man flatpak-pin`."""
    assert cleanup._is_pinned(SDK, [pattern]) is pinned


# Old kernels


def test_old_kernels_are_shown_by_name(computer, helper_requests):
    computer.running = NEW
    computer.kernels(fedora(F44, F45, NEW))
    computer.commands.reply("dnf", "--assumeno", "remove", stdout=table(REMOVED), code=1)
    computer.installed(versions(REMOVED, "+"))
    change = plan("old_kernels")
    assert change.command.startswith("dnf -y remove --no-autoremove kernel-7.3.4")
    assert change.risk == "medium" and change.needs_root
    assert f"Removes the old kernel {F44}." in change.explanation
    assert f"These STAY: {NEW}, which is running, and {F45}" in change.explanation
    # A driver that was built for it goes too, and is listed.
    assert f"kmod-nvidia-{F44}" in change.details
    text = change.make()
    [request] = helper_requests
    assert request["action"] == "remove_kernels" and request["releases"] == [F44]
    assert sorted(request["changes"]) == sorted(REMOVED)
    assert f"Checked: {F44} is gone" in text


def test_a_kernel_that_is_still_there_is_not_reported_as_gone(computer, helper_requests):
    computer.running = NEW
    computer.kernels(fedora(F44, F45, NEW))
    computer.commands.reply("dnf", "--assumeno", "remove", stdout=table(REMOVED), code=1)
    computer.installed(versions(REMOVED, "-"))
    with pytest.raises(NotConfirmed, match="dnf reported no error, but"):
        plan("old_kernels").make()
    effect = maintenance.TOOL.effect(action="old_kernels")
    with pytest.raises(NotConfirmed, match="still there"):
        effect.check("")
    assert effect.undo_now(None) == ""
    computer.kernels(fedora(F45, NEW))
    effect.check("")
    assert "not possible" in effect.undo_now(None)


@pytest.mark.parametrize(
    ("more", "why"),
    [
        (f"- kernel-core 0:{NEW}", "remove the running kernel"),
        ("- gnome-shell 0:50-1.fc45.x86_64", "something else.*gnome-shell"),
    ],
)
def test_nothing_else_goes_with_an_old_kernel(computer, more, why):
    computer.running = NEW
    computer.kernels(fedora(F44, F45, NEW))
    computer.commands.reply("dnf", "--assumeno", "remove", stdout=table([*REMOVED, more]), code=1)
    with pytest.raises((ToolFailed, ToolRefused), match=why):
        plan("old_kernels")


def test_two_kernels_are_not_too_many(computer):
    with pytest.raises(ToolRefused, match="no old kernels"):
        plan("old_kernels")


# Package cache and logs


def _file(path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def _du(computer, *sizes):
    """`du` answers with these sizes, one after the other."""
    answers = [*sizes]

    def folder_size(paths):
        return answers.pop(0) if len(answers) > 1 else answers[0], ""

    computer.monkeypatch.setattr(cleanup, "folder_size", folder_size)


def _free(computer, *sizes):
    answers = [*sizes]

    def free_space(places):
        return {places[0]: answers.pop(0) if len(answers) > 1 else answers[0]}

    for module in (cleanup, space, trash):
        computer.monkeypatch.setattr(module, "free_space", free_space)


def test_the_freed_space_is_measured(computer, helper_requests):
    _du(computer, 2 * GIB, 2 * GIB, 0)
    _free(computer, 10 * GIB, 12 * GIB)
    change = plan("package_cache")
    assert change.command == "dnf clean packages" and change.risk == "low"
    assert "(2.0 GiB)" in change.explanation
    text = change.make()
    assert helper_requests == [{"action": "clean_package_cache"}]
    assert "took 2.0 GiB before, and takes 0 B now" in text
    assert "Freed 2.0 GiB" in text and "(10.0 GiB before, 12.0 GiB after)" in text


def test_space_that_did_not_come_back_is_not_called_freed(computer, helper_requests):
    _du(computer, 2 * GIB, 2 * GIB, 0)
    _free(computer, 10 * GIB)
    text = plan("package_cache").make()
    assert "Freed" not in text and "did not grow" in text
    assert "less than the 2.0 GiB that were removed" in text and "snapshot" in text
    computer.monkeypatch.setattr(cleanup, "free_space", lambda places: {})
    _du(computer, 2 * GIB, 2 * GIB, 0)
    assert "not known, because it can't be measured" in plan("package_cache").make()


def test_nothing_got_smaller(computer, helper_requests):
    _du(computer, 2 * GIB)
    with pytest.raises(NotConfirmed, match="did not get smaller"):
        plan("package_cache").make()
    _du(computer, 30_000)
    with pytest.raises(ToolFailed, match="cache is empty"):
        plan("package_cache")


def test_only_logs_that_are_put_away_count(computer, helper_requests, monkeypatch):
    folder = computer.var / "log/journal/0123"
    monkeypatch.setattr(cleanup, "LOGS_TO_KEEP", 100_000)
    # The active one is never removed.
    _file(folder / "system.journal", 900_000)
    _file(folder / "system@1-2-3.journal", 50_000)
    with pytest.raises(ToolFailed, match="Tuxly keeps"):
        plan("system_logs")
    _file(folder / "user-1000@1-2-3.journal", 200_000)
    change = plan("system_logs")
    assert change.command == "journalctl --vacuum-size=200M" and change.risk == "medium"
    assert "can't be undone" in change.explanation
    with pytest.raises(NotConfirmed):
        change.make()
    assert helper_requests == [{"action": "shrink_logs"}]
    (folder / "user-1000@1-2-3.journal").unlink()
    _file(folder / "user-1000@1-2-3.journal", 200_000)
    effect = maintenance.TOOL.effect(action="system_logs")
    (folder / "user-1000@1-2-3.journal").unlink()
    effect.check("")
    assert "NOT POSSIBLE" in effect.undo_now(None)


# Trash


@pytest.fixture
def bin_(home):
    folder = home / ".local/share/Trash"
    for name, size in (("letter.odt", 5_000), ("film.mkv", 90_000)):
        _file(folder / "files" / name, size)
        note = f"[Trash Info]\nPath=/home/sam/My%20{name}\nDeletionDate=2026-12-01T10:00:00\n"
        _file(folder / "info" / f"{name}.trashinfo", 0)
        (folder / "info" / f"{name}.trashinfo").write_text(note)
    _file(folder / "files/project/deep/file", 10_000)
    return folder


def test_the_trash_shows_everything_that_would_be_gone(computer, bin_):
    change = plan("trash")
    assert change.risk == "high" and not change.needs_root
    assert "3 items" in change.explanation and "FOR GOOD" in change.explanation
    assert "can't be undone" in change.explanation
    lines = change.details.splitlines()
    assert len(lines) == 3
    assert lines[0].endswith("2026-12-01  /home/sam/My film.mkv  (in the trash as: film.mkv)")
    assert any("no date" in line and line.endswith("project") for line in lines)
    assert (bin_ / "files/film.mkv").exists()
    # The names are private, so they are only on the card. The log keeps all other texts.
    assert not change.log_details and "film" not in change.explanation + change.command
    text = change.make()
    assert "Deleted 3 of 3 items for good." in text and "film" not in text
    assert list((bin_ / "files").iterdir()) == list((bin_ / "info").iterdir()) == []
    with pytest.raises(ToolFailed, match="trash is empty"):
        plan("trash")


def test_a_trash_without_notes_is_not_empty(computer, bin_):
    for note in (bin_ / "info").iterdir():
        note.unlink()
    (bin_ / "info").rmdir()
    assert "film.mkv" in plan("trash").details


def test_only_what_was_shown_is_deleted(computer, bin_):
    change = plan("trash")
    _file(bin_ / "files/new.txt", 10)
    _file(bin_ / "files/project/deep/added", 10)
    (bin_ / "files/letter.odt").write_text("someone put another one there")
    with pytest.raises(NotConfirmed) as error:
        change.make()
    text = str(error.value)
    assert "Deleted 1 of 3 items" in text
    assert "not as it was shown any more: items 2, 3 on the card" in text
    assert not re.search("letter|project|new.txt", text)
    left = {path.name for path in (bin_ / "files").iterdir()}
    assert left == {"new.txt", "project", "letter.odt"}


def test_links_are_removed_but_never_followed(computer, bin_, home):
    _file(home / "keep/important", 10)
    (bin_ / "files/link").symlink_to(home / "keep")
    (bin_ / "files/project/inside").symlink_to(home / "keep")
    plan("trash").make()
    assert (home / "keep/important").exists()
    assert list((bin_ / "files").iterdir()) == []


@pytest.mark.parametrize("part", ["", "files", "info", ".."])
def test_a_trash_that_is_a_link_is_not_touched(computer, bin_, home, part):
    folder = bin_ / part if part != ".." else bin_.parent
    target = home / "elsewhere"
    folder.rename(target)
    folder.symlink_to(target)
    with pytest.raises(ToolRefused, match="Empty Trash"):
        plan("trash")


def _mounted(tmp_path, monkeypatch, *places):
    """As the kernel writes it, on Fedora 45. The fifth field is the place."""
    lines = ["68 2 0:35 /root / rw,relatime shared:1 - btrfs /dev/nvme0n1p6 rw,seclabel"]
    for place in places:
        place = str(place).replace(" ", "\\040")
        lines.append(f"99 68 0:35 /home/sam/Documents {place} rw shared:1 - btrfs /dev/x rw")
    file = tmp_path / "mountinfo"
    file.write_bytes("".join(f"{line}\n" for line in lines).encode())
    monkeypatch.setattr(trash, "MOUNTS", file)


# The kernel writes a space as a code, but not a carriage return.
@pytest.mark.parametrize("folder", ["old system", "old\rsystem"])
def test_a_folder_that_is_mounted_in_the_trash_is_left_alone(
    computer, bin_, tmp_path, monkeypatch, folder
):
    """Of the same drive, so that nothing else tells it from an ordinary one."""
    _file(bin_ / f"files/{folder}/home/real", 10)
    _mounted(tmp_path, monkeypatch, bin_ / f"files/{folder}/home")
    change = plan("trash")
    why = "another folder or drive is mounted in it"
    assert f"Left alone: 1 item ({why})" in change.explanation
    assert "Deletes 3 items" in change.explanation
    assert change.details.endswith(f": {why}") and "system/home" in change.details
    change.make()
    assert (bin_ / f"files/{folder}/home/real").exists()
    with pytest.raises(ToolFailed, match=r"leaves alone.*1 item \(another folder.*Files app"):
        plan("trash")


def test_a_folder_that_is_mounted_after_the_question(computer, bin_, tmp_path, monkeypatch):
    _mounted(tmp_path, monkeypatch)
    change = plan("trash")
    _mounted(tmp_path, monkeypatch, bin_ / "files/project/deep")
    with pytest.raises(NotConfirmed, match="Deleted 2 of 3"):
        change.make()
    assert (bin_ / "files/project/deep/file").exists()


@pytest.mark.parametrize("place", ["", "files", "info"])
def test_a_trash_that_is_mounted_is_not_touched(computer, bin_, tmp_path, monkeypatch, place):
    _mounted(tmp_path, monkeypatch, bin_ / place)
    with pytest.raises(ToolRefused, match="not a normal trash"):
        plan("trash")


@pytest.mark.parametrize("content", [None, "", "broken\n"])
def test_nothing_is_deleted_if_the_mounts_are_not_known(
    computer, bin_, tmp_path, monkeypatch, content
):
    _mounted(tmp_path, monkeypatch)
    change = plan("trash")
    file = tmp_path / "mountinfo"
    file.unlink() if content is None else file.write_text(content)
    with pytest.raises(ToolRefused, match="can't be checked whether"):
        plan("trash")
    with pytest.raises((NothingDone, ToolRefused)):
        change.make()
    assert (bin_ / "files/film.mkv").exists()


def test_another_drive_inside_the_trash_is_left_alone(computer, bin_, monkeypatch):
    real = Path.lstat

    def lstat(path):
        state = real(path)
        if path.name == "deep":
            return os.stat_result((*state[:2], state.st_dev + 1, *state[3:]))
        return state

    monkeypatch.setattr(Path, "lstat", lstat)
    change = plan("trash")
    assert "Deletes 2 items" in change.explanation and "is mounted in it" in change.explanation


def test_a_protected_folder_is_left_alone_as_a_whole(computer, bin_):
    """Otherwise a part of it would be gone, and the rest would stay."""
    (bin_ / "files/project/deep").chmod(0o555)
    change = plan("trash")
    assert "Left alone: 1 item (a folder in it is protected)" in change.explanation
    change.make()
    assert (bin_ / "files/project/deep/file").exists()
    (bin_ / "files/project/deep").chmod(0o755)


def test_a_part_that_is_gone_is_never_called_unchanged(computer, bin_, monkeypatch):
    _file(bin_ / "files/project/first", 10)
    effect = maintenance.TOOL.effect(action="trash")

    def rmtree(path):
        (path / "first").unlink()
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(trash.shutil, "rmtree", rmtree)
    with pytest.raises(NotConfirmed) as error:
        plan("trash").make()
    text = str(error.value)
    assert "Deleted 2 of 3 items for good. A PART of item 2 on the card IS GONE for good" in text
    assert "gone for good" in effect.undo_now(None)
    # Nothing else is left, so this is all that there is to say.
    _file(bin_ / "files/project/first", 10)
    effect = maintenance.TOOL.effect(action="trash")
    assert effect.undo_now(None) == ""
    with pytest.raises(NotConfirmed) as error:
        plan("trash").make()
    assert str(error.value).startswith("A PART of item 1 on the card IS GONE")
    assert "gone for good" in effect.undo_now(None)


def test_each_item_is_compared_right_before_it_is_deleted(computer, bin_, monkeypatch):
    real = trash._delete

    def delete(item):
        real(item)
        if item.path.name == "film.mkv":
            (bin_ / "files/letter.odt").unlink()
            (bin_ / "files/letter.odt").write_text("another one")

    monkeypatch.setattr(trash, "_delete", delete)
    with pytest.raises(NotConfirmed, match="Deleted 2 of 3"):
        plan("trash").make()
    assert (bin_ / "files/letter.odt").read_text() == "another one"


def test_a_date_in_the_future_hides_no_change(computer, bin_):
    future = 4_000_000_000
    _file(bin_ / "files/project/future", 10)
    os.utime(bin_ / "files/project/future", (future, future))
    change = plan("trash")
    file = bin_ / "files/project/deep/file"
    file.write_bytes(b"y" * 10_000)
    os.utime(file, (1, 1))
    with pytest.raises(NotConfirmed):
        change.make()
    assert file.exists()


def test_too_much_to_show_says_how_to_do_it_by_hand(computer, bin_, monkeypatch):
    monkeypatch.setattr(trash, "MAX_ITEMS", 2)
    with pytest.raises(ToolFailed, match="(?s)3 items.*open the Files app.*Empty Trash"):
        plan("trash")
    assert (bin_ / "files/film.mkv").exists()


def test_a_name_can_not_change_the_card(computer, bin_):
    (bin_ / "info/film.mkv.trashinfo").write_text("[Trash Info]\nPath=a%0A0 B  nothing%1B[2J\n")
    details = plan("trash").details
    assert len(details.splitlines()) == 3 and "\x1b" not in details
    # The note is not to be trusted, so the real name is there as well.
    assert "(in the trash as: film.mkv)" in details


def test_the_trash_in_a_plan(computer, bin_):
    effect = maintenance.TOOL.effect(action="trash")
    assert "NOT POSSIBLE" in effect.undo
    assert effect.undo_now(None) == ""
    with pytest.raises(NotConfirmed):
        effect.check("")
    plan("trash").make()
    effect.check("")
    assert "gone for good" in effect.undo_now(None)


# The tools


def test_what_could_be_cleaned_up(computer, home):
    computer.running = NEW
    computer.kernels(fedora(F44, F45, NEW))
    _runtimes(computer, pins="org.gnome.Sdk\n")
    cache = computer.var / "cache/libdnf5/updates-1/packages"
    cache.mkdir(parents=True)
    rows = ((209156, cache), (1510872, home / ".cache"), (16, home / ".local/share/Trash"))
    output = "".join(f"{size}\t{path}\0" for size, path in rows)
    computer.commands.reply("du", stdout=output)
    text = run_tool("maintenance_check", {"area": "cleanup"}).text
    assert "204.3 MiB  downloaded packages (package_cache)" in text
    assert "1.4 GiB  ~/.cache (never by Tuxly)" in text
    assert f"Old: {F44}" in text and f"Have to stay: {NEW} (running now) and {F45}" in text
    assert UNUSED in text and SDK not in text
    ran = {argv[0] for argv, _ in computer.commands.calls}
    assert ran == {"du", "rpm", "flatpak"}


@pytest.mark.parametrize("area", ["cleanup", "updates"])
def test_one_part_that_fails_does_not_hide_the_others(computer, commands, monkeypatch, area):
    def unknown():
        raise ToolFailed("Only distributions with dnf or apt are supported yet.")

    for module in (cleanup, updates):
        monkeypatch.setattr(module, "package_manager", unknown)
    commands.reply("du", stdout="")
    commands.reply("flatpak", stderr="error: broken", code=1)
    result = run_tool("maintenance_check", {"area": area})
    assert not result.is_error
    assert "supported yet" in result.text and "error: broken" in result.text


@pytest.mark.parametrize("action", maintenance.ACTIONS)
def test_every_action_asks_first(computer, act, helper_requests, bin_, action):
    """Whoever says no gets no change, and what can't be done isn't asked."""
    computer.running = NEW
    computer.kernels(fedora(F44, F45, NEW))
    _flatpak(computer)
    _runtimes(computer)
    _du(computer, GIB)
    _file(computer.var / "log/journal/0/a@1.journal", 10)
    computer.monkeypatch.setattr(cleanup, "LOGS_TO_KEEP", 0)
    computer.commands.reply("dnf", "--assumeno", "remove", stdout=table(REMOVED), code=1)
    upgrade = "Upgrading:\n x x86_64 0:2-1.fc45 updates 1 MiB\n\nTransaction Summary:\n"
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout=upgrade, code=1)
    if action == "refresh_updates":
        computer.use("apt-get")
    result, shown = act("maintenance", False, action=action, reason=WHY)
    assert len(shown) == 1, result.text
    assert "said no" in result.text
    assert helper_requests == []
    assert (bin_ / "files/film.mkv").exists()
    assert computer.asked("flatpak", "update") == computer.asked("flatpak", "uninstall") == []


def test_the_log_says_what_was_changed_but_no_names_of_the_trash(computer, act, bin_):
    computer.running = NEW
    computer.kernels(fedora(F44, F45, NEW))
    computer.commands.reply("dnf", "--assumeno", "remove", stdout=table(REMOVED), code=1)
    rows = "".join(f" package{n} x86_64 0:2-1.fc45 updates 1 MiB\n" for n in range(1500))
    upgrade = f"Upgrading:\n{rows}\nTransaction Summary:\n"
    computer.commands.reply("dnf", "--assumeno", "upgrade", stdout=upgrade, code=1)

    def logged(action, answer=False):
        act("maintenance", answer, action=action, reason=WHY)
        return activity_log.load(1)[0].entry

    assert "package1499 " in logged("update_system").details
    assert f"kmod-nvidia-{F44}" in logged("old_kernels").details
    _runtimes(computer)
    assert UNUSED in logged("flatpak_runtimes").details
    _flatpak(computer)
    assert RAIDER in logged("update_flatpaks").details
    (bin_ / "files/letter.odt").chmod(0o600)
    entry = logged("trash", True)
    assert "Deleted 3 of 3 items" in entry.result and "Deletes 3 items" in entry.explanation
    assert not re.search("film|letter|project", str(entry))


def test_only_known_actions(computer, act):
    for action in ("remove_everything", "", None, ["trash"]):
        result, shown = act("maintenance", action=action, reason=WHY)
        assert result.is_error and shown == []
    # An offline model mixed them up.
    result, _ = act("maintenance", action="cleanup", reason=WHY)
    assert "cleanup is an area of maintenance_check. action must be one of: ref" in result.text
    for area in ("trash", [], None):
        assert run_tool("maintenance_check", {"area": area}).is_error
