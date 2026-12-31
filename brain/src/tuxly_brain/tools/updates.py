"""Lists updates, installs them, and says whether the computer needs a restart for them.

What the user approves is the package manager's exact plan. The root helper asks it again and makes
no change if the plan is different by then. It never stops dnf or apt halfway, and never restarts.
"""

import json
import re
import shlex
from collections.abc import Container, Sequence
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from .base import Change, Effect, NotConfirmed, NothingDone, ToolFailed, ToolRefused
from .changing import CHANGE_TIMEOUT, shorten
from .flathub import APP_ID
from .kernels import (
    BOOT,
    NoRoom,
    boot_files,
    check_boot_room,
    check_update,
    guard_kernels,
    installed_kernels,
    is_whole,
    kernel_age,
    lost_kernels,
    read_kernels,
    running_kernel,
    sort_kernels,
)
from .power import battery_warning
from .root_helper import ask_helper
from .runner import run_command, section
from .system_packages import (
    IMPORTANT,
    LISTS_TIMEOUT,
    PACKAGE,
    Installed,
    NothingToDo,
    Preview,
    as_changes,
    check_plan,
    installed_packages,
    is_own,
    package_manager,
    preview,
    some,
    waiting_note,
    where_from,
    why_failed,
)

MAX_LISTED = 60
# dnf would remove the oldest kernel when a new one comes. 0 means that it keeps all of them.
OPTIONS = {"dnf": ("--setopt=installonly_limit=0",), "apt-get": ("--with-new-pkgs",)}
# If /boot has no room for a new one. The root helper has the same.
WITHOUT_KERNEL = {"dnf": (*OPTIONS["dnf"], "--exclude=kernel*"), "apt-get": ()}
APT_LISTS = Path("/var/lib/apt/lists")
REBOOT_FILE = Path("/run/reboot-required")
# The program of Ubuntu that writes the file above. Without it, no file means nothing.
REBOOT_WRITER = Path("/usr/share/update-notifier/notify-reboot-required")
NOT_COVERED = "Upgrading to a new release of the distribution is not something Tuxly can do."


def planned_updates(
    manager: str, *, fresh: bool = False, options: Sequence[str] | None = None
) -> Preview:
    """What dnf or apt would do. Raises NothingToDo if everything is up to date.

    For something to approve, `fresh` makes dnf download its lists again. The root helper does the
    same, and would refuse a plan that was made from older lists. Only root can do it for apt.
    """
    options = OPTIONS[manager] if options is None else options
    options = [*options, *(["--refresh"] if fresh and manager == "dnf" else [])]
    try:
        return preview(manager, "upgrade", options=options, timeout=LISTS_TIMEOUT)
    except NothingToDo as error:
        start = "There are no updates for the system's packages"
        end = f" that can be installed now. {error.note}" if error.note else "."
        raise NothingToDo(f"{start}{end}", error.note) from None


def _short(version: str) -> str:
    """Without what is the same for nearly every package, so that a line isn't wrapped."""
    return re.sub(r"\.(?:x86_64|noarch)(?=,|$)", "", re.sub(r"(^|, )0:", r"\1", version))


def _shown(plan: Preview) -> str:
    """The plan in one short line per package, with what isn't an ordinary update first."""
    parts: dict[str, list[str]] = {}
    for gone in sorted(plan.removed, key=lambda each: bool(each.replaced_by)):
        old = f"{gone.name} {_short(gone.version)}".strip()
        if gone.replaced_by:
            parts.setdefault("Replaced by another package:", []).append(
                f"{old} -> {gone.replaced_by}"
            )
        else:
            parts.setdefault("REMOVED:", []).append(old)
    for new in (True, False):
        for each in plan.incoming:
            if new is bool(each.old):
                continue
            old = f"{_short(each.old)} -> " if each.old else ""
            # In quotes, because whoever runs a source for apt writes its label.
            source = "" if is_own(each.source) else f", from {json.dumps(each.source)}"
            parts.setdefault("New packages:" if new else "Updates:", []).append(
                f"{each.name} {old}{_short(each.version)}{source}"
            )
    for waiting in plan.waiting:
        parts[f"NOT updated now: {waiting.why}."] = list(waiting.names)
    if plan.remarks:
        parts["Also from the package manager:"] = list(plan.remarks)
    return "\n".join(
        line for title, rows in parts.items() for line in (title, *(f"  {row}" for row in rows))
    )


