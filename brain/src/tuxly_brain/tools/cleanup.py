"""Space that can be freed: measures it, and frees it after the user has approved.

Every action removes only what its card names. How much it freed is measured, before and after.
"""

import shlex
from collections.abc import Callable, Sequence
from fnmatch import fnmatchcase
from pathlib import Path
from typing import NamedTuple

from .base import Change, Effect, NotConfirmed, NothingDone, ToolFailed, ToolRefused
from .changing import CHANGE_TIMEOUT, home, shorten
from .kernels import (
    REMOVE_KERNELS,
    boot_files,
    guard_kernels,
    installed_kernels,
    other_changes,
    running_kernel,
    sort_kernels,
)
from .power import battery_warning
from .root_helper import ask_helper
from .runner import run_command, section
from .scan import SCAN_TIMEOUT_SECONDS, display_path, human_size, scan_note
from .space import folder_size, free_space, freed
from .system_packages import (
    as_changes,
    check_plan,
    installed_packages,
    package_manager,
    preview,
    some,
)
from .updates import REF, SCOPE_NAMES, SCOPES, installed_refs

SYSTEM = Path("/var")
# What `dnf clean packages` and `apt-get clean` empty.
CACHES = {
    "dnf": ("cache/libdnf5/*/packages",),
    "apt-get": ("cache/apt/archives",),
}
JOURNALS = ("log/journal", "../run/log/journal")
# The same as in the root helper, which has the command.
LOGS_TO_KEEP = 200 * 1024 * 1024
KERNEL_PLACES = (Path("/boot"), Path("/usr/lib/modules"))
GONE = "NOT POSSIBLE: what was removed is gone"


# Measuring


def _package_cache(manager: str) -> list[str]:
    return [str(path) for pattern in CACHES[manager] for path in sorted(SYSTEM.glob(pattern))]


def _old_logs() -> int:
    """The size of the logs that journald has put away. Only those can be removed."""
    total = 0
    for folder in JOURNALS:
        for file in (SYSTEM / folder).glob("*/*@*.journal*"):
            try:
                total += file.stat().st_blocks * 512
            except OSError:
                continue
    return total


class Runtime(NamedTuple):
    scope: str
    ref: str
    size: str


def _is_pinned(ref: str, patterns: Sequence[str]) -> bool:
    """A pattern is a ref of which the end can be missing, and parts can be empty or have a *."""
    parts = ref.split("/")
    for pattern in patterns:
        wanted = pattern.removeprefix("runtime/").split("/")
        wanted += [""] * (len(parts) - len(wanted))
        if all(fnmatchcase(part, want or "*") for part, want in zip(parts, wanted, strict=False)):
            return True
    return False


def unused_runtimes() -> list[Runtime]:
    """Runtimes that no app for all users or for this one needs. Raises ToolFailed if unsure."""
    rows = []
    pins: dict[str, list[str]] = {}
    for scope in SCOPES:
        result = run_command(["flatpak", "list", scope, "--columns=ref,runtime,size"])
        if result.returncode != 0:
            raise ToolFailed(f"The installed Flatpaks can't be listed. {result.note}")
        for line in result.stdout.splitlines():
            fields = [field.replace("\xa0", " ").strip() for field in line.split("\t")]
            if len(fields) != 3:
                raise ToolFailed("The installed Flatpaks can't be listed: the answer is not clear.")
            rows.append((scope, *fields))
        if not any(row[0] == scope for row in rows):
            # Nothing to remove. Flatpak would even want to set up this place first.
            pins[scope] = []
            continue
        result = run_command(["flatpak", "pin", scope])
        if result.returncode != 0:
            raise ToolFailed(f"The runtimes that have to stay can't be listed. {result.note}")
        pins[scope] = [line.split()[0] for line in result.stdout.splitlines() if line.split()]
    # An app of the user can use a runtime of the system.
    used = {runtime for _, ref, runtime, _ in rows if runtime != ref}
    return [
        Runtime(scope, ref, size)
        for scope, ref, _, size in rows
        # Add-ons such as org.gnome.Platform.Locale belong to a runtime and go with it.
        if ref.split("/")[0].endswith((".Platform", ".Sdk"))
        # One with a name that can't be read stays, and doesn't keep the others from going.
        and REF.fullmatch(ref)
        and ref not in used
        and not _is_pinned(ref, pins[scope])
    ]


