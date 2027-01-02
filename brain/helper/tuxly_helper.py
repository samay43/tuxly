#!/usr/bin/python3 -I
"""The only part of Tuxly that runs as root.

It is installed as /usr/local/libexec/tuxly-helper and started through pkexec, so the system asks
for the password and neither this program nor the rest of Tuxly ever sees it.

It reads one request as JSON from standard input, does that one thing, and prints the result as
JSON. It trusts nothing it is sent: everything is checked here again, whatever Tuxly checked
before. It uses only Python's standard library, and works with Python 3.10 and newer.
"""

import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import syslog
import tempfile
import time
import urllib.request
from pathlib import Path

# Raise this when the requests change. Tuxly then asks for the helper to be installed again.
VERSION = 4
MAX_REQUEST_BYTES = 1024 * 1024
MAX_FILE_BYTES = 64 * 1024
MAX_OUTPUT_CHARS = 8000
MAX_PACKAGES = 20
COMMAND_TIMEOUT = 120
# Stopping a package manager halfway can break the system, so this is only a last resort.
PACKAGE_TIMEOUT = 2 * 60 * 60

BACKUPS = Path("/var/backups/tuxly")
# One folder in there: when it was made, and a random end.
BACKUP_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[a-z0-9_]{8}")
# Tuxly offers to undo a change for 90 days, so nothing that is still offered is deleted.
KEEP_BACKUPS_S = 100 * 24 * 60 * 60
ENVIRONMENT = {
    "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
    "HOME": "/root",
    "LC_ALL": "C.UTF-8",
    "DEBIAN_FRONTEND": "noninteractive",
}


class Refused(Exception):
    """The request is not allowed."""


class NoRoom(Refused):
    """A new kernel doesn't fit."""


class Failed(Exception):
    """The request is allowed, but didn't work."""


class Unfinished(Exception):
    """Something was changed, or still is, and nobody knows yet whether all is well.

    Once a change has begun, nothing may end as Refused, because that means that nothing was done.
    """


def find_program(name):
    return shutil.which(name, path=ENVIRONMENT["PATH"])


def execute(argv, timeout=COMMAND_TIMEOUT):
    """Run a command without a shell, however it ends. Raises Failed if it can't run."""
    try:
        return subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            env=ENVIRONMENT,
            cwd="/",
            timeout=timeout,
            # Ctrl+C in Tuxly must not reach a package manager in the middle of its work.
            start_new_session=True,
            check=False,
        )
    except FileNotFoundError:
        raise Failed(f"{argv[0]} is not installed.") from None
    except subprocess.TimeoutExpired:
        raise Failed(f"{argv[0]} did not finish within {timeout} seconds.") from None


def look(argv, timeout=COMMAND_TIMEOUT):
    """Run a command that changes nothing. Returns its exit code, output and error messages."""
    try:
        done = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=ENVIRONMENT,
            cwd="/",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        raise Refused(f"{argv[0]} is not installed.") from None
    except subprocess.TimeoutExpired:
        raise Refused(f"{argv[0]} did not answer within {timeout} seconds.") from None
    return done.returncode, done.stdout, done.stderr.strip()[-2000:]


def run(argv, timeout=COMMAND_TIMEOUT):
    """Run a command and return its output. Raises Failed if it fails."""
    done = execute(argv, timeout)
    output = done.stdout.strip()[-MAX_OUTPUT_CHARS:]
    if done.returncode != 0:
        raise Failed(f"{argv[0]} exited with code {done.returncode}.\n{output}")
    return output


# Packages


# No "/" or ":" keeps out files and web addresses, and no "*" or "@" keeps out whole groups.
PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9+._-]{0,127}")


def check_packages(packages):
    if not isinstance(packages, list) or not 1 <= len(packages) <= MAX_PACKAGES:
        raise Refused(f"packages must be a list of 1 to {MAX_PACKAGES} names.")
    for name in packages:
        # apt reads a "-" at the end as "remove this one instead".
        if not isinstance(name, str) or not PACKAGE.fullmatch(name) or name.endswith("-"):
            raise Refused("A package name is not valid.")


def require_exact_names(packages, known):
    """apt treats a name it doesn't know as a pattern, which could match many packages."""
    for name in packages:
        if not known(name):
            raise Failed(f"There is no package called {name}.")


def apt_knows(name):
    return name in run(["apt-cache", "pkgnames", name]).splitlines()


def is_installed(name):
    if find_program("dnf"):
        query = ["rpm", "-q", "--", name]
    else:
        query = ["dpkg-query", "-W", "--", name]
    try:
        run(query)
    except Failed:
        return False
    return True