def _count(plan: Preview) -> str:
    number = len(plan.incoming)
    return f"{number} package{'' if number == 1 else 's'}"


# Restart


def _asked_to_restart() -> tuple[bool | None, list[str], str]:
    """Does the distribution ask for a restart, for which packages, and if not known, why not."""
    if package_manager() == "dnf":
        result = run_command(["dnf", "needs-restarting", "--json"], LISTS_TIMEOUT)
        try:
            [answer] = json.loads(result.stdout)
            needed, packages = answer["reboot_required"], answer.get("packages", [])
        except (ValueError, KeyError, TypeError, AttributeError):
            return None, [], f"dnf could not say it. {why_failed(result)}".strip()
        if not isinstance(needed, bool) or not isinstance(packages, list):
            return None, [], "dnf gave no clear answer."
        names = [each.get("name") if isinstance(each, dict) else each for each in packages]
        return needed, [name for name in names if isinstance(name, str)], ""
    if REBOOT_FILE.exists():
        try:
            names = Path(f"{REBOOT_FILE}.pkgs").read_text(encoding="utf-8").split()
        except (OSError, ValueError):
            names = []
        return True, list(dict.fromkeys(names)), ""
    if REBOOT_WRITER.exists():
        return False, [], ""
    return None, [], "this system has no program that keeps track of it."


def _newer_kernel() -> str | None:
    """The newest installed kernel if it is newer than the running one, or empty. None: unknown."""
    manager = package_manager()
    try:
        kernels = read_kernels(manager, installed_kernels(manager))
    except ToolRefused:
        return None
    newest = max(kernels, key=kernel_age, default="")
    return newest if newest and kernel_age(newest) > kernel_age(running_kernel()) else ""


def restart_note() -> str:
    """One or two sentences. Tuxly only says it, and never restarts."""
    needed, names, problem = _asked_to_restart()
    names = [name for name in names if PACKAGE.fullmatch(name)]
    kernel = _newer_kernel()
    if kernel is None:
        return (
            "It is NOT KNOWN whether the installed kernels are complete, because they can't be "
            "listed. Don't restart before that is checked."
        )
    kernel_text = (
        f" The kernel {kernel} is installed, but {running_kernel()} is still running."
        if kernel
        else ""
    )
    if kernel and not is_whole(kernel, running_kernel(), boot_files):
        return (
            f"DON'T RESTART YET. The new kernel {kernel} is incomplete, so the computer might not "
            "start with it. A full /boot can be the reason."
        )
    if needed:
        because = f", because of {some(set(names))}" if names else ""
        return (
            f"A RESTART IS NEEDED to finish earlier updates{because}.{kernel_text} The person "
            "decides when. Open work has to be saved first."
        )
    if kernel:
        return f"A restart is needed before the new kernel is used.{kernel_text}"
    if needed is None:
        return f"Whether a restart is needed is NOT KNOWN: {problem}"
    return "No restart is needed."


# The system's packages


def _age_of_lists() -> str:
    try:
        changed = datetime.fromtimestamp(APT_LISTS.stat().st_mtime)
    except OSError:
        return ""
    return (
        f"apt only knows about updates from when its lists were last downloaded. They last changed "
        f"on {changed:%-d %B %Y}. The action refresh_updates downloads them again."
    )


