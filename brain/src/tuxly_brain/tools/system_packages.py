"""Installs and removes packages from the distribution's repositories, with dnf or apt."""

import json
import platform
import re
import shutil
from collections.abc import Sequence
from typing import Any, NamedTuple

from .base import (
    Change,
    ChangeTool,
    Effect,
    Label,
    NotConfirmed,
    NothingDone,
    ToolFailed,
    ToolInputError,
)
from .changing import REASON, check_reason, shorten
from .kernels import DNF_NEEDED, guard_kernels
from .root_helper import ask_helper
from .runner import SEARCH_PATH, CommandResult, run_command
from .scan import human_size

# The helper checks the names again by itself.
PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9+._-]{0,127}")
MAX_PACKAGES = 20
PREVIEW_TIMEOUT = 120
# The lists of all repositories can have to be downloaded first.
LISTS_TIMEOUT = 10 * 60
OPERATIONS = ("install", "remove")
# Removing these, or one that takes them along, can leave a computer that doesn't start, or a system
# without a desktop or network. Both names on Fedora and on Ubuntu and Debian.
IMPORTANT = re.compile(
    # Files for developers can be removed, for example along with a compiler.
    r"(?!\S*-(?:devel|dev|headers|docs?|rpm-macros|debuginfo|debugsource)$)"
    # Only for containers and virtual machines. A computer that starts from a multipath drive also
    # has the package device-mapper-multipath, which would then be removed too and is on the list.
    r"(?!(?:systemd-container|systemd-import-keys|device-mapper-multipath-libs)$)"
    # The kernel and what starts it
    r"(?:kernel(?!-(?:devel|headers|doc|srpm))\S*|linux-(?:image|modules|signed|base|firmware)\S*|"
    r"linux-(?:generic|virtual|lowlatency|oem|raspi|aws|azure|gcp)\S*|grub\S*|shim\S*|"
    r"efibootmgr|dracut\S*|initramfs-tools\S*|initscripts\S*|microcode_ctl|"
    # Drives
    r"lvm2\S*|cryptsetup\S*|device-mapper\S*|dmsetup|multipath-tools\S*|mdadm|btrfs-progs|"
    r"e2fsprogs|xfsprogs|dosfstools|zfs\S*|mount|util-linux\S*|"
    # The base of the system
    r"glibc\S*|libc6|libc-bin|bash|dash|coreutils\S*|systemd\S*|libsystemd\S*|udev|libudev\S*|"
    r"init|dbus\S*|filesystem|setup|base-files|base-passwd|libselinux\S*|selinux-policy\S*|"
    r"sudo\S*|polkit\S*|policykit\S*|passwd|login|shadow-utils|pam|libpam\S*|authselect\S*|"
    r"dnf\S*|libdnf\S*|apt|libapt\S*|rpm|rpm-libs|dpkg|flatpak|"
    # Network and desktop
    r"NetworkManager\S*|network-manager\S*|wpa_?supplicant|netplan\S*|gnome-shell|gdm3?|"
    r"plasma-workspace|plasma-desktop|sddm|lightdm|xorg-x11-server\S*|mutter|kwin\S*|mesa\S*|"
    r"pipewire|wireplumber|ubuntu-desktop\S*)"
)
MAX_SHOWN = 15
MAX_LABEL = 60
MAX_ERROR = 300
# What the distributions run themselves: the IDs of Fedora's repositories, and the labels of
# Ubuntu's and Debian's. Anything else was added to this computer, for example a vendor's.
OWN_SOURCES = {
    "fedora": {"fedora", "updates", "updates-testing", "rawhide", "fedora-cisco-openh264"},
    "ubuntu": {"Ubuntu", "UbuntuESM", "UbuntuESMApps"},
    "debian": {"Debian", "Debian-Security", "Debian Backports"},
}
# The headings that dnf puts above what it would bring. It also lists what it skips, for example.
DNF_INCOMING = ("Installing", "Upgrading", "Downgrading", "Reinstalling")
# " Fedora 45 - x86_64 - Updates           ???% |   0.0   B/s | ...", for a source that never
# answered. dnf goes on without it if the source is set up as one that may be missing.
DNF_NO_ANSWER = re.compile(r"^ (\S.*?) +\?\?\?% \|", re.M)
# The last line of dnf or Flatpak if the lists couldn't be downloaded.
NOT_DOWNLOADED = re.compile(r"Failed to download|Curl error|While fetching ")
# What isn't updated now, and why. The names follow in lines that start with a space.
PHASED = "the distribution gives them to a few computers first, and to this one in some days"
WAITING = (
    (
        r"The following upgrades have been deferred due to phasing|"
        r"Not upgrading yet due to phasing",
        PHASED,
    ),
    (
        r"The following packages have been kept back|Not upgrading",
        "apt keeps them back, because they are on hold or other packages would have to change too",
    ),
    (
        r"Skipping packages with broken dependencies",
        "dnf skips them, because something that they need isn't in the repositories yet",
    ),
    (r"Skipping packages with conflicts", "dnf skips them, because they conflict with others"),
)
# The headings of apt whose packages Tuxly lists itself, and lines that have no news.
APT_KNOWN = re.compile(
    r"The following (?:NEW |additional )?packages will be (?:upgraded|installed|REMOVED):|"
    r"(?:Upgrading|Installing|Installing dependencies|REMOVING|Summary):|Calculating upgrade\.\.\.|"
    r"\d+ upgraded, \d+ newly installed, |" + "|".join(f"(?:{heading}):" for heading, _ in WAITING)
)
# What dnf prints about the size of it all, apart from its table.
DNF_SIZES = re.compile(r"^(?:Total size of inbound packages is|After this operation,) .*$", re.M)
# "Inst vlc [3.0.20-1] (3.0.21-2 Ubuntu:26.04/resolute [amd64])", with the old version if any.
APT_INCOMING = re.compile(r"^Inst (\S+) (?:\[(\S+)\] )?\((\S+) (.+?) \[\S+\]\)", re.M)
# What apt says about itself, and not about the packages. Only these exact lines are left out, so
# that nothing else can ever be missing from what the user approves.
APT_PROGRESS = (
    "NOTE: This is only a simulation!",
    "      apt-get needs root privileges for real execution.",
    "      Keep also in mind that locking is deactivated,",
    "      so don't depend on the relevance to the real current situation!",
    "Reading package lists...",
    "Building dependency tree...",
    "Reading state information...",
    "Solving dependencies...",
)