def _folders(manager: str | None) -> str:
    trash, cache = (Path.home() / name for name in (".local/share/Trash", ".cache"))
    paths = [*(_package_cache(manager) if manager else []), str(trash), str(cache)]
    result = run_command(["du", "-x", "-D", "-s", "-k", "-0", *paths], timeout=SCAN_TIMEOUT_SECONDS)
    sizes = {}
    for entry in result.stdout.split("\0"):
        size, tab, name = entry.partition("\t")
        if tab and size.isdigit():
            sizes[name] = int(size) * 1024
    packages = sum(size for name, size in sizes.items() if name in paths[:-2])
    lines = [f"{human_size(packages):>10}  downloaded packages (package_cache)"] if manager else []
    names = {str(trash): "trash", str(cache): "never by Tuxly"}
    lines += [
        f"{human_size(sizes[path]):>10}  {display_path(path)} ({name})"
        for path, name in names.items()
        if path in sizes
    ]
    return section("Package cache, trash and app caches", "\n".join(lines), scan_note(result))


def _kernels(manager: str) -> str:
    output, running = installed_kernels(manager), running_kernel()
    keep, old = sort_kernels(manager, output, running, boot_files)
    return "\n".join(
        [
            f"Have to stay: {running} (running now) and {keep[1]} (to fall back on)",
            *(f"Old: {release}" for release in old),
        ]
    )


def list_cleanup() -> str:
    try:
        manager = package_manager()
        problem = ""
    except ToolFailed as error:
        manager, problem = None, str(error)
    parts = [_folders(manager)]

    def add(title: str, text: Callable[[], str]) -> None:
        try:
            parts.append(section(title, text()))
        except (ToolFailed, ToolRefused) as error:
            parts.append(section(title, "", f"{error}"))

    def runtimes() -> str:
        return "\n".join(f"{each.size:>10}  {each.ref}" for each in unused_runtimes()) or "None."

    if manager:
        add("Old kernels (old_kernels)", lambda: _kernels(manager))
    else:
        parts.append(section("Old kernels", "", f"Not checked: {problem}"))
    add(
        "System logs (system_logs)",
        lambda: (
            f"{human_size(_old_logs())} of old logs. The action keeps {human_size(LOGS_TO_KEEP)}."
        ),
    )
    add("Flatpak runtimes that no app for all users or for you uses (flatpak_runtimes)", runtimes)
    parts.append(
        "The names in brackets are the actions of the tool maintenance. For ~/.cache, the user can "
        "delete the folder of one large app while that app is closed."
    )
    return "\n\n".join(parts)


# Freeing


def _smaller(
    what: str, measure: Callable[[], int], places: Sequence[Path], act: Callable[[], str]
) -> str:
    """Do it, and report what was measured before and after."""
    try:
        size = measure()
    except ToolFailed as error:
        raise NothingDone(f"Nothing was changed. {error}") from None
    free = free_space(places)
    message = act()
    try:
        left = measure()
    except ToolFailed as error:
        return f"{shorten(message)}\nNOT CHECKED: no error was reported, but {error}".strip()
    if left >= size:
        raise NotConfirmed(
            f"No error was reported, but {what} did not get smaller: it takes {human_size(left)}."
        )
    return (
        f"Checked: {what} took {human_size(size)} before, and takes {human_size(left)} now. "
        f"{freed(free, size - left)}"
    )


def clean_package_cache(reason: str) -> Change:
    manager = package_manager()

    def measure() -> int:
        return folder_size(_package_cache(manager))[0]

    size = measure()
    # The empty folders take a little too.
    if size < 1024 * 1024:
        raise ToolFailed("Nothing was changed. The package cache is empty.")
    return Change(
        command="dnf clean packages" if manager == "dnf" else "apt-get clean",
        explanation=(
            f"Deletes downloaded package files ({human_size(size)}). The installed programs stay. "
            "If a file is needed again, it is downloaded again."
        ),
        risk="low",
        needs_root=True,
        make=lambda: _smaller(
            "the package cache",
            measure,
            [SYSTEM / "cache"],
            lambda: ask_helper("clean_package_cache").message,
        ),
        reason=reason,
    )