def _system_plan(manager: str, *, fresh: bool) -> tuple[Preview, str]:
    """What an update would do, and the new kernel that is left out of it, or empty.

    Without this, a computer whose /boot has room for only two kernels would get no updates at all.
    """
    plan = planned_updates(manager, fresh=fresh)
    new = lost_kernels(manager, as_changes(plan))[1]
    try:
        check_boot_room(len(new), running_kernel())
        return plan, ""
    except NoRoom:
        try:
            sort_kernels(manager, installed_kernels(manager), running_kernel(), boot_files)
        except ToolRefused:
            pass  # There is none that could go.
        else:
            raise
    left_out = ", ".join(sorted(new))
    try:
        return planned_updates(manager, options=WITHOUT_KERNEL[manager]), left_out
    except NothingToDo:
        raise NothingToDo(
            f"Nothing was changed. The only update is the new kernel {left_out}, and {BOOT} has no "
            "room for it."
        ) from None


def _new_kernel(manager: str, plan: Preview, left_out: str) -> str:
    if left_out:
        return (
            f" The new kernel {left_out} is LEFT OUT, because {BOOT} has no room for it and there "
            "is no old kernel that could be removed."
        )
    new = lost_kernels(manager, as_changes(plan))[1]
    if not new:
        return ""
    return (
        f" It brings a new kernel, {', '.join(sorted(new))}, which needs a restart. The kernels "
        "that are installed now all stay."
    )


def _how_far(plan: Preview, before: Installed) -> str:
    """After a failure: what was done and what wasn't, from the list of installed packages."""
    try:
        now = installed_packages()
    except ToolFailed as error:
        return f"It is NOT KNOWN how much of it was done: {error}"
    done, left = set(), set()
    for package in plan.incoming:
        there = package.version in now.get(package.name, ())
        (done if there else left).add(package.name)
    still = {each.name for each in plan.removed if each.version in now.get(each.name, ())}
    if now == before:
        return "The list of installed packages is the same as before."
    if not left and not still:
        return (
            f"All {len(plan.incoming)} planned packages are there now. Look at the message above "
            "before restarting."
        )
    parts = [f"Of {len(plan.incoming)} planned packages, {len(done)} are there now"]
    if left:
        parts.append(f"{len(left)} are NOT: {some(left)}")
    if still:
        parts.append(f"not removed yet: {some(still)}")
    return (
        f"{'; '.join(parts)}. The system may be only partly updated. Look at the message above "
        "before restarting."
    )


