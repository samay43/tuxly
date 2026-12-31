"""Which kernels are old, and which have to stay.

Without a kernel that works, the computer doesn't start any more. The root helper has a copy of
everything between the two lines below, and works it out again right before it removes one, so that
neither a model nor an old plan has to be trusted. Change both together: a test compares them, and
tests/kernel_cases.py has the cases that both have to pass.
"""

import os
import platform
import re

from .base import ToolRefused as Refused
from .runner import run_command


class NoRoom(Refused):
    """A new kernel doesn't fit."""


# --- The same as in helper/tuxly_helper.py ---

FEDORA = "Fedora Project"
APT_MAKERS = ("<kernel-team@lists.ubuntu.com>", "<debian-kernel@lists.debian.org>")
# The packages of one version of Fedora's kernel. Not its variants, such as kernel-debug-core.
DNF_PARTS = re.compile(
    r"kernel(-core|-modules(-core|-extra|-internal)?|-devel(-matched)?|-uki-virt(-addons)?)?"
)
# What holds a kernel, from anyone and in any variant, and what it can't start without.
DNF_KERNEL = re.compile(r"kernel(-\S+)?-core(?<!-modules-core)")
DNF_NEEDED = re.compile(r"kernel(-\S+)?-(core|modules)")
APT_KERNEL = re.compile(r"linux-image-(?:unsigned-)?(\d\S*)(?<!-dbg)(?<!-dbgsym)")
APT_NEEDED = re.compile(r"linux-(?:image|modules)-(?:unsigned-|extra-)?(\d\S*)")
# Who made the running kernel, whatever the name of its package is.
OWN_FILES = (
    "/usr/lib/modules/{}/vmlinuz",
    "/usr/lib/modules/{}/modules.builtin",
    "/lib/modules/{}/modules.builtin",
    "/boot/vmlinuz-{}",
)
OWNER_QUERIES = {
    "dnf": ["rpm", "-qf", "--queryformat"]
    + ["%{NAME} %{EPOCHNUM}:%{VERSION}-%{RELEASE}.%{ARCH}\\n"],
    "apt-get": ["dpkg-query", "--search"],
}
BOOT = "/boot"
# In case the running kernel has no files there, so that nothing can be compared.
USUAL_KERNEL_SIZE = 150 * 1024 * 1024
BOOT_FILES = (
    "/boot/vmlinuz-{}",
    "/boot/initramfs-{}.img",
    "/boot/initrd.img-{}",
    "/lib/modules/{}/vmlinuz",
    "/lib/modules/{}/modules.dep",
)
KERNEL_QUERIES = {
    "dnf": ["rpm", "-qa", "--queryformat"]
    + ["%{NAME}\\t%{VERSION}-%{RELEASE}.%{ARCH}\\t%{VENDOR}\\n", "kernel*"],
    "apt-get": ["dpkg-query", "--show"]
    + ["--showformat=${Package}\\t${db:Status-Status}\\t${Maintainer}\\n", "linux-*"],
}


def boot_files(release):
    """Which of its files are there, and not empty."""
    there = set()
    for file in BOOT_FILES:
        try:
            if os.stat(file.format(release)).st_size > 0:
                there.add(file)
        except OSError:
            pass
    return there


def read_kernels(manager, output):
    """The kernels that the distribution made, by version, each with its packages.

    One that someone else made is never removed, and doesn't count as a kernel to fall back on.
    """
    rows = [line.split("\t") for line in output.splitlines() if line.count("\t") == 2]
    if manager == "dnf":
        return {
            release: sorted(
                f"{name}-{version}"
                for name, version, maker in rows
                if version == release and maker == FEDORA and DNF_PARTS.fullmatch(name)
            )
            for release in {row[1] for row in rows if (row[0], row[2]) == ("kernel-core", FEDORA)}
        }
    names = {name: maker for name, status, maker in rows if status == "installed"}
    kernels = {found[1]: names[name] for name in names if (found := APT_KERNEL.fullmatch(name))}
    own = {}
    for release in kernels:
        if not kernels[release].endswith(APT_MAKERS):
            continue
        endings = [f"-{release}"]
        # Ubuntu's linux-headers-7.0.0-12 is shared by linux-headers-7.0.0-12-generic and others.
        shared = release.rpartition("-")[0]
        if re.search(r"-\d+$", shared) and not any(
            other.startswith(f"{shared}-") for other in kernels if other != release
        ):
            endings.append(f"-{shared}")
        own[release] = sorted(
            name
            for name in names
            if name.endswith(tuple(endings)) and names[name].endswith(APT_MAKERS)
        )
    return own