# The names of the installed packages, each with its versions.
Installed = dict[str, set[str]]


def package_manager() -> str:
    for name in ("dnf", "apt-get"):
        if shutil.which(name, path=SEARCH_PATH):
            return name
    raise ToolFailed("Only distributions with dnf or apt are supported yet.")


def check_names(packages: Any) -> list[str]:
    if not isinstance(packages, list) or not 1 <= len(packages) <= MAX_PACKAGES:
        raise ToolInputError(f"packages must be a list of 1 to {MAX_PACKAGES} names")
    for name in packages:
        if not isinstance(name, str) or not PACKAGE.fullmatch(name) or name.endswith("-"):
            raise ToolInputError(
                "each package must be a plain name from the repositories, such as vlc. "
                "Files, web addresses, groups and patterns can't be used"
            )
    return packages


class Incoming(NamedTuple):
    """A package that would be installed or updated, and which repository it comes from."""

    name: str
    # As `installed_packages` has it.
    version: str
    source: str
    # The version that is installed now, or empty for a new package.
    old: str = ""


class Removed(NamedTuple):
    name: str
    # As `installed_packages` has it, or empty if the plan doesn't say.
    version: str
    # The package that takes its place, for example because it has a new name.
    replaced_by: str = ""


class Waiting(NamedTuple):
    """Packages that have an update, but not in this plan."""

    names: tuple[str, ...]
    why: str