def package_manager():
    for name in ("dnf", "apt-get"):
        if find_program(name):
            return name
    raise Failed("This distribution is not supported yet.")


# So that the computer doesn't fall asleep or turn off meanwhile, and so that logging out doesn't
# take the package manager with it: in a scope of its own, it is no longer a part of the session.
KEEP_GOING = [
    "systemd-run", "--scope", "--quiet", "--collect",
    "systemd-inhibit", "--what=shutdown:sleep:idle:handle-lid-switch", "--mode=block",
    "--who=Tuxly", "--why=Software is being installed or removed",
]  # fmt: skip


def change_packages(argv):
    """Let the package manager change something. Nothing here ever stops it halfway."""
    # Only where systemd runs the system, which is not the case in a container.
    keep_going = KEEP_GOING if os.path.isdir("/run/systemd/system") else []
    # Into a file, because writing to a pipe would end it once nobody is there to read.
    with tempfile.TemporaryFile() as output:
        try:
            process = subprocess.Popen(
                [*keep_going, *argv],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                env=ENVIRONMENT,
                cwd="/",
                start_new_session=True,
            )
        except FileNotFoundError as error:
            raise Failed(f"{error.filename} is not installed.") from None
        try:
            code = process.wait(PACKAGE_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise Unfinished(
                f"{argv[0]} is still running after {PACKAGE_TIMEOUT // 3600} hours. Tuxly doesn't "
                "stop it, because that could break the system, but no longer waits for it."
            ) from None
        output.seek(0)
        text = output.read().decode("utf-8", "replace").strip()[-MAX_OUTPUT_CHARS:]
    if code != 0:
        raise Failed(f"{argv[0]} exited with code {code}.\n{text}")
    return text


# The headings that dnf puts above what it would bring. It also lists what it skips, for example.
DNF_INCOMING = ("Installing", "Upgrading", "Downgrading", "Reinstalling")


def parse_changes(manager, output):
    """What a preview says: "+ name version" for what would come, "- name version" for what goes.

    Tuxly makes the same list from what it shows to the user, so that the two can be compared.
    """
    incoming, removed, replaced = {}, [], []
    kind = ""
    for line in output.splitlines():
        words = line.split()
        if manager != "dnf":
            if found := re.match(r"Inst (\S+) (?:\[\S+\] )?\((\S+) ", line):
                incoming[found[1]] = f"+ {found[1]} {found[2]}"
            elif words[:1] == ["Remv"]:
                removed.append(f"- {words[1]} {''.join(words[2:3]).strip('[]')}")
        elif line.endswith(":"):
            kind = words[0].rstrip(":")
        elif not line.startswith(" ") or not words:
            continue
        elif kind == "Removing":
            removed.append(dnf_removed(words))
        elif kind in DNF_INCOMING and words[0] == "replacing" and len(words) > 1:
            replaced.append(dnf_removed(words[1:]))
        elif kind in DNF_INCOMING and len(words) > 3:
            incoming[words[0], words[1]] = f"+ {words[0]} {words[2]}.{words[1]}"
    if manager == "dnf":
        # Most of them are the older version of the same package. The others are gone afterwards. So
        # is a kernel, if dnf is set up to have only one of them.
        names = {name for name, _ in incoming}
        for change in replaced:
            name = change.split(" ")[1]
            if name not in names or DNF_NEEDED.fullmatch(name):
                removed.append(change)
    return sorted([*incoming.values(), *removed])


def dnf_removed(words):
    version = f"{words[2]}.{words[1]}" if len(words) > 2 else ""
    return f"- {words[0]} {version}"


def preview(manager, arguments):
    """Ask the package manager what would change. This changes nothing."""
    option = "--assumeno" if manager == "dnf" else "--simulate"
    code, output, problem = look([manager, option, *arguments], PACKAGE_TIMEOUT)
    # dnf ends with an error here, because --assumeno answers no.
    if code != 0 and not (manager == "dnf" and "Transaction Summary:" in output):
        raise Refused(f"{manager} can't say what would change.\n{problem or output[-2000:]}")
    return parse_changes(manager, output)


def install_packages(packages, changes):
    """`changes` is all that the user has seen, and nothing else is done."""
    check_packages(packages)
    check_changes(changes)
    manager = package_manager()
    if manager == "apt-get":
        require_exact_names(packages, apt_knows)
    return make_changes(manager, ["install", *packages], changes)


def remove_packages(packages, changes):
    check_packages(packages)
    check_changes(changes)
    require_exact_names(packages, is_installed)
    manager = package_manager()
    planned = preview(manager, ["remove", *packages])
    require_same(planned, changes)
    guard_kernels(manager, planned)
    return change_and_check([manager, "-y", "remove", *packages], planned)


def make_changes(manager, arguments, changes, check=None, options=()):
    """Let the package manager do this, if it still brings and removes what the user has seen."""
    # dnf has lists of its own for root, which can be older than those that the user saw.
    planned = preview(manager, ["--refresh", *arguments] if manager == "dnf" else arguments)
    require_same(planned, changes)
    if check:
        check(planned)
    guard_kernels(manager, planned)
    # From the lists of a moment ago, so that nothing newer can slip in.
    options = ["--setopt=cacheonly=metadata"] if manager == "dnf" else options
    return change_and_check([manager, "-y", *options, *arguments], planned)


# Updates

MAX_CHANGES = 5000
CHANGE = re.compile(r"[+-] [A-Za-z0-9][A-Za-z0-9+._:-]{0,255} [A-Za-z0-9+._:~^-]{0,255}")
# dnf usually removes the oldest kernel when a new one comes. That could be the only one to fall
# back on, before anybody knows whether the new one starts. 0 means that it keeps all of them. This
# is only for one command, and dnf's own settings stay.
UPGRADE = {
    "dnf": ["--setopt=installonly_limit=0", "upgrade"],
    "apt-get": ["upgrade", "--with-new-pkgs"],
}
# For a computer whose /boot has no room for one more. Without its last option, apt leaves out what
# would need a new package, and every version of the kernel is one.
UPGRADE_WITHOUT_KERNEL = {
    "dnf": ["--setopt=installonly_limit=0", "--exclude=kernel*", "upgrade"],
    "apt-get": ["upgrade"],
}
# Nobody is there to answer when a package has a new version of a config file that the user has
# changed, and apt would stop in the middle. The user's file stays, with the new one next to it.
APT_KEEPS_CONFIG = [
    "-o",
    "Dpkg::Options::=--force-confdef",
    "-o",
    "Dpkg::Options::=--force-confold",
]


def check_changes(approved):
    if not isinstance(approved, list) or not 1 <= len(approved) <= MAX_CHANGES:
        raise Refused(f"changes must be a list of 1 to {MAX_CHANGES} changes.")
    if not all(isinstance(change, str) and CHANGE.fullmatch(change) for change in approved):
        raise Refused("A change is not valid.")


def require_same(planned, approved):
    """Never do anything else than what the user has seen."""
    if planned == sorted(approved):
        return
    different = sorted(set(planned) ^ set(approved))
    raise Refused(
        "This is not what was approved any more, so it has to be shown again. Different now: "
        f"{', '.join(different[:10])}{' and more' if len(different) > 10 else ''}."
    )


def refresh_packages():
    """dnf does this by itself when its lists are old."""
    if package_manager() != "apt-get":
        raise Refused("Only apt needs this.")
    return download_lists()


# "Err:1 http://archive.ubuntu.com/ubuntu resolute InRelease", and a warning with the whole address
UNREACHED = re.compile(r"^(?:Err:\d+|[WE]: Failed to fetch) (\S+?)(?:/dists/\S*)?(?: |$)", re.M)


def download_lists():
    """apt only warns about a source that didn't answer, keeps its old list, and calls it done."""
    done = execute(["apt-get", "-o", "APT::Update::Error-Mode=any", "update"], PACKAGE_TIMEOUT)
    output = done.stdout.strip()[-MAX_OUTPUT_CHARS:]
    if sources := sorted(set(UNREACHED.findall(output))):
        raise Unfinished(
            f"NOT all lists of packages could be downloaded, so they may be old. No answer from: "
            f"{', '.join(sources[:10])}. Is there an internet connection?"
        )
    if done.returncode != 0:
        raise Failed(f"apt-get exited with code {done.returncode}.\n{output}")
    return output


def upgrade_packages(changes, without_kernel):
    check_changes(changes)
    if not isinstance(without_kernel, bool):
        raise Refused("without_kernel must be true or false.")
    manager = package_manager()
    arguments = (UPGRADE_WITHOUT_KERNEL if without_kernel else UPGRADE)[manager]
    return make_changes(
        manager,
        arguments,
        changes,
        lambda planned: check_update(manager, planned, without_kernel),
        APT_KEEPS_CONFIG,
    )


# Kernels
#
# Without a kernel that works, the computer doesn't start any more. So whatever Tuxly or an old plan
# says, all of this is worked out again from the system as it is right before the change.
# tools/kernels.py has the same rules, for what the user is shown. tests/kernel_cases.py has the
# cases that both have to pass, so change them together.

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


def running_kernel():
    return os.uname().release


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


def installed_kernels(manager):
    """The lines about packages that can belong to a kernel."""
    code, output, problem = look(KERNEL_QUERIES[manager])
    if code != 0 and "no packages found" not in problem:
        raise Refused(f"The installed kernels can't be listed. {problem}")
    return output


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


def kernel_owners(manager):
    if not (files := own_files(running_kernel())):
        return set()
    _, output, problem = look([*OWNER_QUERIES[manager], *files])
    return read_owners(manager, output, problem)


def guard_kernels(manager, changes):
    lost, new = lost_kernels(manager, changes)
    if any(change.startswith("- ") for change in changes):
        output = installed_kernels(manager) if lost else ""
        owners = kernel_owners(manager)
        check_kernels(manager, changes, output, running_kernel(), boot_files, owners)
    check_boot_room(len(new), running_kernel())


def kernels_afterwards(manager, text, problem=None):
    """The installed kernels, once packages were changed."""
    try:
        return read_kernels(manager, installed_kernels(manager))
    except Refused as error:
        did = "may have changed" if problem else "has changed"
        raise Unfinished(
            f"{problem or text}\n{manager} {did} packages, but it is NOT KNOWN whether the "
            f"kernels are complete. Don't restart before that is checked. {error}"
        ) from None


def change_and_check(argv, planned):
    """Change packages, and look afterwards whether the computer can still start."""
    manager = package_manager()
    running = running_kernel()
    before = boot_files(running)
    new = lost_kernels(manager, planned)[1]
    text, problem = "", None
    try:
        text = change_packages(argv)
    except Failed as error:
        problem = error
    damaged = [] if before <= boot_files(running) else [running]
    unknown = []
    if new:
        own = kernels_afterwards(manager, text, problem)
        # After a failure, a new one that didn't come at all is no danger.
        there = [release for release in sorted(new) if release in own]
        damaged += [release for release in there if not is_whole(release, running, boot_files)]
        unknown = [] if problem else sorted(new - own.keys())
    if damaged:
        raise (Failed if problem else Unfinished)(
            # Last, because the start of a long text can be cut.
            f"{problem or text}\nDON'T RESTART YET. The kernel {', '.join(damaged)} is incomplete, "
            f"so the computer might not start. A full {BOOT} can be the reason."
        )
    if problem:
        raise problem
    if unknown:
        # A variant, or one that somebody else made. Its files can have other names.
        text += f"\nNOT CHECKED: whether the new kernel {', '.join(unknown)} is complete."
    return text


def remove_kernels(releases, changes):
    """`releases` and `changes` are what the user has seen. Both have to be true still."""
    check_changes(changes)
    if not isinstance(releases, list) or not all(isinstance(each, str) for each in releases):
        raise Refused("releases must be a list of kernel versions.")
    manager = package_manager()
    running = running_kernel()
    keep, old = sort_kernels(manager, installed_kernels(manager), running, boot_files)
    if sorted(old) != sorted(releases):
        raise Refused(f"The old kernels are now {', '.join(sorted(old))}, so ask again.")
    packages = sorted({package for release in old for package in old[release]})
    arguments = [*REMOVE_KERNELS[manager], *packages]
    planned = preview(manager, arguments)
    require_same(planned, changes)
    if strange := other_changes(manager, planned, old):
        raise Refused(f"This would also change something else: {', '.join(strange[:10])}.")
    guard_kernels(manager, planned)
    before = {release: boot_files(release) for release in keep}
    text = change_packages([manager, "-y", *arguments])
    own = kernels_afterwards(manager, text)
    damaged = [each for each in keep if each not in own or not before[each] <= boot_files(each)]
    if damaged:
        raise Unfinished(
            f"{text}\nDON'T RESTART YET. After this, something is missing of {', '.join(damaged)}, "
            "which had to stay."
        )
    return text


# Cleaning up

LOGS_TO_KEEP = "200M"


def clean_package_cache():
    if package_manager() == "dnf":
        return run(["dnf", "clean", "packages"])
    return run(["apt-get", "clean"])


def shrink_logs():
    """Only what journald has already put away. The newest entries are always there still."""
    return run(["journalctl", f"--vacuum-size={LOGS_TO_KEEP}"])


# Vendor repositories
#
# Whoever controls a repository can put anything on the system, so only these can be added. The
# addresses are the vendors' own. The fingerprints are published at
# https://www.google.com/linuxrepositories/ and in Microsoft's documentation on package signing.

MAX_KEY_BYTES = 100_000
REPOSITORIES = {
    "vscode": {
        "key_url": "https://packages.microsoft.com/keys/microsoft.asc",
        "fingerprint": "BC528686B50D79E339D3721CEB3E94ADBE1229CF",
        "dnf": (
            "/etc/yum.repos.d/vscode.repo",
            "/etc/pki/rpm-gpg/RPM-GPG-KEY-microsoft",
            "[code]\n"
            "name=Visual Studio Code\n"
            "baseurl=https://packages.microsoft.com/yumrepos/vscode\n"
            "enabled=1\n"
            "autorefresh=1\n"
            "type=rpm-md\n"
            "gpgcheck=1\n"
            "gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-microsoft\n",
        ),
        "apt": (
            "/etc/apt/sources.list.d/vscode.sources",
            "/usr/share/keyrings/microsoft.gpg",
            "Types: deb\n"
            "URIs: https://packages.microsoft.com/repos/code\n"
            "Suites: stable\n"
            "Components: main\n"
            "Architectures: amd64,arm64,armhf\n"
            "Signed-By: /usr/share/keyrings/microsoft.gpg\n",
        ),
    },
    "chrome": {
        "key_url": "https://dl.google.com/linux/linux_signing_key.pub",
        "fingerprint": "EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796",
        "dnf": (
            "/etc/yum.repos.d/google-chrome.repo",
            "/etc/pki/rpm-gpg/RPM-GPG-KEY-google",
            "[google-chrome]\n"
            "name=google-chrome\n"
            "baseurl=https://dl.google.com/linux/chrome/rpm/stable/$basearch\n"
            "enabled=1\n"
            "gpgcheck=1\n"
            "gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-google\n",
        ),
        "apt": (
            "/etc/apt/sources.list.d/google-chrome.sources",
            "/usr/share/keyrings/google-chrome.gpg",
            "Types: deb\n"
            "URIs: https://dl.google.com/linux/chrome/deb/\n"
            "Suites: stable\n"
            "Components: main\n"
            "Architectures: amd64\n"
            "Signed-By: /usr/share/keyrings/google-chrome.gpg\n",
        ),
    },
}


def download_key(url):
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            key = response.read(MAX_KEY_BYTES + 1)
    except (OSError, ValueError) as error:
        raise Failed(f"Could not download the signing key: {error}") from None
    if len(key) > MAX_KEY_BYTES:
        raise Failed("The signing key is too large.")
    return key


def checked_key(url, fingerprint, armored):
    """Download a signing key and return it, if it is exactly the one that is expected."""
    key = download_key(url)
    with tempfile.TemporaryDirectory(prefix="tuxly-key-") as folder:
        source = os.path.join(folder, "key")
        with open(source, "wb") as file:
            file.write(key)
        gpg = ["gpg", "--batch", "--homedir", folder]
        found = []
        previous = None
        for line in run([*gpg, "--show-keys", "--with-colons", source]).splitlines():
            fields = line.split(":")
            # The line after "pub" has the fingerprint of the main key. Subkeys are signed by it.
            if fields[0] == "fpr" and previous == "pub":
                found.append(fields[9])
            previous = fields[0]
        if found != [fingerprint]:
            raise Failed("The signing key is not the expected one, so nothing was changed.")
        if armored:
            return key
        target = os.path.join(folder, "key.gpg")
        run([*gpg, "--output", target, "--dearmor", source])
        with open(target, "rb") as file:
            return file.read()


def add_repository(name):
    if not isinstance(name, str) or name not in REPOSITORIES:
        raise Refused("This repository is not on the list of reviewed ones.")
    repository = REPOSITORIES[name]
    if find_program("dnf"):
        manager = "dnf"
    elif find_program("apt-get"):
        manager = "apt"
    else:
        raise Failed("This distribution is not supported yet.")
    path, key_path, content = repository[manager]
    key = checked_key(repository["key_url"], repository["fingerprint"], manager == "dnf")
    current = {file: read_current(file) for file in (key_path, path)}
    put_file(key_path, key, current[key_path])
    _, backup = put_file(path, content.encode(), current[path])
    if manager == "apt":
        try:
            download_lists()
        except (Failed, Unfinished) as error:
            raise Unfinished(f"Added {path}. {error}") from None
    message = f"Added {path}, with its signing key in {key_path}."
    return {"message": message, "backup": backup and str(backup)}


# Services

OPERATIONS = ("start", "stop", "restart", "enable", "disable")
# Always with the ending, so a target such as poweroff.target can't be meant.
SERVICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,127}\.(?:service|socket|timer)")
# These open a root shell, or turn the computer off.
FORBIDDEN_SERVICES = re.compile(
    r"(?:debug-shell|emergency|rescue|"
    r"systemd-(?:poweroff|reboot|halt|kexec|soft-reboot|suspend.*|hibernate.*|hybrid-sleep))"
    r"\.service"
)