def kernel_age(release):
    """For sorting by version. A "~" comes before everything, as in 7.0~rc6."""
    return [-1 if part == "~" else int(part) for part in re.findall(r"~|\d+", release)]


def is_whole(release, running, files):
    """Is the kernel itself there, with every file that the running one has?"""
    there = files(release)
    return any("vmlinuz" in file for file in there) and files(running) <= there


def sort_kernels(manager, output, running, files):
    """Which kernels to keep, and the packages of each old one. Refuses if that is not certain."""
    own = read_kernels(manager, output)
    if running not in own:
        raise Refused(
            f"The running kernel, {running}, is not one of the installed kernels of this "
            "distribution, so it isn't certain which others are needed. If kernels were just "
            "updated or removed, restart first."
        )
    others = sorted((release for release in own if release != running), key=kernel_age)
    whole = [release for release in others if is_whole(release, running, files)]
    if not whole:
        raise Refused("There is no other complete kernel to fall back on, so all of them stay.")
    keep = [running, whole[-1]]
    # One that is newer than both could be in the middle of being installed.
    newest = max(kernel_age(release) for release in keep)
    old = {
        release: own[release]
        for release in others
        if release not in keep and kernel_age(release) < newest
    }
    if not old:
        raise Refused("There are no old kernels: only the running one and its fallback.")
    return keep, old


def lost_kernels(manager, changes):
    """The kernels that couldn't start any more after these changes, and those that would come."""
    lost, new = set(), set()
    for change in changes:
        sign, name, version = change.split(" ")
        if manager == "dnf":
            release = version.partition(":")[2]
            needed, kernel = DNF_NEEDED.fullmatch(name), DNF_KERNEL.fullmatch(name)
        else:
            needed, kernel = APT_NEEDED.fullmatch(name), APT_KERNEL.fullmatch(name)
            release = needed[1] if needed else ""
        if needed and not release:
            raise Refused(f"The version of {name} can't be read, so it isn't certain what goes.")
        if sign == "-" and needed:
            lost.add(release)
        elif sign == "+" and kernel:
            new.add(release)
    return lost, new


def own_files(release):
    """Files of this kernel that show whose it is. Not every distribution has all of them."""
    return [file for each in OWN_FILES if os.path.lexists(file := each.format(release))]


def read_owners(manager, output, problem):
    """The packages of the running kernel, as they are written in a list of changes."""
    # A kernel that somebody has put there without a package has no owner, and that is no failure.
    if not output.strip() and "no path found" not in problem:
        raise Refused(f"The packages of the running kernel can't be listed. {problem}")
    if manager == "dnf":
        return {line for line in output.splitlines() if len(line.split(" ")) == 2 and ":" in line}
    # "linux-image-7.0.0-12-generic, other:amd64: /boot/vmlinuz-7.0.0-12-generic"
    names = [line.rpartition(": /")[0] for line in output.splitlines()]
    return {name.partition(":")[0] for line in names for name in line.split(", ") if name}