class Preview(NamedTuple):
    """The package manager's plan, and which packages it would remove and bring."""

    plan: str
    removed: list[Removed]
    incoming: list[Incoming]
    waiting: tuple[Waiting, ...] = ()
    # Sources that didn't answer, so that nobody knows what they have.
    silent: tuple[str, ...] = ()
    # Such as "675 MiB", or empty if it isn't known.
    download: str = ""
    # What the package manager says apart from the packages and their sizes.
    remarks: tuple[str, ...] = ()


def _waiting(manager: str, output: str) -> tuple[Waiting, ...]:
    found = []
    for heading, why in WAITING:
        for rows in re.findall(rf"^(?:{heading}):\n((?: .*(?:\n|$))+)", output, re.M):
            # dnf has a table, and apt only the names.
            lines = [line.split() for line in rows.splitlines() if line.strip()]
            names = [line[0] for line in lines] if manager == "dnf" else sum(lines, [])
            found.append(Waiting(tuple(dict.fromkeys(names)), why))
    return tuple(found)


def waiting_note(waiting: Sequence[Waiting], silent: Sequence[str]) -> str:
    """Which updates are left for later, and what isn't known. Empty if there is nothing to say."""
    parts = [
        f"{len(each.names)} waiting: {some(set(each.names))} ({each.why})." for each in waiting
    ]
    if parts:
        parts.append("That is normal, and nothing has to be done about it.")
    if silent:
        parts.append(
            f"NOT KNOWN whether there are more: no answer from {', '.join(silent)}. Is there an "
            "internet connection?"
        )
    return " ".join(parts)


def why_failed(result: CommandResult) -> str:
    """dnf repeats the same error for each try, which would hide everything else."""
    lines = f"{result.stdout}\n{result.stderr}".strip().splitlines()
    if lines and NOT_DOWNLOADED.search(lines[-1]):
        return (
            "The lists of packages can't be downloaded. Is there an internet connection? "
            f"{lines[-1][:MAX_ERROR]}"
        )
    return shorten(result.note)


def _apt_sizes(incoming: list[Incoming]) -> tuple[str, str]:
    """How much is downloaded, or empty if not known, and a sentence about the sizes.

    A simulation of apt doesn't say how big the packages are, but its records do.
    """
    names = [f"{package.name}={package.version}" for package in incoming]
    records = run_command(["apt-cache", "show", *names], PREVIEW_TIMEOUT)
    download = [int(size) for size in re.findall(r"^Size: (\d+)$", records.stdout, re.M)]
    installed = [int(size) for size in re.findall(r"^Installed-Size: (\d+)$", records.stdout, re.M)]
    if records.returncode != 0 or len(download) < len(names):
        return "", "apt did not say how big this is."
    size = f"up to {human_size(sum(download))}"
    return size, f"Download: {size}. Size once installed: {human_size(sum(installed) * 1024)}."


def _dnf_removed(columns: list[str]) -> Removed:
    name, *rest = columns
    # Without a version it still counts, because the user has to know about it.
    return Removed(name, f"{rest[1]}.{rest[0]}" if len(rest) > 1 else "")


class NothingToDo(ToolFailed):
    """The package manager has nothing to change. `note` says what waits, or isn't known."""

    def __init__(self, message: str, note: str = "") -> None:
        super().__init__(message)
        self.note = note


def as_changes(plan: Preview) -> list[str]:
    """The plan as the root helper writes it, which makes only exactly this."""
    return [
        *(f"+ {package.name} {package.version}" for package in plan.incoming),
        *(f"- {package.name} {package.version}" for package in plan.removed),
    ]