def change_service(operation, service):
    if operation not in OPERATIONS:
        raise Refused(f"operation must be one of: {', '.join(OPERATIONS)}.")
    if not isinstance(service, str) or not SERVICE.fullmatch(service):
        raise Refused("The service name is not valid.")
    if FORBIDDEN_SERVICES.fullmatch(service):
        raise Refused(f"{service} can't be changed through Tuxly.")
    return run(["systemctl", "--no-pager", operation, service])


# Files
#
# Being able to write any file as root is the same as being root, so only these can be written.
# Folders whose files can start programs are left out on purpose: systemd units, udev rules,
# modprobe.d (install lines), sysctl.d (core_pattern), cron, profile.d, sudoers and PAM.


HOSTS_ENTRY = re.compile(r"[0-9A-Fa-f.:]+(?:%[a-z0-9]+)?(?:\s+[A-Za-z0-9._-]+)+")


def check_hosts(new, old):
    for line in new.splitlines():
        entry = line.partition("#")[0].strip()
        if entry and not HOSTS_ENTRY.fullmatch(entry):
            raise Refused("/etc/hosts can only have comments, and addresses followed by names.")


def check_grub_settings(new, old):
    """This file is run as a shell script by root, so only plain settings may be added.

    Distributions ship lines that do run commands, so lines that are already there can stay.
    """
    existing = set(old.splitlines())
    plain = r"[A-Za-z0-9 _.,:=/@%+-]*"
    setting = re.compile(rf"GRUB_[A-Z0-9_]+=(?:\"{plain}\"|'{plain}'|{plain.replace(' ', '')})")
    for line in new.splitlines():
        # A "\" at the end of a comment or a line would join it with the next one.
        is_comment = re.fullmatch(r"\s*(?:#[^\\]*)?", line)
        if line not in existing and not is_comment and not setting.fullmatch(line):
            raise Refused(f"This line is not a plain GRUB setting: {line[:100]}")