def check_kernels(manager, changes, output, running, files, owners):
    """Refuse a change that takes the running kernel, or the last other one that works.

    One that would only come with this change doesn't count, because nobody knows yet whether the
    computer starts with it.
    """
    for change in changes:
        sign, name, version = change.split(" ")
        package = f"{name} {version}" if manager == "dnf" else name.partition(":")[0]
        if sign == "-" and package in owners:
            raise Refused(f"This would remove the running kernel, {running}, or a part of it.")
    lost, _ = lost_kernels(manager, changes)
    if not lost:
        return
    # The variants of Fedora's kernel have the same version as the usual one: 7.3.8-300+debug.
    if running in lost or running.partition("+")[0] in lost:
        raise Refused(f"This would remove the running kernel, {running}, or a part of it.")
    own = read_kernels(manager, output)
    left = {
        release for release in own.keys() - lost - {running} if is_whole(release, running, files)
    }
    # The running one can be gone from the disk already. Then it can't be started again either.
    needed = 1 if is_whole(running, running, files) else 2
    if len(left) < needed:
        raise Refused("This would remove a kernel that is needed to fall back on.")


REMOVE_KERNELS = {
    "dnf": ["remove", "--no-autoremove"],
    "apt-get": ["remove", "--no-auto-remove"],
}


def belongs_to(change, releases):
    """Is this the removal of something that is only there for one of these kernels?"""
    sign, name, version = change.split(" ")
    # A driver that was built for one kernel has the version of that in its name.
    return sign == "-" and any(
        version.partition(":")[2] == release or name.endswith(f"-{release}") for release in releases
    )


def check_update(manager, changes, without_kernel):
    """An update brings new kernels unless it is told not to, and leaves all the others alone."""
    lost, new = lost_kernels(manager, changes)
    if without_kernel and new:
        raise Refused(f"The kernel {', '.join(sorted(new))} was to be left out, but would come.")
    if lost:
        raise Refused(
            f"This update would remove the kernel {', '.join(sorted(lost))}, and an update must "
            "not remove any."
        )


def check_boot_room(count, running):
    """Refuse if the files of this many new kernels would not fit. One would then be incomplete."""
    if not count:
        return
    try:
        sizes = [
            os.lstat(os.path.join(BOOT, name)).st_size
            for name in os.listdir(BOOT)
            if running in name
        ]
        room = os.statvfs(BOOT)
    except OSError as error:
        raise Refused(f"It can't be checked whether a new kernel fits on {BOOT}: {error}") from None
    # The biggest file is written next to the old ones first, so it needs its room twice.
    needed = count * max(sum(sizes), USUAL_KERNEL_SIZE) + max(sizes, default=0)
    free = room.f_bavail * room.f_frsize
    if free < needed:
        raise NoRoom(
            f"{BOOT} has only {free // 1024**2} MiB free, and a new kernel needs about "
            f"{needed // 1024**2} MiB there. Otherwise it could be incomplete, and the computer "
            "might not start with it. Remove old kernels first. Tuxly has the action old_kernels "
            "for that."
        )


def other_changes(manager, changes, old):
    """What is not a part of these old kernels, and so must not go with them."""
    # On Ubuntu, the headers have a package for all flavours: linux-headers-7.0.0-9.
    shared = [release.rpartition("-")[0] for release in old] if manager == "apt-get" else []
    return [change for change in changes if not belongs_to(change, [*old, *shared])]


# --- Only here ---


def running_kernel() -> str:
    return platform.release()


def installed_kernels(manager: str) -> str:
    """The lines about packages that can belong to a kernel."""
    result = run_command(KERNEL_QUERIES[manager])
    if result.returncode != 0 and "no packages found" not in result.stderr:
        raise Refused(f"the installed kernels can't be listed. {result.note}")
    return result.stdout


def kernel_owners(manager: str) -> set[str]:
    if not (files := own_files(running_kernel())):
        return set()
    result = run_command([*OWNER_QUERIES[manager], *files])
    return read_owners(manager, result.stdout, result.stderr or result.note)


def guard_kernels(manager: str, changes: list[str]) -> None:
    """Refuse a change that takes a kernel that is needed. The helper asks the same again."""
    lost, new = lost_kernels(manager, changes)
    if any(change.startswith("- ") for change in changes):
        output = installed_kernels(manager) if lost else ""
        owners = kernel_owners(manager)
        check_kernels(manager, changes, output, running_kernel(), boot_files, owners)
    check_boot_room(len(new), running_kernel())