def update_system(reason: str) -> Change:
    manager = package_manager()
    plan, left_out = _system_plan(manager, fresh=True)
    check_update(manager, as_changes(plan), bool(left_out))
    guard_kernels(manager, as_changes(plan))
    important = [each.name for each in plan.removed if IMPORTANT.fullmatch(each.name)]
    # A package with a new name is nothing unusual, and a warning each time would not be read.
    renamed = [each for each in plan.removed if each.replaced_by and each.name not in important]
    ordinary = [each.name for each in plan.removed if each not in renamed]
    size = f"{plan.download} to download" if plan.download else "size of the download NOT KNOWN"
    explanation = f"Installs updates for the system: {_count(plan)}, {size}."
    if source := where_from(manager, plan.incoming):
        explanation += f" {source}"
    explanation += _new_kernel(manager, plan, left_out)
    if ordinary:
        explanation += f" It also REMOVES something else: {some(set(ordinary))}."
    if important:
        explanation += f" The system depends on {', '.join(important)}."
    if renamed:
        listed = [f"{each.name} is replaced by {each.replaced_by}" for each in renamed]
        explanation += f" {some(set(listed))}."
    if note := waiting_note(plan.waiting, plan.silent):
        explanation += f" {note}"
    explanation += (
        " This can take long. Don't turn the computer off meanwhile. Closing Tuxly doesn't stop it."
    )
    if manager == "apt-get":
        explanation += (
            " Config files that you have changed stay as they are, with the new version next to "
            "them."
        )
    if warning := battery_warning():
        explanation = f"{warning} {explanation}"

    def make() -> str:
        try:
            before = installed_packages()
        except ToolFailed as error:
            raise NothingDone(f"Nothing was changed. {error}") from None
        try:
            message = ask_helper(
                "upgrade_packages", changes=as_changes(plan), without_kernel=bool(left_out)
            ).message
        except NothingDone:
            raise
        except ToolFailed as error:
            raise ToolFailed(f"{error}\n{_how_far(plan, before)}") from None
        try:
            now = installed_packages()
        except ToolFailed as error:
            return (
                f"{shorten(message)}\nNOT CHECKED: {manager} reported no error, but {error}"
            ).strip()
        try:
            check_plan(plan.removed, plan.incoming, now)
        except NotConfirmed as error:
            raise NotConfirmed(
                f"{manager} reported no error, but {error} {_how_far(plan, before)}"
            ) from None
        # At the end, because the window cuts the start of a long result.
        return (
            f"{shorten(message)}\nChecked: all {len(plan.incoming)} packages have the planned "
            f"version. {restart_note()}"
        ).strip()

    options = (WITHOUT_KERNEL if left_out else OPTIONS)[manager]
    dnf = ["dnf", "-y", *options, "upgrade"]
    apt = ["apt-get", "-y", "upgrade", *options]
    return Change(
        command=shlex.join(dnf if manager == "dnf" else apt),
        explanation=explanation,
        risk="high" if ordinary else "medium",
        needs_root=True,
        make=make,
        reason=reason,
        details=_shown(plan),
        log_details=True,
        needs_backup=bool(important),
    )


def system_updated() -> Effect:
    before = installed_packages()

    def check(result: str) -> None:
        if installed_packages() == before:
            raise NotConfirmed("The list of installed packages is the same as before.")

    return Effect(
        action="install the updates of the system",
        expected="the packages have their new versions",
        undo="not possible here, because the old versions are not kept",
        check=check,
        undo_now=lambda old: (
            "not possible here, because the old versions are not kept"
            if installed_packages() != before
            else ""
        ),
    )


def refresh_updates(reason: str) -> Change:
    if package_manager() != "apt-get":
        raise ToolRefused("only apt needs this. dnf downloads new lists by itself.")
    return Change(
        command="apt-get update",
        explanation=(
            "Downloads the current lists of packages, so that new updates can be found. It "
            "installs nothing."
        ),
        risk="low",
        needs_root=True,
        make=lambda: ask_helper("refresh_packages").message or "The lists are up to date.",
        reason=reason,
    )


def refreshed() -> Effect:
    return Effect(
        action="download the current lists of packages",
        expected="every source answered, so apt knows about the newest updates",
        undo="not needed, because nothing is installed",
        # The helper has already looked at what each source answered.
        check=lambda result: None,
        undo_now=lambda old: "",
    )


# Flatpak

SCOPES = ("--system", "--user")
SCOPE_NAMES = {"--system": "for all users", "--user": "for your user"}
REF = re.compile(rf"{APP_ID.pattern}/[A-Za-z0-9_]+/[A-Za-z0-9._+-]+")
COMMIT = re.compile(r"[0-9a-f]{8,64}")
# Parts of an app's metadata that don't say what it may do. Everything else counts, so that a kind
# of permission that is new in Flatpak is noticed too.
NO_PERMISSIONS = re.compile(r"\[(?:Application|Build|Extra Data|ExtensionOf|Extension .*)\]")
# The start of an entry. The text about the end of an app can have line breaks.
ENTRY = re.compile(r"^(?=(?:app|runtime)/[^\s/]+/[^\s/]+/[^\s/]+\t)", re.M)
REPLACED = re.compile(r"\beol-rebase=(?:(?:app|runtime)/)?([^\s,]*)")
UPDATE_COLUMNS = "--columns=ref,origin,commit,download-size,options"