def check_sections(*allowed):
    """For files in INI format: only allow these sections."""

    def check(new, old):
        section = None
        for line in new.splitlines():
            line = line.strip()
            if not line or line[0] in "#;":
                continue
            if line.startswith("["):
                section = line
                if not any(re.fullmatch(pattern, section) for pattern in allowed):
                    raise Refused(f"The section {section[:100]} can't be written.")
            elif section is None or "=" not in line:
                raise Refused("Every setting must be name=value, inside a section.")

    return check


FILES = [
    (re.compile(r"/etc/hosts"), check_hosts),
    (re.compile(r"/etc/default/grub"), check_grub_settings),
    (
        re.compile(r"/etc/NetworkManager/conf\.d/[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.conf"),
        check_sections(r"\[connection[A-Za-z0-9_.-]*\]", r"\[device[A-Za-z0-9_.-]*\]"),
    ),
    (
        re.compile(r"/etc/systemd/logind\.conf\.d/[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.conf"),
        check_sections(r"\[Login\]"),
    ),
]


def read_current(path):
    """Return the file's bytes, or None if it doesn't exist. Refuses links and special files."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        raise Refused(f"{path} is not an ordinary file.") from None
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise Refused(f"{path} is not an ordinary file.")
    with open(descriptor, "rb") as file:
        return file.read(MAX_FILE_BYTES + 1)


def digest(data):
    return None if data is None else hashlib.sha256(data).hexdigest()


def back_up(path, current):
    """Save how a file is now, also that there is none. Returns the new folder and the old file."""
    BACKUPS.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Always a new folder, readable only by root.
    folder = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=BACKUPS))
    target = None
    if current is not None:
        target = folder / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target, follow_symlinks=False)
        owner = os.lstat(path)
        os.chown(target, owner.st_uid, owner.st_gid)
    # Last, so a folder with a record is always complete.
    record = {"path": path, "existed": current is not None}
    (folder / "record.json").write_text(json.dumps(record))
    return folder, target


def delete_old_backups():
    """After a change. It is made, so a problem here must not look like one with the change."""
    oldest = time.time() - KEEP_BACKUPS_S
    with contextlib.suppress(OSError):
        for folder in BACKUPS.iterdir():
            if BACKUP_ID.fullmatch(folder.name) and folder.lstat().st_mtime < oldest:
                shutil.rmtree(folder, ignore_errors=True)


def check_for(path):
    """The check for what is written to this file, or None if Tuxly can't write it."""
    return next((check for pattern, check in FILES if pattern.fullmatch(path)), None)


