"""Lists updates, installs them, and says whether the computer needs a restart for them.

What the user approves is the package manager's exact plan. The root helper asks it again and makes
no change if the plan is different by then. It never stops dnf or apt halfway, and never restarts.
"""

import json
import re
import shlex
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from .base import Change, Effect, NotConfirmed, NothingDone, ToolFailed, ToolRefused
from .changing import CHANGE_TIMEOUT, shorten
from .flathub import APP_ID
from .kernels import (
    boot_files,
    guard_kernels,
    installed_kernels,
    kernel_age,
    lost_kernels,
    read_kernels,
    running_kernel,
)
from .power import battery_warning
from .root_helper import ask_helper
from .runner import run_command, section
from .system_packages import (
    IMPORTANT,
    PACKAGE,
    Installed,
    NothingToDo,
    Preview,
    as_changes,
    check_plan,
    installed_packages,
    package_manager,
    preview,
    some,
    where_from,
)

# The lists of all repositories can have to be downloaded first.
UPDATE_TIMEOUT = 10 * 60
MAX_LISTED = 60
OPTIONS = {"dnf": (), "apt-get": ("--with-new-pkgs",)}
APT_LISTS = Path("/var/lib/apt/lists")
REBOOT_FILE = Path("/run/reboot-required")
# The program of Ubuntu that writes the file above. Without it, no file means nothing.
REBOOT_WRITER = Path("/usr/share/update-notifier/notify-reboot-required")
NOT_COVERED = "Upgrading to a new release of the distribution is not something Tuxly can do."


def planned_updates(manager: str, *, fresh: bool = False) -> Preview:
    """What dnf or apt would do. Raises NothingToDo if everything is up to date.

    For something to approve, `fresh` makes dnf download its lists again. The root helper does the
    same, and would refuse a plan that was made from older lists. Only root can do it for apt.
    """
    options = [*OPTIONS[manager], *(["--refresh"] if fresh and manager == "dnf" else [])]
    try:
        return preview(manager, "upgrade", options=options, timeout=UPDATE_TIMEOUT)
    except NothingToDo:
        raise NothingToDo("There are no updates for the system's packages.") from None


def _count(plan: Preview) -> str:
    number = len(plan.incoming)
    return f"{number} package{'' if number == 1 else 's'}"


# Restart


def _asked_to_restart() -> tuple[bool | None, list[str], str]:
    """Does the distribution ask for a restart, for which packages, and if not known, why not."""
    if package_manager() == "dnf":
        result = run_command(["dnf", "needs-restarting", "--json"], UPDATE_TIMEOUT)
        try:
            [answer] = json.loads(result.stdout)
            needed, packages = answer["reboot_required"], answer.get("packages", [])
        except (ValueError, KeyError, TypeError, AttributeError):
            return None, [], f"dnf could not say it. {result.note}".strip()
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


def _newer_kernel() -> str:
    """The newest installed kernel, if it is newer than the one that is running."""
    manager = package_manager()
    try:
        kernels = read_kernels(manager, installed_kernels(manager))
    except ToolRefused:
        return ""
    newest = max((each for each in kernels if boot_files(each)), key=kernel_age, default="")
    return newest if newest and kernel_age(newest) > kernel_age(running_kernel()) else ""