class FlatpakUpdate(NamedTuple):
    scope: str
    ref: str
    is_app: bool
    remote: str
    commit: str
    size: str
    # Why Tuxly doesn't update this one, or empty.
    why_not: str


def installed_refs(scope: str) -> dict[str, str]:
    """The installed apps and runtimes, each with the version it has."""
    result = run_command(["flatpak", "list", scope, "--columns=ref,active"])
    if result.returncode != 0:
        raise ToolFailed(f"The installed Flatpaks can't be listed. {result.note}")
    rows = [line.split("\t") for line in result.stdout.splitlines()]
    return {row[0]: row[1] for row in rows if len(row) == 2}


def _read_update(scope: str, entry: str, installed: Container[str]) -> FlatpakUpdate | None:
    """One entry, or None if it isn't installed: an update never brings anything else."""
    # The last one can have any text in it. It is missing if it is empty.
    fields = [field.replace("\xa0", " ").strip() for field in entry.split("\t", 4)]
    if len(fields) == 4:
        fields.append("")
    kind, _, ref = fields[0].partition("/")
    is_clear = len(fields) == 5 and kind in ("app", "runtime") and COMMIT.fullmatch(fields[2])
    if is_clear and ref not in installed:
        return None
    if not is_clear:
        raise ToolFailed("Updates of Flatpaks can't be listed: the answer is not clear.")
    _, remote, commit, size, options = fields
    why_not = ""
    if not REF.fullmatch(ref):
        why_not = "Tuxly can't read its name."
    elif "eol" in options:
        # Whoever runs the source writes the text about the end. It can have line breaks and look
        # like another entry, which would hide the replacement. So without one, it isn't certain.
        found = REPLACED.findall(options)
        if found and REF.fullmatch(found[-1]):
            why_not = (
                f"It has come to its end, and Flatpak would remove it and install {found[-1]} in "
                "its place."
            )
        else:
            why_not = (
                "It has come to its end, and it isn't certain whether Flatpak would install "
                "another one in its place."
            )
    size = size if size.isprintable() else "unknown size"
    return FlatpakUpdate(scope, ref, kind == "app", remote, commit, size, why_not)


def flatpak_updates() -> list[FlatpakUpdate]:
    found = []
    for scope in SCOPES:
        installed = installed_refs(scope)
        if not installed:
            continue
        # With --all, because it says nothing about apps that have reached their end otherwise.
        command = ["flatpak", "remote-ls", scope, "--updates", "--all", UPDATE_COLUMNS]
        result = run_command(command, LISTS_TIMEOUT)
        if result.returncode != 0:
            raise ToolFailed(f"Updates of Flatpaks can't be listed. {why_failed(result)}")
        for entry in ENTRY.split(result.stdout):
            if entry.strip() and (update := _read_update(scope, entry, installed)):
                found.append(update)
    return found


def _installed_apps() -> set[tuple[str, str]]:
    apps = set()
    for scope in SCOPES:
        result = run_command(["flatpak", "list", scope, "--app", "--columns=ref"])
        if result.returncode != 0:
            raise ToolFailed(f"The installed Flatpaks can't be listed. {result.note}")
        apps |= {(scope, ref) for ref in result.stdout.split()}
    return apps


def _metadata(argv: Sequence[str]) -> tuple[str, set[str], set[str]] | None:
    """The runtime that an app needs, what it may do, and what is kept from it."""
    result = run_command([*argv], LISTS_TIMEOUT)
    if result.returncode != 0 or "[Application]" not in result.stdout:
        return None
    runtime, permissions, limits, inside = "", set(), set(), ""
    for line in map(str.strip, result.stdout.splitlines()):
        if line.startswith("["):
            inside = line
        elif "=" in line:
            key, value = (part.strip() for part in line.split("=", 1))
            if inside == "[Application]" and key == "runtime":
                runtime = value
            elif not NO_PERMISSIONS.fullmatch(inside):
                for each in filter(None, value.split(";")):
                    # Such as "!~/.ssh", or no access to a service.
                    limit = each.startswith("!") or each == "none" or key == "hidden-devices"
                    (limits if limit else permissions).add(f"{inside[1:-1]}: {key}={each}")
    return runtime, permissions, limits