def preview(
    manager: str,
    operation: str,
    packages: Sequence[str] = (),
    options: Sequence[str] = (),
    timeout: int = PREVIEW_TIMEOUT,
) -> Preview:
    """Ask the package manager what would happen."""
    argv = ["dnf", "--assumeno"] if manager == "dnf" else ["apt-get", "--simulate"]
    result = run_command([*argv, operation, *options, *packages], timeout)
    if result.timed_out:
        raise ToolFailed(
            f"Nothing was changed. {manager} was not ready after {timeout // 60} minutes. Usually "
            "the internet connection is too slow for its lists of packages. Nothing is wrong with "
            "the packages themselves."
        )
    if result.returncode is None:
        raise ToolFailed(f"Nothing was changed. {result.note}")
    output = f"{result.stdout}\n{result.stderr}"
    waiting = _waiting(manager, result.stdout)
    silent: tuple[str, ...] = ()
    download = ""
    remarks = []
    if manager == "dnf":
        silent = tuple(dict.fromkeys(DNF_NO_ANSWER.findall(result.stderr)))
        # It ends with an error code here, because --assumeno answers no.
        changes = "Transaction Summary:" in output
        # What it prints while loading is in stderr.
        plan = result.stdout
        start = re.search(r"^Package +Arch.*$", plan, re.M)
        plan = plan[start.start() :] if start else plan
        plan = plan.replace("Operation aborted by the user.", "").strip()
        removed = []
        incoming = []
        replaced = []
        kind = heading = ""
        for line in plan.splitlines():
            columns = line.split()
            if line.endswith(":"):
                heading = line
                kind = columns[0].rstrip(":")
            elif not line.startswith(" ") or not columns:
                if columns and not re.match(r"Package +Arch", line):
                    remarks.append(line)
            elif kind == "Removing":
                removed.append(_dnf_removed(columns))
            elif kind in DNF_INCOMING and columns[0] == "replacing" and len(columns) > 1:
                old = _dnf_removed(columns[1:])
                if incoming and old.name == incoming[-1].name:
                    versions = filter(None, [incoming[-1].old, old.version])
                    incoming[-1] = incoming[-1]._replace(old=", ".join(versions))
                elif incoming:
                    old = old._replace(replaced_by=incoming[-1].name)
                replaced.append(old)
            elif kind in DNF_INCOMING and len(columns) > 3:
                name, arch, version, source = columns[:4]
                incoming.append(Incoming(name, f"{version}.{arch}", source))
            elif kind not in ("Transaction", "Skipping"):
                remarks.append(f"{heading} {' '.join(columns)}")
        # Most of them are the older version of the same package. The others are gone afterwards. So
        # is a kernel, if dnf is set up to have only one of them.
        brought = {package.name for package in incoming}
        removed += [
            package
            for package in replaced
            if package.name not in brought or DNF_NEEDED.fullmatch(package.name)
        ]
        plan = "\n".join([plan, *DNF_SIZES.findall(result.stderr)])
        if size := re.search(r"Need to download (\S+ \S+)\.$", result.stderr, re.M):
            download = size[1]
    else:
        changes = result.returncode == 0 and re.search(r"^(?:Inst|Remv) ", output, re.M)
        # The lines after these repeat the same thing for each package.
        plan = re.split(r"^(?:Inst|Remv|Conf) ", output, maxsplit=1, flags=re.M)[0]
        plan = "\n".join(line for line in plan.splitlines() if line not in APT_PROGRESS).strip()
        # "Remv vlc [3.0.20-1]"
        gone = [line.split() for line in output.splitlines() if line.startswith("Remv ")]
        removed = [Removed(name, "".join(rest[:1]).strip("[]")) for _, name, *rest in gone]
        incoming = [
            Incoming(name, version, source, old)
            for name, old, version, source in APT_INCOMING.findall(output)
        ]
        remarks = [
            line
            for line in plan.splitlines()
            if line.strip() and not line.startswith(" ") and not APT_KNOWN.match(line)
        ]
    if not changes:
        if result.returncode == 0:
            raise NothingToDo(
                f"Nothing was changed. {shorten(output.strip())}", waiting_note(waiting, silent)
            )
        if NOT_DOWNLOADED.search(output.strip().rpartition("\n")[2]):
            raise ToolFailed(f"Nothing was changed. {why_failed(result)}")
        raise ToolFailed(f"Nothing was changed. {shorten(output.strip())}")
    if manager != "dnf" and incoming:
        rows = [f"  {each.name} {each.version} from {each.source}" for each in incoming]
        download, sizes = _apt_sizes(incoming)
        plan = "\n".join([plan, "Versions and sources:", *rows, sizes])
    return Preview(plan, removed, incoming, waiting, silent, download, tuple(remarks))