def write_file(path, content, expected_sha256):
    """Replace a file, if it is still the one the user saw when approving.

    `expected_sha256` is the hash of the current content, or None for a new file.
    """
    if not isinstance(path, str):
        raise Refused("path must be text.")
    check = check_for(path)
    if check is None:
        raise Refused(f"{path[:200]} is not a file that Tuxly can write.")
    if not isinstance(content, str) or len(content.encode()) > MAX_FILE_BYTES:
        raise Refused(f"The content must be text of at most {MAX_FILE_BYTES} bytes.")
    if not all(char.isprintable() or char in "\n\t" for char in content):
        raise Refused("The content has characters that are not plain text.")

    current = read_current(path)
    if current is not None and len(current) > MAX_FILE_BYTES:
        raise Refused(f"{path} is too large.")
    if expected_sha256 != digest(current):
        raise Failed(f"{path} has changed since it was shown. Nothing was written.")
    check(content, "" if current is None else current.decode("utf-8", "replace"))

    folder, backup = put_file(path, content.encode(), current)
    delete_old_backups()
    return {"message": f"Wrote {path}.", "backup": backup and str(backup), "undo": folder.name}


def restore_file(undo, current_sha256, old_sha256):
    """Put a file back as it was before a change, or remove it if it didn't exist.

    `undo` is the name of the folder that was made for that change. Which file it is, and what was
    in it, comes only from there, where only root can write. The hashes are those of what the user
    saw when approving: the content now, and the one that comes back. None stands for no file.
    """
    if not isinstance(undo, str) or not BACKUP_ID.fullmatch(undo):
        raise Refused("The name of the backup is not valid.")
    folder = BACKUPS / undo
    try:
        record = json.loads((folder / "record.json").read_text())
    except (FileNotFoundError, ValueError):
        raise Refused("This backup doesn't exist any more, or is not complete.") from None
    path = record["path"]
    if check_for(path) is None:
        raise Refused(f"{path} is not a file that Tuxly can write.")
    backup = folder / path.lstrip("/") if record["existed"] else None
    old = backup and read_current(backup)
    if backup and old is None:
        raise Refused("The old version is missing in this backup.")
    if old_sha256 != digest(old):
        raise Refused("The old version is not the one that was shown.")
    current = read_current(path)
    if current_sha256 != digest(current):
        raise Failed(f"{path} has changed since it was shown. Nothing was restored.")
    if backup:
        # Its content is not checked like a new one, because it was there before Tuxly's change.
        folder, replaced = put_file(path, old, current, like=backup)
        message = f"Restored {path}."
    elif current is None:
        raise Refused(f"{path} is gone already.")
    else:
        folder, replaced = back_up(path, current)
        os.unlink(path)
        message = f"Removed {path}."
    return {"message": message, "backup": replaced and str(replaced), "undo": folder.name}