def _readable(lines: set[str]) -> str:
    return "; ".join(each if each.isprintable() else ascii(each) for each in sorted(lines))


def _what_is_new(update: FlatpakUpdate, installed: set[str]) -> list[str]:
    """New permissions, and a runtime that has to be installed with this update."""
    if not update.is_app:
        # A runtime can't ask for anything.
        return []
    name = update.ref.split("/")[0]
    old = _metadata(["flatpak", "info", update.scope, "--show-metadata", update.ref])
    new = _metadata(
        ["flatpak", "remote-info", update.scope, "--show-metadata", update.remote, update.ref]
    )
    if old is None or new is None:
        return [f"{name}: it is NOT KNOWN whether it wants new permissions."]
    lines = []
    if more := new[1] - old[1]:
        lines.append(f"{name} wants NEW PERMISSIONS: {_readable(more)}")
    if fewer := old[2] - new[2]:
        lines.append(f"{name} wants NEW PERMISSIONS, because this limit ends: {_readable(fewer)}")
    if new[0] not in installed:
        runtime = new[0] if REF.fullmatch(new[0]) else "with an unclear name"
        lines.append(f"{name} needs a NEW RUNTIME, which is installed too: {runtime}")
    return lines


def _left_out(update: FlatpakUpdate) -> str:
    if not REF.fullmatch(update.ref):
        name = update.ref if update.ref.isprintable() else ascii(update.ref)
        return f"NOT updated here: {name}. {update.why_not}"
    command = shlex.join(["flatpak", "update", update.scope, update.ref])
    return f"NOT updated here: {update.ref}. {update.why_not} By hand: {command}"


def _update_commands(updates: Sequence[FlatpakUpdate]) -> list[list[str]]:
    return [
        ["flatpak", "update", scope, "--noninteractive", *refs]
        for scope in SCOPES
        if (refs := [update.ref for update in updates if update.scope == scope])
    ]


def update_flatpaks(reason: str) -> Change:
    found = flatpak_updates()
    updates = [update for update in found if not update.why_not]
    left_out = [_left_out(update) for update in found if update.why_not]
    if not updates:
        why = "\n".join(left_out) or "There are no updates for Flatpaks."
        raise NothingToDo(f"Nothing was changed. {why}")
    installed = {ref for scope in SCOPES for ref in installed_refs(scope)}
    new = [line for update in updates for line in _what_is_new(update, installed)]
    system = any(update.scope == "--system" for update in updates)
    explanation = f"Updates {len(updates)} installed Flatpak apps and runtimes."
    if system:
        explanation += (
            " Some are installed for all users. Flatpak's own system service updates those, and it "
            "may or may not ask for your password."
        )
    if new:
        explanation += " IT ALSO BRINGS SOMETHING NEW: see the first lines below."
    if left_out:
        explanation += (
            f" LEFT OUT: {len(left_out)}, for example because another app would take its place. "
            "See below."
        )
    explanation += (
        f" Let Tuxly stay open, because closing it can end this halfway. It is stopped after "
        f"{CHANGE_TIMEOUT // 3600} hour."
    )
    if warning := battery_warning():
        explanation = f"{warning} {explanation}"
    commands = _update_commands(updates)

    def make() -> str:
        try:
            now = flatpak_updates()
            apps = _installed_apps()
        except ToolFailed as error:
            raise NothingDone(f"Nothing was changed. {error}") from None
        if set(now) != set(found):
            raise NothingDone(
                "Nothing was changed. The updates are not the same as shown any more."
            )
        problems = [
            shorten(result.note)
            for argv in commands
            if (result := run_command(argv, CHANGE_TIMEOUT)).returncode != 0
        ]
        try:
            there = {scope: installed_refs(scope) for scope in SCOPES}
            apps_now = _installed_apps()
        except ToolFailed as error:
            raise ToolFailed(f"It is NOT KNOWN what was updated: {error}") from None
        left = {
            each.ref
            for each in updates
            if not each.commit.startswith(there[each.scope].get(each.ref) or "-")
        }
        # An update doesn't change which apps there are. The card didn't say so either.
        gone, come = ({ref for _, ref in each} for each in (apps - apps_now, apps_now - apps))
        parts = [
            f"NOT updated: {some(left)}." if left else "",
            f"NOT ON THE CARD: these apps are gone now: {some(gone)}." if gone else "",
            f"NOT ON THE CARD: these apps are new: {some(come)}." if come else "",
        ]
        if any(parts) or problems:
            # The output of Flatpak first, because the start of a long result can be cut.
            text = " ".join(filter(None, parts))
            raise NotConfirmed(
                f"{' '.join(problems)} {len(updates) - len(left)} of {len(updates)} were updated. "
                f"{text}".strip()
            )
        return f"Checked: all {len(updates)} have the new version."

    rows = [
        f"{update.ref}  {SCOPE_NAMES[update.scope]}, from {update.remote}, up to {update.size}"
        for update in updates
    ]
    return Change(
        command=" && ".join(map(shlex.join, commands)),
        explanation=explanation,
        risk="medium" if new else "low",
        needs_root=system,
        make=make,
        reason=reason,
        details="\n".join([*new, *left_out, *([""] if new or left_out else []), *rows]),
        log_details=True,
    )