def _release() -> dict[str, str]:
    try:
        return platform.freedesktop_os_release()
    except OSError:
        return {}


def distribution() -> str:
    return _release().get("NAME", "this distribution")


def is_own(source: str) -> bool | None:
    """Is this one of the distribution's own repositories? None if Tuxly doesn't know them."""
    own = OWN_SOURCES.get(_release().get("ID", ""))
    if own is None:
        return None
    # apt can name several, such as "Ubuntu:26.04/resolute-updates, Ubuntu:26.04/resolute".
    return any(part.partition(":")[0].strip() in own for part in source.split(","))


def where_from(manager: str, incoming: list[Incoming]) -> str:
    """A sentence about where the packages come from."""
    others: dict[str, set[str]] = {}
    for package in incoming:
        if is_own(package.source) is False:
            others.setdefault(package.source, set()).add(package.name)
    if others:
        # In quotes, because whoever runs a source for apt writes its label.
        listed = "; ".join(
            f"{json.dumps(source[:MAX_LABEL])} ({some(names)})" for source, names in others.items()
        )
        return (
            f"NOT everything is from {distribution()} itself. From a source added later: {listed}."
        )
    if incoming and all(is_own(package.source) for package in incoming):
        if manager != "dnf":
            return f"All of its sources are labelled as {distribution()}'s own."
        return f"Everything is from {distribution()}'s own repositories."
    return ""


def system_packages(operation: str, packages: list[str], reason: str) -> Change:
    if operation not in OPERATIONS:
        raise ToolInputError(f"operation must be one of: {', '.join(OPERATIONS)}")
    packages = check_names(packages)
    reason = check_reason(reason)
    manager = package_manager()
    # The newest lists of dnf, as the helper uses. It refuses a plan that is any different.
    fresh = ["--refresh"] if manager == "dnf" and operation == "install" else []
    timeout = LISTS_TIMEOUT if fresh else PREVIEW_TIMEOUT
    planned = preview(manager, operation, packages, fresh, timeout)
    guard_kernels(manager, as_changes(planned))
    plan, removed, incoming = planned[:3]

    names = ", ".join(packages)
    if operation == "install":
        explanation = f"Installs {names} from the repositories set up on this computer."
        if source := where_from(manager, incoming):
            explanation += f" {source}"
        risk = "low"
        if removed:
            explanation += f" It also REMOVES {len(removed)} packages. Check them below."
            risk = "high"
    else:
        explanation = f"Removes {names}. Your own files and settings stay."
        risk = "medium"
        others = [package for package in removed if package.name not in packages]
        if others:
            explanation += f" {len(others)} more are removed with it. Check them below."
    important = [package.name for package in removed if IMPORTANT.fullmatch(package.name)]
    if important:
        explanation += f" The system depends on {', '.join(important)}."
        risk = "high"

    def make() -> str:
        try:
            before = installed_packages()
        except ToolFailed as error:
            raise NothingDone(f"Nothing was changed. {error}") from None
        message = ask_helper(
            f"{operation}_packages", packages=packages, changes=as_changes(planned)
        ).message
        checked = _confirm(operation, packages, before, removed, incoming)
        return f"{checked}\n{shorten(message)}".strip()

    return Change(
        command=" ".join([manager, "-y", operation, *packages]),
        explanation=explanation,
        risk=risk,
        needs_root=True,
        make=make,
        reason=reason,
        details=plan,
        log_details=True,
        # Packages can't be backed up.
        needs_backup=bool(removed) and risk == "high",
    )