def shrink_logs(reason: str) -> Change:
    size = _old_logs()
    if size <= LOGS_TO_KEEP:
        raise ToolFailed(
            f"Nothing was changed. The old system logs take only {human_size(size)}, and Tuxly "
            f"keeps {human_size(LOGS_TO_KEEP)} of them."
        )
    return Change(
        command="journalctl --vacuum-size=200M",
        explanation=(
            f"Deletes the oldest system logs, until {human_size(LOGS_TO_KEEP)} of the "
            f"{human_size(size)} of old logs are left. The newest stay. This can't be undone, and "
            "the deleted ones can't help any more to find out about an earlier problem."
        ),
        risk="medium",
        needs_root=True,
        make=lambda: _smaller(
            "the part of the system logs that is old",
            _old_logs,
            [SYSTEM / "log"],
            lambda: ask_helper("shrink_logs").message,
        ),
        reason=reason,
    )


def _old_kernels() -> tuple[str, list[str], list[str], list[str]]:
    """The package manager, the kernels that stay, the old ones, and the packages of those."""
    manager = package_manager()
    keep, old = sort_kernels(manager, installed_kernels(manager), running_kernel(), boot_files)
    return manager, keep, sorted(old), sorted({each for names in old.values() for each in names})


def remove_old_kernels(reason: str) -> Change:
    manager, keep, old, packages = _old_kernels()
    operation, option = REMOVE_KERNELS[manager]
    plan = preview(manager, operation, packages, options=(option,))
    changes = as_changes(plan)
    guard_kernels(manager, changes)
    if strange := other_changes(manager, changes, old):
        raise ToolFailed(
            "Nothing was changed. Removing the old kernels would also change something else, so "
            f"Tuxly doesn't do it: {some({change.split(' ')[1] for change in strange})}."
        )
    explanation = (
        f"Removes the old kernel{'' if len(old) == 1 else 's'} {', '.join(old)}. These STAY: "
        f"{running_kernel()}, which is running, and {keep[1]}, to fall back on if the other one "
        "doesn't start. Right before removing anything, all of this is checked again."
    )
    if warning := battery_warning():
        explanation = f"{warning} {explanation}"

    def make() -> str:
        free = free_space(KERNEL_PLACES)
        message = ask_helper("remove_kernels", releases=old, changes=changes).message
        try:
            now = installed_packages()
        except ToolFailed as error:
            return f"NOT CHECKED: {manager} reported no error, but {error}"
        try:
            check_plan(plan.removed, plan.incoming, now)
        except NotConfirmed as error:
            raise NotConfirmed(f"{manager} reported no error, but {error}") from None
        # At the end, because the window cuts the start of a long result.
        return (
            f"{shorten(message)}\nChecked: {', '.join(old)} is gone, and {' and '.join(keep)} are "
            f"still there. {freed(free, 0)}"
        ).strip()

    return Change(
        command=shlex.join([manager, "-y", operation, option, *packages]),
        explanation=explanation,
        risk="medium",
        needs_root=True,
        make=make,
        reason=reason,
        details=plan.plan,
        log_details=True,
    )