def flatpaks_updated() -> Effect:
    before = {scope: installed_refs(scope) for scope in SCOPES}

    def same() -> bool:
        return {scope: installed_refs(scope) for scope in SCOPES} == before

    def check(result: str) -> None:
        if same():
            raise NotConfirmed("The installed Flatpaks are the same as before.")

    return Effect(
        action="install the updates of Flatpak apps",
        expected="they have their new versions",
        undo="not possible here, because the old versions are not kept",
        check=check,
        undo_now=lambda old: (
            "" if same() else "not possible here, because the old versions are not kept"
        ),
    )


# The list


def _names(names: Sequence[str]) -> str:
    """Hundreds of names would push everything else out of the answer."""
    more = len(names) - MAX_LISTED
    text = ", ".join(names[:MAX_LISTED])
    return f"{text} and {more} more, which the user sees before approving" if more > 0 else text


def _system_updates() -> str:
    manager = package_manager()
    age = f"\n{_age_of_lists()}" if manager == "apt-get" else ""
    try:
        plan, left_out = _system_plan(manager, fresh=False)
    except NothingToDo as error:
        return f"{error}{age}"
    lines = [f"{_count(plan)}: {_names([each.name for each in plan.incoming])}."]
    if kernels := _new_kernel(manager, plan, left_out):
        lines.append(kernels.strip())
    if note := waiting_note(plan.waiting, plan.silent):
        lines.append(note)
    if plan.removed:
        lines.append(f"Would also be removed: {_names([each.name for each in plan.removed])}.")
    return "\n".join(lines) + age


def _flatpak_updates() -> str:
    rows = [
        f"- {_left_out(each) if each.why_not else f'{each.ref}, {SCOPE_NAMES[each.scope]}'}"
        for each in flatpak_updates()
    ]
    return "\n".join(rows) or "There are none."


def list_updates() -> str:
    parts = []
    for title, look in (
        ("Restart", restart_note),
        ("Updates of the system (update_system)", _system_updates),
        ("Updates of Flatpaks (update_flatpaks)", _flatpak_updates),
    ):
        try:
            parts.append(section(title, look()))
        except (ToolFailed, ToolRefused) as error:
            parts.append(section(title, "", f"Not known. {error}"))
    return "\n\n".join([*parts, NOT_COVERED])