def installed_packages() -> Installed:
    """The names of all installed packages, with their versions, written as in a `preview`."""
    if package_manager() == "dnf":
        # The kind of processor is a part of it, because the 32-bit version of a library is often
        # installed next to the usual one.
        columns = "%{NAME} %{EPOCHNUM}:%{VERSION}-%{RELEASE}.%{ARCH}\\n"
        result = run_command(["rpm", "-qa", "--queryformat", columns], PREVIEW_TIMEOUT)
        lines = [line.split() for line in result.stdout.splitlines()]
    else:
        # "ii" means installed. A removed package can stay on the list for its settings.
        columns = "${db:Status-Abbrev}\\t${Package}\\t${Version}\\t${Architecture}\\n"
        command = ["dpkg-query", "--show", f"--showformat={columns}"]
        result = run_command(command, PREVIEW_TIMEOUT)
        rows = [line.split()[1:] for line in result.stdout.splitlines() if line.startswith("ii")]
        # dpkg itself is always there, for the processor of this computer. apt writes the packages
        # for another one as libc6:i386.
        usual = {"all", *(row[2] for row in rows if row[0] == "dpkg" and len(row) == 3)}
        lines = [
            [f"{row[0]}:{row[2]}" if row[2] not in usual else row[0], row[1]]
            for row in rows
            if len(row) == 3
        ]
    packages: dict[str, set[str]] = {}
    for line in lines:
        if len(line) == 2:
            packages.setdefault(line[0], set()).add(line[1])
    if result.returncode != 0 or not packages:
        raise ToolFailed(f"The installed packages can't be listed. {result.note}".strip())
    return packages


def _names_of(name: str) -> set[str]:
    """What is installed that stands in for this name, such as vim-enhanced for vim."""
    if package_manager() != "dnf":
        # As with awk, which is mawk or gawk.
        columns = "${db:Status-Abbrev}\\t${Package}\\t${Provides}\\n"
        command = ["dpkg-query", "--show", f"--showformat={columns}"]
        rows = [line.split("\t") for line in run_command(command).stdout.splitlines()]
        return {
            row[1]
            for row in rows
            if len(row) == 3
            and row[0].startswith("ii")
            # "awk, editor (= 2)"
            and name in [provided.partition("(")[0].strip() for provided in row[2].split(",")]
        }
    for option in ([], ["--whatprovides"]):
        found = run_command(["rpm", "-q", *option, "--queryformat", "%{NAME}\\n", "--", name])
        if found.returncode == 0:
            return set(found.stdout.split())
    return set()


def _stand_ins(packages: list[str], installed: Installed) -> dict[str, set[str]]:
    """The installed packages behind each name that is not the name of a package itself."""
    return {name: _names_of(name) for name in packages if name not in installed}


def _check(
    operation: str,
    packages: list[str],
    now: Installed,
    before: Installed,
    stood_in: dict[str, set[str]],
) -> None:
    """Did this happen? An exit code proves nothing, so look at the list of installed packages."""
    if operation == "install":
        wrong = [name for name, found in _stand_ins(packages, now).items() if not found]
    else:
        wrong = [name for name in packages if name in now]
        # Compared with before, because one of several versions can be what was removed.
        wrong += sorted(
            name
            for name in set().union(*stood_in.values())
            if name in now and now[name] == before.get(name)
        )
    if wrong:
        state = "not" if operation == "install" else "still"
        raise NotConfirmed(f"This is {state} installed: {', '.join(wrong)}.")


def check_plan(removed: list[Removed], incoming: list[Incoming], now: Installed) -> None:
    """Did everything happen that the package manager planned, and that the user approved?"""
    missing = {package.name for package in incoming if package.name not in now}
    other = {
        f"{package.name} is {', '.join(sorted(now[package.name]))} and not {package.version}"
        for package in incoming
        if package.name in now and package.version not in now[package.name]
    }
    left = {
        package.name
        for package in removed
        if package.name in now and (not package.version or package.version in now[package.name])
    }
    problems = []
    if missing:
        problems.append(f"This is not installed: {some(missing)}.")
    if other:
        problems.append(f"This is not the planned version: {some(other)}.")
    if left:
        problems.append(f"This is still installed: {some(left)}.")
    if problems:
        raise NotConfirmed(" ".join(problems))