def put_file(path, data, current, like=None):
    """Write a file, after a backup. Returns what `back_up` does.

    `current` is what it holds now, or None. The owner, the permissions and the SELinux label are
    those of the file `like`, or stay as they are.
    """
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        os.makedirs(folder, mode=0o755)
    saved = back_up(path, current)
    if like is None and current is not None:
        like = path
    # Written next to the file and then renamed, so there is never a half-written one.
    descriptor, temporary = tempfile.mkstemp(dir=folder, prefix=".tuxly-")
    try:
        with open(descriptor, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if like is None:
            os.chmod(temporary, 0o644)
        else:
            owner = os.lstat(like)
            os.chown(temporary, owner.st_uid, owner.st_gid)
            # Also copies the SELinux label.
            shutil.copystat(like, temporary)
            os.utime(temporary)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise
    return saved


# Disk health
#
# These options only read. There is none that starts a test or changes a setting. smartctl is asked
# to leave a disk alone that sleeps, and then ends with code 3. Some disks may still wake up, above
# all over USB, because finding out what kind of disk it is can be enough for that.

# Whole SATA, SAS, USB and NVMe disks, not their partitions.
DISK = re.compile(r"sd[a-z]{1,3}|nvme[0-9]{1,3}n[0-9]{1,3}")
SMARTCTL = (
    "smartctl",
    "--json=c",
    "--quietmode=noserial",
    "--nocheck=standby,3",
    "--info",
    "--health",
    "--attributes",
    "--log=error",
    "--log=selftest",
)
# What is passed on. A serial number or another ID of the disk is never among it, also if a version
# of smartctl prints one where nobody expects it.
HEALTH_FIELDS = {
    "smartctl": {"messages": [{"string": str}]},
    "smart_support": {"available": bool, "enabled": bool},
    "smart_status": {"passed": bool},
    "temperature": {"current": int},
    "power_on_time": {"hours": int},
    "ata_smart_attributes": {
        "table": [{"id": int, "name": str, "when_failed": str, "raw": {"string": str}}]
    },
    "ata_smart_error_log": {"summary": {"count": int}},
    "nvme_smart_health_information_log": {
        "critical_warning": int,
        "percentage_used": int,
        "media_errors": int,
    },
    "scsi_grown_defect_list": int,
}


def pick(value, wanted):
    """The parts of a report that `wanted` names, if they have the right type. Otherwise None."""
    if isinstance(wanted, dict):
        if not isinstance(value, dict):
            return None
        picked = {name: pick(value.get(name), part) for name, part in wanted.items()}
        return {name: part for name, part in picked.items() if part is not None}
    if isinstance(wanted, list):
        return [pick(part, wanted[0]) for part in value[:256]] if isinstance(value, list) else None
    if type(value) is not wanted:
        return None
    return value[:200] if wanted is str else value


def current_disks():
    return os.listdir("/sys/block")


def read_disk_health(disk):
    if not isinstance(disk, str) or not DISK.fullmatch(disk):
        raise Refused("The name of the disk is not valid.")
    if disk not in current_disks():
        raise Refused(f"There is no disk {disk} now.")
    done = execute([*SMARTCTL, f"/dev/{disk}"])
    try:
        report = json.loads(done.stdout)
    except (ValueError, RecursionError):
        raise Failed("smartctl gave no answer that can be read.") from None
    return json.dumps({"exit_status": done.returncode, "report": pick(report, HEALTH_FIELDS)})


# Other commands that need root. They take no arguments.


def rebuild_boot_menu():
    if find_program("update-grub"):
        return run(["update-grub"])
    return run(["grub2-mkconfig", "-o", "/boot/grub2/grub.cfg"])


def reload_services():
    return run(["systemctl", "daemon-reload"])


# The name of each action, what does it, and exactly which fields it takes.
ACTIONS = {
    "install_packages": (install_packages, {"packages", "changes"}),
    "remove_packages": (remove_packages, {"packages", "changes"}),
    "refresh_packages": (refresh_packages, set()),
    "upgrade_packages": (upgrade_packages, {"changes", "without_kernel"}),
    "remove_kernels": (remove_kernels, {"releases", "changes"}),
    "clean_package_cache": (clean_package_cache, set()),
    "shrink_logs": (shrink_logs, set()),
    "add_repository": (add_repository, {"name"}),
    "change_service": (change_service, {"operation", "service"}),
    "write_file": (write_file, {"path", "content", "expected_sha256"}),
    "restore_file": (restore_file, {"undo", "current_sha256", "old_sha256"}),
    "read_disk_health": (read_disk_health, {"disk"}),
    "rebuild_boot_menu": (rebuild_boot_menu, set()),
    "reload_services": (reload_services, set()),
}


def handle(text):
    """Do what the request says and return the reply."""
    try:
        request = json.loads(text)
    except (ValueError, RecursionError):
        raise Refused("The request is not valid JSON.") from None
    if not isinstance(request, dict):
        raise Refused("The request must be an object.")
    if request.pop("version", None) != VERSION:
        return {"status": "outdated", "message": f"This helper has version {VERSION}."}
    name = request.pop("action", None)
    if not isinstance(name, str) or name not in ACTIONS:
        raise Refused("Unknown action.")
    function, fields = ACTIONS[name]
    if set(request) != fields:
        raise Refused(f"{name} takes exactly these fields: {sorted(fields)}.")
    # The log shows what was asked, but never the content of a file.
    shown = {key: value for key, value in request.items() if key != "content"}
    log(f"user {os.environ.get('PKEXEC_UID')} asked for {name} {json.dumps(shown)[:500]}")
    result = function(**request)
    return {"status": "ok", **(result if isinstance(result, dict) else {"message": result})}


def log(message):
    syslog.syslog(syslog.LOG_AUTHPRIV | syslog.LOG_NOTICE, message)


def main():
    if os.geteuid() != 0 or "PKEXEC_UID" not in os.environ:
        print("This is a part of Tuxly, and is only started through pkexec.", file=sys.stderr)
        return 2
    if len(sys.argv) != 1:
        print("This program takes no arguments.", file=sys.stderr)
        return 2
    os.umask(0o022)
    syslog.openlog("tuxly-helper")
    # Once approved, finish the change even if Tuxly is closed.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    data = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
    try:
        if len(data) > MAX_REQUEST_BYTES:
            raise Refused("The request is too large.")
        reply = handle(data.decode("utf-8", "replace"))
    except Refused as error:
        reply = {"status": "refused", "message": str(error)}
    except (Failed, OSError) as error:
        reply = {"status": "failed", "message": str(error)}
    except Unfinished as error:
        reply = {"status": "unfinished", "message": str(error)}
    log(f"result: {reply['status']}")
    print(json.dumps(reply))
    return 0


if __name__ == "__main__":
    sys.exit(main())