def restart_note() -> str:
    """One or two sentences. Tuxly only says it, and never restarts."""
    needed, names, problem = _asked_to_restart()
    names = [name for name in names if PACKAGE.fullmatch(name)]
    kernel = _newer_kernel()
    kernel_text = (
        f" The kernel {kernel} is installed, but {running_kernel()} is still running."
        if kernel
        else ""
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


def _kernel_note(manager: str, plan: Preview) -> tuple[str, set[str]]:
    """What the plan does to kernels, in words, and which kernels it removes."""
    lost, new = lost_kernels(manager, as_changes(plan))
    text = ""
    if new:
        text += f" It brings a new kernel, {', '.join(sorted(new))}, which needs a restart."
    if lost:
        text += (
            f" It removes the old kernel {', '.join(sorted(lost))}. The running one, "
            f"{running_kernel()}, stays."
        )
    return text, lost


def _other_removals(plan: Preview, lost: set[str]) -> list[str]:
    """What is removed and doesn't belong to one of these kernels."""
    return [
        package.name
        for package in plan.removed
        if not any(
            package.name.endswith(f"-{release}") or package.version.endswith(f":{release}")
            for release in lost
        )
    ]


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
    plan = planned_updates(manager, fresh=True)
    guard_kernels(manager, as_changes(plan))
    kernel_text, lost = _kernel_note(manager, plan)
    ordinary = _other_removals(plan, lost)
    important = [name for name in ordinary if IMPORTANT.fullmatch(name)]
    explanation = f"Installs updates for the system: {_count(plan)}."
    if source := where_from(manager, plan.incoming):
        explanation += f" {source}"
    explanation += kernel_text
    if ordinary:
        explanation += f" It also REMOVES something else: {some(set(ordinary))}."
    if important:
        explanation += f" The system depends on {', '.join(important)}."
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
            message = ask_helper("upgrade_packages", changes=as_changes(plan)).message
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

    dnf = ["dnf", "-y", "upgrade"]
    apt = ["apt-get", "-y", "upgrade", *OPTIONS["apt-get"]]
    return Change(
        command=shlex.join(dnf if manager == "dnf" else apt),
        explanation=explanation,
        risk="high" if ordinary else "medium",
        needs_root=True,
        make=make,
        reason=reason,
        details=plan.plan,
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
        expected="apt knows about the newest updates",
        undo="not needed, because nothing is installed",
        check=lambda result: None,
        undo_now=lambda old: "",
        unchecked="whether every source answered. apt's own message says that",
    )


# Flatpak

SCOPES = ("--system", "--user")
SCOPE_NAMES = {"--system": "for all users", "--user": "for your user"}
REF = re.compile(rf"{APP_ID.pattern}/[A-Za-z0-9_]+/[A-Za-z0-9._+-]+")
COMMIT = re.compile(r"[0-9a-f]{8,64}")
# Lines of an app's metadata that say what it may do.
PERMISSIONS = re.compile(r"\[(?:Context|Session Bus Policy|System Bus Policy|Environment)\]")


class FlatpakUpdate(NamedTuple):
    scope: str
    ref: str
    remote: str
    commit: str
    size: str


def installed_refs(scope: str) -> dict[str, str]:
    """The installed apps and runtimes, each with the version it has."""
    result = run_command(["flatpak", "list", scope, "--columns=ref,active"])
    if result.returncode != 0:
        raise ToolFailed(f"The installed Flatpaks can't be listed. {result.note}")
    rows = [line.split("\t") for line in result.stdout.splitlines()]
    return {row[0]: row[1] for row in rows if len(row) == 2}


def flatpak_updates() -> list[FlatpakUpdate]:
    found = []
    for scope in SCOPES:
        installed = installed_refs(scope)
        if not installed:
            continue
        columns = "--columns=ref,origin,commit,download-size"
        command = ["flatpak", "remote-ls", scope, "--updates", columns]
        result = run_command(command, UPDATE_TIMEOUT)
        if result.returncode != 0:
            raise ToolFailed(f"Updates of Flatpaks can't be listed. {result.note}")
        for line in result.stdout.splitlines():
            fields = [field.replace("\xa0", " ").strip() for field in line.split("\t")]
            if len(fields) != 4 or not REF.fullmatch(fields[0]) or not COMMIT.fullmatch(fields[2]):
                raise ToolFailed("Updates of Flatpaks can't be listed: the answer is not clear.")
            # Never anything that isn't there yet.
            if fields[0] in installed:
                size = fields[3] if fields[3].isprintable() else "unknown size"
                found.append(FlatpakUpdate(scope, fields[0], fields[1], fields[2], size))
    return found


def _metadata(argv: Sequence[str]) -> tuple[str, set[str]] | None:
    """The runtime that an app needs, and what it may do."""
    result = run_command([*argv], UPDATE_TIMEOUT)
    if result.returncode != 0 or "[Application]" not in result.stdout:
        return None
    runtime, permissions, inside = "", set(), ""
    for line in result.stdout.splitlines():
        if line.startswith("["):
            inside = line if PERMISSIONS.fullmatch(line) else ""
            in_app = line == "[Application]"
        elif "=" in line:
            key, value = line.split("=", 1)
            if in_app and key == "runtime":
                runtime = value
            elif inside:
                permissions |= {
                    f"{inside[1:-1]}: {key}={each}" for each in value.split(";") if each
                }
    return runtime, permissions


def _what_is_new(update: FlatpakUpdate, installed: set[str]) -> list[str]:
    """New permissions, and a runtime that has to be installed with this update."""
    old = _metadata(["flatpak", "info", update.scope, "--show-metadata", update.ref])
    if old is None:
        # A runtime. It can't ask for anything.
        return []
    new = _metadata(
        ["flatpak", "remote-info", update.scope, "--show-metadata", update.remote, update.ref]
    )
    name = update.ref.split("/")[0]
    if new is None:
        return [f"{name}: it is NOT KNOWN whether it wants new permissions."]
    lines = []
    if more := sorted(new[1] - old[1]):
        shown = "; ".join(each if each.isprintable() else ascii(each) for each in more)
        lines.append(f"{name} wants NEW PERMISSIONS: {shown}")
    if new[0] not in installed:
        runtime = new[0] if REF.fullmatch(new[0]) else "with an unclear name"
        lines.append(f"{name} needs a NEW RUNTIME, which is installed too: {runtime}")
    return lines


def _update_commands(updates: Sequence[FlatpakUpdate]) -> list[list[str]]:
    return [
        ["flatpak", "update", scope, "--noninteractive", *refs]
        for scope in SCOPES
        if (refs := [update.ref for update in updates if update.scope == scope])
    ]


def update_flatpaks(reason: str) -> Change:
    updates = flatpak_updates()
    if not updates:
        raise NothingToDo("Nothing was changed. There are no updates for Flatpaks.")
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
    if warning := battery_warning():
        explanation = f"{warning} {explanation}"
    commands = _update_commands(updates)

    def make() -> str:
        try:
            now = flatpak_updates()
        except ToolFailed as error:
            raise NothingDone(f"Nothing was changed. {error}") from None
        if set(now) != set(updates):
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
        except ToolFailed as error:
            raise ToolFailed(f"It is NOT KNOWN what was updated: {error}") from None
        left = {
            each.ref
            for each in updates
            if not each.commit.startswith(there[each.scope].get(each.ref) or "-")
        }
        if left or problems:
            raise NotConfirmed(
                f"{len(updates) - len(left)} of {len(updates)} were updated. "
                f"{f'NOT updated: {some(left)}. ' if left else ''}{' '.join(problems)}".strip()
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
        details="\n".join([*new, *([""] if new else []), *rows]),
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
        plan = planned_updates(manager)
    except NothingToDo as error:
        return f"{error}{age}"
    lines = [f"{_count(plan)}: {_names([each.name for each in plan.incoming])}."]
    kernels, lost = _kernel_note(manager, plan)
    if kernels:
        lines.append(kernels.strip())
    if removed := _other_removals(plan, lost):
        lines.append(f"Would also be removed: {_names(removed)}.")
    return "\n".join(lines) + age


def _flatpak_updates() -> str:
    rows = [f"- {each.ref}, {SCOPE_NAMES[each.scope]}" for each in flatpak_updates()]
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