def remove_runtimes(reason: str) -> Change:
    unused = unused_runtimes()
    if not unused:
        raise ToolFailed("Nothing was changed. There are no unused Flatpak runtimes.")
    commands = [
        ["flatpak", "uninstall", scope, "--noninteractive", "--runtime", *refs]
        for scope in SCOPES
        if (refs := [each.ref for each in unused if each.scope == scope])
    ]
    system = any(each.scope == "--system" for each in unused)
    explanation = (
        f"Removes {len(unused)} Flatpak runtime{'' if len(unused) == 1 else 's'} that none of the "
        "apps for all users or for you uses, with their translations. Apps that another user has "
        "installed only for themselves can't be seen. No app is removed. If an app needs one "
        "again, Flatpak downloads it again."
    )
    if system:
        explanation += (
            " Some are installed for all users. Flatpak's own system service removes those, and it "
            "may or may not ask for your password."
        )

    def make() -> str:
        try:
            now = unused_runtimes()
        except ToolFailed as error:
            raise NothingDone(f"Nothing was changed. {error}") from None
        if {each[:2] for each in now} != {each[:2] for each in unused}:
            raise NothingDone("Nothing was changed. Other runtimes are unused now than shown.")
        free = free_space([SYSTEM / "lib", home()])
        problems = [
            shorten(result.note)
            for argv in commands
            if (result := run_command(argv, CHANGE_TIMEOUT)).returncode != 0
        ]
        try:
            there = {scope: installed_refs(scope) for scope in SCOPES}
        except ToolFailed as error:
            raise ToolFailed(f"It is NOT KNOWN what was removed: {error}") from None
        left = {each.ref for each in unused if each.ref in there[each.scope]}
        if left or problems:
            raise NotConfirmed(
                f"{len(unused) - len(left)} of {len(unused)} were removed. "
                f"{f'STILL THERE: {some(left)}. ' if left else ''}{' '.join(problems)}".strip()
            )
        return f"Checked: all {len(unused)} are gone. {freed(free, 0)}"

    return Change(
        command=" && ".join(map(shlex.join, commands)),
        explanation=explanation,
        risk="low",
        needs_root=system,
        make=make,
        reason=reason,
        details="\n".join(
            f"{each.size:>10}  {each.ref}, {SCOPE_NAMES[each.scope]}" for each in unused
        ),
        log_details=True,
    )


# As steps of a plan


def _made_smaller(action: str, expected: str, measure: Callable[[], int], undo: str) -> Effect:
    before = measure()

    def check(result: str) -> None:
        if measure() >= before:
            raise NotConfirmed("It takes as much space as before.")

    return Effect(
        action=action,
        expected=expected,
        undo=undo,
        check=check,
        undo_now=lambda old: undo if measure() < before else "",
    )


def cache_cleaned() -> Effect:
    paths = _package_cache(package_manager())
    return _made_smaller(
        "delete the downloaded package files",
        "the package cache is smaller",
        lambda: folder_size(paths)[0],
        "not needed, because the files are downloaded again when they are needed",
    )


def logs_shrunk() -> Effect:
    return _made_smaller(
        "delete the oldest system logs", "the old system logs are smaller", _old_logs, GONE
    )


def kernels_removed() -> Effect:
    manager, _, old, packages = _old_kernels()

    def still_there() -> set[str]:
        rows = [line.split("\t") for line in installed_kernels(manager).splitlines()]
        if manager == "dnf":
            # Others, such as kernel-tools, can have the same version without belonging to it.
            return {f"{row[0]}-{row[1]}" for row in rows} & {*packages}
        return {row[0] for row in rows if row[1] == "installed"} & {*packages}

    before = still_there()

    def check(result: str) -> None:
        if there := still_there():
            raise NotConfirmed(f"These are still there: {some(there)}.")

    undo = "not possible here, because the repositories may not have these versions any more"
    return Effect(
        action=f"remove the old kernels {', '.join(old)}",
        expected="they are gone, and the running kernel and one other are still there",
        undo=undo,
        check=check,
        undo_now=lambda old_version: undo if still_there() != before else "",
    )


def runtimes_removed() -> Effect:
    unused = unused_runtimes()

    def left() -> list[Runtime]:
        there = {scope: installed_refs(scope) for scope in SCOPES}
        return [each for each in unused if each.ref in there[each.scope]]

    def undo_now(old: str | None) -> str:
        there = left()
        gone = [f"`flatpak install {x.scope} {x.ref}`" for x in unused if x not in there]
        return f"run {', then '.join(gone)}" if gone else ""

    def check(result: str) -> None:
        if there := left():
            raise NotConfirmed(f"Still there: {some({each.ref for each in there})}.")

    return Effect(
        action="remove the Flatpak runtimes that no app for all users or for you uses",
        expected="they are gone",
        undo="install them again with `flatpak install`",
        check=check,
        undo_now=undo_now,
    )