def _confirm(
    operation: str,
    packages: list[str],
    before: Installed,
    removed: list[Removed],
    incoming: list[Incoming],
) -> str:
    """What really happened to these packages. Raises ToolFailed if it is not what was planned."""
    try:
        now = installed_packages()
    except ToolFailed as error:
        return f"NOT CHECKED: the package manager reported no error, but {error}"
    try:
        check_plan(removed, incoming, now)
        _check(operation, packages, now, before, {})
    except NotConfirmed as error:
        raise NotConfirmed(f"The package manager reported no error, but {error}") from None
    if operation == "remove":
        return f"Checked: no longer installed: {some({package.name for package in removed})}."
    stand_ins = _stand_ins(packages, now)
    found = [each for name in packages for each in sorted(stand_ins.get(name, {name}))]
    states = [
        f"{name} {', '.join(sorted(now.get(name, ())))}"
        f"{', as before' if now.get(name) == before.get(name) else ''}"
        for name in dict.fromkeys(found)
    ]
    return f"Checked: installed now: {'; '.join(states)}."


def some(names: set[str]) -> str:
    """For reading only. In a command, a part of the names would be wrong."""
    listed = sorted(names)
    more = len(listed) - MAX_SHOWN
    return ", ".join(listed[:MAX_SHOWN]) + (f" and {more} more" if more > 0 else "")


def _changed(operation: str, packages: list[str]) -> Effect:
    install = operation == "install"
    manager = "dnf" if package_manager() == "dnf" else "apt"
    before = installed_packages()
    stood_in = _stand_ins(packages, before)
    missing = [name for name, found in stood_in.items() if not found]

    def check(result: str) -> None:
        _check(operation, packages, installed_packages(), before, stood_in)

    def undo_now(old_version: str | None) -> str:
        now = installed_packages()
        new, gone = now.keys() - before.keys(), before.keys() - now.keys()
        updated = {name for name in now.keys() & before.keys() if now[name] != before[name]}
        asked = new & set(packages).union(*map(_names_of, missing if install else []))
        parts = []
        if asked:
            parts.append(f"run `sudo {manager} remove {' '.join(sorted(asked))}`")
        if gone:
            parts.append(f"run `sudo {manager} install {' '.join(sorted(gone))}`")
        # Not in a command, because something else could have installed or updated them too.
        if new - asked:
            parts.append(f"these are new too, and can stay: {some(new - asked)}")
        if updated:
            parts.append(f"these were updated, which can't be undone here: {some(updated)}")
        return "; ".join(parts)

    if not install:
        names = " ".join(packages)
        undo = f"run `sudo {manager} install {names}`, with whatever else was removed"
    elif missing:
        undo = f"run `sudo {manager} remove {' '.join(missing)}`. What comes with it can stay"
    else:
        undo = "not needed, because everything is there already"
    return Effect(
        action=f"{operation} {', '.join(packages)} with {manager}",
        expected=(
            f"{', '.join(packages)} {'is' if len(packages) == 1 else 'are'} "
            f"{'' if install else 'no longer '}on the list of installed packages"
        ),
        undo=undo,
        check=check,
        undo_now=undo_now,
    )


def _detail(arguments: dict[str, Any]) -> Label | None:
    try:
        names = ", ".join(check_names(arguments.get("packages")))
    except ToolInputError:
        return None
    operation = arguments.get("operation")
    if operation not in OPERATIONS:
        return None
    done = {"install": "installed", "remove": "removed"}[operation]
    return Label(f"checking what it takes to {operation} {names}", f"{done} {names}")


TOOL = ChangeTool(
    name="system_packages",
    description=(
        "Install or remove packages from the repositories set up on this computer, with dnf or "
        "apt. The person sees everything that would be installed or removed, and it happens only "
        "if they say yes. Needs exact names, which find_software returns."
    ),
    progress="checking a change to the installed packages",
    finished="changed the installed packages",
    detail=_detail,
    input_schema={
        "type": "object",
        "properties": {
            "operation": {"type": "string", "enum": list(OPERATIONS)},
            "packages": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": MAX_PACKAGES,
                "description": 'For example ["vlc"].',
            },
            "reason": REASON,
        },
        "required": ["operation", "packages", "reason"],
        "additionalProperties": False,
    },
    plan=system_packages,
    effect=_changed,
)
